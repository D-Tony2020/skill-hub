"""brain-lake：云端模式的数据来源和推送通道。

brain-lake 是一个私有 git 仓库，目录约定：
  feishu/items/<source>/<YYYY-MM>.jsonl   飞书湖 items 表的全部字段，按 id upsert（GitHub Actions 同步）
  feishu/state.json                       飞书各来源的同步状态
  claude/sessions/<YYYY-MM>/<sid>.md      过滤后的 Claude 会话（人读、Grep）
  claude/sessions/<YYYY-MM>/<sid>.json    同一个会话的结构化数据，用来重建会话湖
  claude/cards/<日期>-<sid8>.md           还没编译的会话卡（编译并入后由 cloud-finish 删除）
  exports/claude-ai/                      claude.ai 导出包（zip 或解压目录）
  voice/days/<日期>.json                  录音的每日卡：本机过滤后的安排、承诺、决定、工作（见 voice.py），不删
  config/aliases.yml                      客户真名 → 代号
  state/second-brain.json                 每日编译的运行状态（编过哪些日期、上次结果）

读（云端编译）：activate() 从 brain-lake 重建临时 kb.sqlite 和 lake.sqlite（内容没变就复用上次的），
把 FEISHU_KB_HOME、AGENT_SESSIONS_HOME、BRAIN_ALIASES 指过去，之后的代码照常按本机路径读。
写（本机 hook、云端收尾）：overlay_push() 在 origin/<分支> 的树上叠加改动，生成一个提交直接推送。
不碰克隆的工作区和暂存区；推送被拒就重新拉取、再叠一次，所以不会卡在 rebase 冲突里。
本机待推的文件先放 ~/.second-brain/outbox/（路径同 brain-lake 里的相对路径），推成功才删，失败留着下次再推。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sbcommon import (ITEM_FIELDS, ITEMS_FTS, ITEMS_TABLE, KB_EXTRA, SB_HOME, SESSIONS_TABLES, FileLock, fmt, log_line,
                      now_bj, path_of)

FEISHU_ITEMS = "feishu/items"
FEISHU_STATE = "feishu/state.json"
SESSIONS_DIR = "claude/sessions"
CARDS_DIR = "claude/cards"
EXPORTS_DIR = "exports/claude-ai"
ALIASES = "config/aliases.yml"
STATE = "state/second-brain.json"
PROBES_DIR = "state/probes"            # 每晚定稿的探针自测结果
SESSION_FORMAT = "second-brain/session@1"

OUTBOX = SB_HOME / "outbox"
PUSH_LOG = SB_HOME / "logs" / "lake-push.log"
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}   # 后台运行时不弹凭据提示
IDENTITY = ("second-brain", "second-brain@users.noreply.github.com")

ACTIVE: Path | None = None
_SAVED_ENV: dict | None = None


# ---------------- 定位 ----------------

def resolve(arg: str | None, use_env: bool = True) -> Path | None:
    """--lake 参数，或环境变量 BRAIN_LAKE。"""
    v = arg or (os.environ.get("BRAIN_LAKE") if use_env else None)
    return Path(os.path.expanduser(v)).resolve() if v else None


def lake_clone(cfg: dict) -> Path | None:
    """本机 brain-lake 克隆（环境变量 BRAIN_LAKE 或配置 brain_lake）；没配置返回 None，不检查是否存在。"""
    return path_of(cfg, "brain_lake").resolve() if cfg.get("brain_lake") else None


def state_path() -> Path | None:
    return ACTIVE / STATE if ACTIVE else None


def cache_dir(lake: Path) -> Path:
    return SB_HOME / "lake-cache" / hashlib.sha1(str(lake).lower().encode("utf-8")).hexdigest()[:12]


# ---------------- 重建临时库 ----------------

def _files(root: Path, pattern: str) -> list[Path]:
    return sorted(p for p in root.glob(pattern) if p.is_file()) if root.exists() else []


def _fingerprint(lake: Path, files: list[Path], salt: str = "") -> str:
    h = hashlib.sha1(salt.encode())
    for f in files:
        st = f.stat()
        h.update(f"{f.relative_to(lake).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
    return h.hexdigest()


def _rebuild(dest: Path, fp: str, builder) -> bool:
    """指纹没变就复用；变了就建到临时目录，再整个换掉（不留旧的 -wal 文件）。"""
    mark = dest / ".fingerprint"
    if mark.exists() and mark.read_text(encoding="utf-8") == fp:
        return False
    tmp = dest.with_name(f"{dest.name}.tmp-{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    builder(tmp)
    (tmp / ".fingerprint").write_text(fp, encoding="utf-8")
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    return True


def _load_jsonl(conn, f: Path, stats: dict) -> None:
    rows = []
    with open(f, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                stats["bad_lines"] += 1
                continue
            if not isinstance(d, dict) or not d.get("id"):
                stats["bad_lines"] += 1
                continue
            if not d.get("source"):
                d["source"] = f.parent.name
            rows.append(tuple(d.get(k) if not isinstance(d.get(k), (dict, list)) else json.dumps(d.get(k), ensure_ascii=False)
                              for k in ITEM_FIELDS))
    # 同一文件里后出现的同 id 记录覆盖前面的；文件按路径排序，月份靠后的覆盖靠前的
    conn.executemany(f"INSERT OR REPLACE INTO items({','.join(ITEM_FIELDS)}) VALUES ({','.join('?' * len(ITEM_FIELDS))})", rows)
    stats["lines"] += len(rows)


def _finish_db(conn) -> None:
    conn.executescript(ITEMS_FTS)
    conn.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")
    conn.commit()
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()


def build_feishu(lake: Path, dest: Path) -> dict:
    files = _files(lake / FEISHU_ITEMS, "*/*.jsonl")
    state = lake / FEISHU_STATE
    fp = _fingerprint(lake, files + ([state] if state.exists() else []), "kb1")
    stats = {"files": len(files), "lines": 0, "bad_lines": 0}

    def build(tmp: Path):
        conn = sqlite3.connect(tmp / "kb.sqlite")
        conn.executescript(ITEMS_TABLE + KB_EXTRA)
        for f in files:
            _load_jsonl(conn, f, stats)
        # chats 表 brain-lake 里没有：会话类型（p2p / group / topic）就记在 im 条目的 kind 上
        conn.execute("INSERT OR REPLACE INTO chats(chat_id, name, mode) SELECT container, MAX(container_name), MAX(kind) "
                     "FROM items WHERE source='im' AND container IS NOT NULL GROUP BY container")
        _finish_db(conn)
        if state.exists():
            shutil.copyfile(state, tmp / "state.json")

    rebuilt = _rebuild(dest, fp, build)
    return {"rebuilt": rebuilt, **({k: v for k, v in stats.items()} if rebuilt else {"files": len(files)})}


def build_sessions(lake: Path, dest: Path, owner: str) -> dict:
    files = _files(lake / SESSIONS_DIR, "*/*.json")
    exports = sorted(p for p in (lake / EXPORTS_DIR).glob("*") if p.suffix.lower() == ".zip" or p.is_dir()) \
        if (lake / EXPORTS_DIR).is_dir() else []
    exp_files = [f for p in exports for f in ([p] if p.is_file() else _files(p, "**/*.json"))]
    fp = _fingerprint(lake, files + exp_files, "lake1")
    stats = {"sessions": 0, "items": 0, "bad_files": 0, "exports": len(exports)}

    def build(tmp: Path):
        conn = sqlite3.connect(tmp / "lake.sqlite")
        conn.executescript(ITEMS_TABLE + SESSIONS_TABLES)
        scols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)")]
        for f in files:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                sess, items = d["session"], d.get("items") or []
            except (ValueError, KeyError, TypeError, OSError):
                stats["bad_files"] += 1
                continue
            md = str(f.with_suffix(".md"))   # 绝对路径：sessions.py search 的 path 字段直接指到 brain-lake 里的 Markdown
            sess = {**sess, "path": md}
            cols = [c for c in scols if c in sess]
            conn.execute(f"INSERT OR REPLACE INTO sessions({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         [sess[c] for c in cols])
            conn.executemany(f"INSERT OR REPLACE INTO items({','.join(ITEM_FIELDS)}) VALUES ({','.join('?' * len(ITEM_FIELDS))})",
                             [tuple(md if k == "path" else it.get(k) for k in ITEM_FIELDS) for it in items if it.get("id")])
            stats["sessions"] += 1
            stats["items"] += len(items)
        _finish_db(conn)
        if exports:
            import sessions as S   # 延迟导入：sessions.py 也会导入本模块
            for p in exports:
                try:
                    S.import_export({"lake_home": str(tmp), "owner": owner}, p)
                except (Exception, SystemExit) as e:   # 一个坏包不影响其他
                    stats.setdefault("export_errors", []).append(f"{p.name}: {e}")
            c = sqlite3.connect(tmp / "lake.sqlite")
            c.execute("PRAGMA journal_mode=DELETE")
            c.close()

    rebuilt = _rebuild(dest, fp, build)
    return {"rebuilt": rebuilt, **(stats if rebuilt else {"files": len(files)})}


def activate(lake: Path, brain: str | Path | None = None, owner: str = "") -> dict:
    """云端模式：重建临时库并把环境变量指过去。之后 load_config() 读到的就是 brain-lake 的数据。"""
    global ACTIVE, _SAVED_ENV
    lake = Path(lake).resolve()
    if not lake.is_dir() or not any((lake / x).exists() for x in ("feishu", "claude", "config", "state", ".git")):
        raise SystemExit(f"{lake} 不像 brain-lake 仓库（需要有 feishu/、claude/、config/ 或 state/）")
    cache = cache_dir(lake)
    info = {"lake": str(lake), "cache": str(cache),
            "feishu": build_feishu(lake, cache / "feishu-kb"),
            "sessions": build_sessions(lake, cache / "agent-sessions", owner or os.environ.get("SECOND_BRAIN_OWNER") or "")}
    env = {"BRAIN_LAKE": str(lake), "FEISHU_KB_HOME": str(cache / "feishu-kb"),
           "AGENT_SESSIONS_HOME": str(cache / "agent-sessions")}
    aliases = lake / ALIASES
    env["BRAIN_ALIASES"] = str(aliases) if aliases.is_file() else ""
    info["aliases"] = str(aliases) if aliases.is_file() else None
    if brain:
        env["BRAIN_REPO"] = str(Path(brain).expanduser().resolve())
    if _SAVED_ENV is None:
        _SAVED_ENV = {k: os.environ.get(k) for k in (*env, "BRAIN_REPO")}
    for k, v in env.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
    ACTIVE = lake
    return info


def deactivate() -> None:
    """恢复 activate() 之前的环境变量（测试用）。"""
    global ACTIVE, _SAVED_ENV
    for k, v in (_SAVED_ENV or {}).items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    ACTIVE, _SAVED_ENV = None, None


def load_state() -> dict:
    p = state_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p else {}
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def committed_cards(lake: Path) -> dict[str, str]:
    """brain-lake 里待并入的会话卡：相对路径 → HEAD 里的 blob（收尾时只删没被改过的卡）。"""
    out = {}
    for p in _files(lake / CARDS_DIR, "*.md"):
        rel = p.relative_to(lake).as_posix()
        out[rel] = blob_sha(p.read_bytes())
    r = _git(lake, "ls-tree", "-r", "-z", "HEAD", "--", CARDS_DIR, check=False)
    if r.returncode == 0:
        for ent in r.stdout.decode("utf-8", "replace").split("\0"):
            if "\t" in ent:
                meta, path = ent.split("\t", 1)
                if path in out:
                    out[path] = meta.split()[2]
    return out


# ---------------- git ----------------

def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _git(repo: Path, *args, input_bytes: bytes | None = None, env: dict | None = None, check: bool = True,
         timeout: int = 120) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(repo), *args], input=input_bytes, capture_output=True, timeout=timeout,
                       env={**os.environ, **GIT_ENV, **(env or {})})
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} 失败：{r.stderr.decode('utf-8', 'replace').strip()[-400:]}")
    return r


def _out(r) -> str:
    return r.stdout.decode("utf-8", "replace").strip()


def fetch(repo: Path, branch: str = "main", timeout: int = 60) -> bool:
    try:
        return _git(repo, "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", check=False,
                    timeout=timeout).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def remote_ref(branch: str) -> str:
    return f"refs/remotes/origin/{branch}"


def remote_tree(repo: Path, branch: str = "main", prefix: str = "") -> dict[str, str]:
    """上次 fetch 到的远端分支里的文件 → blob。"""
    args = ["ls-tree", "-r", "-z", remote_ref(branch)] + (["--", prefix] if prefix else [])
    r = _git(repo, *args, check=False)
    out = {}
    if r.returncode == 0:
        for ent in r.stdout.decode("utf-8", "replace").split("\0"):
            if "\t" in ent:
                meta, path = ent.split("\t", 1)
                out[path] = meta.split()[2]
    return out


def remote_blob(repo: Path, rel: str, branch: str = "main") -> bytes | None:
    r = _git(repo, "cat-file", "blob", f"{remote_ref(branch)}:{rel}", check=False)
    return r.stdout if r.returncode == 0 else None


def _identity_env(repo: Path) -> dict:
    if _out(_git(repo, "config", "user.email", check=False)):
        return {}
    name, email = IDENTITY
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}


def ff_checkout(repo: Path, branch: str = "main") -> bool:
    """克隆检出的是 <branch>（云端检出的是 claude/ 开头的分支或游离的提交，也算）时，快进到上次 fetch 到的远端。工作区里的改动只要和远端内容一致（比如刚推上去的
    state 文件）也算干净；有别的改动、或检出的是别的分支，就什么都不做。只快进，不会丢提交。"""
    cur = _out(_git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False))
    if cur not in (branch, "HEAD") and not cur.startswith("claude/"):
        return False
    st = _git(repo, "status", "--porcelain", "-z", "--untracked-files=all", check=False)
    if st.returncode != 0:
        return False
    cache: dict[str, bytes | None] = {}

    def same(rel: str) -> bool:
        if rel not in cache:
            cache[rel] = remote_blob(repo, rel, branch)
        return cache[rel] is not None and (repo / rel).is_file() and (repo / rel).read_bytes() == cache[rel]
    tracked, untracked = [], []
    for e in st.stdout.decode("utf-8", "replace").split("\0"):
        if len(e) > 3:
            (untracked if e[:2] == "??" else tracked).append(e[3:])
    if not all(same(rel) for rel in tracked):
        return False
    shadow = {rel: cache[rel] for rel in untracked if same(rel)}   # 未跟踪但和远端一样：先挪开，快进会原样放回
    if tracked:
        _git(repo, "checkout", "-q", "--", *tracked, check=False)
    for rel in shadow:
        (repo / rel).unlink()
    ok = _git(repo, "merge", "--ff-only", "-q", remote_ref(branch), check=False).returncode == 0
    if not ok:
        for rel, data in shadow.items():
            (repo / rel).write_bytes(data)
    return ok


def overlay_push(repo: Path, writes: dict[str, bytes | Path], deletes: dict[str, str | None] | None = None,
                 message: str = "second-brain", branch: str = "main", retries: int = 4) -> dict:
    """在 origin/<branch> 上叠加 writes（相对路径 → 内容或文件）和 deletes（相对路径 → 期望的 blob，None 表示无条件），
    提交并推送。deletes 里远端内容已经变了的文件不删（列在 kept 里）。返回 {status, pushed, commit, ...}。"""
    repo = Path(repo)
    if not (repo / ".git").exists():
        return {"status": "error", "error": f"{repo} 不是 git 克隆"}
    deletes = deletes or {}
    data = {rel: (src.read_bytes() if isinstance(src, Path) else src) for rel, src in writes.items()}
    last = ""
    for attempt in range(retries):
        fetched = fetch(repo, branch)
        base = _out(_git(repo, "rev-parse", "-q", "--verify", f"{remote_ref(branch)}^{{commit}}", check=False)) or None
        tree_now = {}
        for prefix in sorted({rel.rsplit("/", 1)[0] for rel in deletes} if base else set()):
            tree_now.update(remote_tree(repo, branch, prefix))
        with tempfile.TemporaryDirectory(prefix="sb-git-") as td:
            env = {"GIT_INDEX_FILE": str(Path(td) / "index")}
            _git(repo, "read-tree", *([base] if base else ["--empty"]), env=env)
            lines, kept, removed = [], [], []
            for rel, blob in data.items():
                sha = _out(_git(repo, "hash-object", "-w", "--no-filters", "--stdin", input_bytes=blob))
                lines.append(f"100644 {sha}\t{rel}\0")
            for rel, expect in deletes.items():
                cur = tree_now.get(rel)
                if not cur or rel in data:
                    continue
                if expect is None or cur == expect:
                    lines.append(f"0 {'0' * 40}\t{rel}\0")
                    removed.append(rel)
                else:
                    kept.append(rel)
            if lines:
                _git(repo, "update-index", "-z", "--index-info", input_bytes="".join(lines).encode("utf-8"), env=env)
            tree = _out(_git(repo, "write-tree", env=env))
        base_tree = _out(_git(repo, "rev-parse", f"{base}^{{tree}}")) if base else None
        if tree == base_tree:
            ff_checkout(repo, branch)
            return {"status": "ok", "pushed": False, "reason": "远端已是这个内容", "commit": (base or "")[:10],
                    "kept": kept}
        commit = _out(_git(repo, "commit-tree", tree, *(["-p", base] if base else []), "-F", "-",
                           input_bytes=message.encode("utf-8"), env=_identity_env(repo)))
        try:
            r = _git(repo, "push", "-q", "origin", f"{commit}:refs/heads/{branch}", check=False, timeout=120)
        except subprocess.TimeoutExpired:
            last = "git push 超时"
            continue
        if r.returncode == 0:
            _git(repo, "update-ref", remote_ref(branch), commit, check=False)
            ff_checkout(repo, branch)
            return {"status": "ok", "pushed": True, "commit": commit[:10], "files": len(data), "deleted": removed,
                    "kept": kept, "attempts": attempt + 1}
        last = r.stderr.decode("utf-8", "replace").strip()[-400:]
        if not fetched:   # 连远端都拉不到（离线、没权限），重试也没用
            break
    return {"status": "error", "error": last or "推送失败"}


# ---------------- 触发飞书同步 ----------------

SYNC_TRIGGER = "triggers/feishu-sync.txt"   # brain-lake 的 feishu-sync workflow 在这个文件被推送时运行
SYNC_SUBJECT = r"^feishu-sync: 20[0-9][0-9]-"   # workflow 每次同步完的提交说明


def _last_ct(repo: Path, branch: str, grep: str | None = None, path: str | None = None) -> int | None:
    args = ["log", "-1", "--format=%ct", remote_ref(branch)]
    if grep:
        args += ["-E", f"--grep={grep}"]
    if path:
        args += ["--", path]
    out = _out(_git(repo, *args, check=False))
    return int(out) if out.isdigit() else None


def trigger_sync(repo: Path, branch: str = "main", wait: int = 300, fresh: int = 600, poll: float = 15) -> dict:
    """让 brain-lake 的 feishu-sync 先跑一遍再编译（GitHub 的定时触发在这个仓库上不可靠）：
    最近 fresh 秒内已经同步过就直接返回；否则推一次触发文件（fresh 秒内已有未完成的触发就不再推），
    最多等 wait 秒，直到出现触发之后的同步提交。返回 status：fresh / synced / timeout / error。"""
    import time
    repo = Path(repo)
    fetch(repo, branch)
    now = time.time()
    last_sync = _last_ct(repo, branch, grep=SYNC_SUBJECT)

    def when(ts):
        return fmt(datetime.fromtimestamp(ts, timezone.utc)) if ts else None
    if last_sync and now - last_sync < fresh:
        return {"status": "fresh", "last_sync": when(last_sync)}
    last_trig = _last_ct(repo, branch, path=SYNC_TRIGGER)
    pending = last_trig and now - last_trig < fresh and (not last_sync or last_sync < last_trig)
    if not pending:
        stamp = fmt(datetime.now(timezone.utc))
        r = overlay_push(repo, {SYNC_TRIGGER: f"{stamp}\n".encode("utf-8")}, message=f"trigger: feishu-sync {stamp}", branch=branch)
        if r.get("status") != "ok":
            return {"status": "error", "error": r.get("error"), "last_sync": when(last_sync)}
        last_trig = _last_ct(repo, branch, path=SYNC_TRIGGER) or int(now)
    start = time.time()
    while time.time() - start < wait:
        time.sleep(poll)
        fetch(repo, branch)
        ls = _last_ct(repo, branch, grep=SYNC_SUBJECT)
        if ls and ls >= last_trig:
            return {"status": "synced", "waited": int(time.time() - start), "last_sync": when(ls),
                    "checked_out": ff_checkout(repo, branch)}
    return {"status": "timeout", "waited": int(time.time() - start), "last_sync": when(last_sync)}


# ---------------- 本机：导出会话、排队、推送 ----------------

def session_paths(started: str, sid: str) -> tuple[str, str]:
    base = f"{SESSIONS_DIR}/{(started or '0000-00')[:7]}/{sid}"
    return base + ".md", base + ".json"


def session_markdown(sess: dict, items: list[dict]) -> str:
    """和 sessions.write_markdown 同样的版式，但只用库里的数据（文件丢了也能导出）。"""
    head = [f"# {sess.get('title') or ''}", "",
            f"- 会话：`{sess['session_id']}`（{sess.get('source') or ''}）",
            f"- 时间：{sess.get('started') or ''} — {sess.get('ended') or ''}",
            f"- 工作目录：{sess.get('cwd') or '—'}", f"- 项目：{sess.get('project') or 'unknown'}"]
    if sess.get("url"):
        head.append(f"- 链接：{sess['url']}")
    body = [f"## 第 {int(it['id'].rsplit('#', 1)[-1]) + 1 if it['id'].rsplit('#', 1)[-1].isdigit() else '?'} 轮 · {it.get('ts') or ''}"
            f"\n\n{it.get('body') or ''}" for it in items]
    return "\n".join(head) + "\n\n" + "\n\n".join(body) + "\n"


def export_session(conn, sid: str) -> dict[str, bytes] | None:
    """一个会话在 brain-lake 里的两个文件（.md、.json）。编译自己起的会话不导出。"""
    row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
    if not row or not row["started"] or row["trigger"] == "automation":
        return None
    md_rel, json_rel = session_paths(row["started"], sid)
    items = [dict(r) for r in conn.execute("SELECT * FROM items WHERE container=? ORDER BY id", (sid,))]
    for it in items:
        it["path"] = md_rel
    sess = {k: row[k] for k in row.keys() if k not in ("updated_at", "carded_at", "file")}
    sess["path"] = md_rel
    cp = sess.get("card_path") or ""
    sess["card_path"] = cp[5:] if cp.startswith("lake:") else (Path(cp).name if cp else None)
    doc = {"format": SESSION_FORMAT, "session": sess, "items": items}
    return {md_rel: session_markdown(sess, items).encode("utf-8"),
            json_rel: (json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")}


def outbox_put(rel: str, data: bytes) -> Path:
    p = OUTBOX / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return p


def outbox_get(rel: str) -> bytes | None:
    p = OUTBOX / rel
    return p.read_bytes() if p.is_file() else None


def outbox_files() -> dict[str, Path]:
    if not OUTBOX.is_dir():
        return {}
    return {p.relative_to(OUTBOX).as_posix(): p for p in sorted(OUTBOX.rglob("*")) if p.is_file() and not p.name.endswith(".tmp")}


def card_text(cfg: dict, rel: str) -> str | None:
    """待并入的会话卡现在的内容：还没推的在 outbox，推了的看上次 fetch 到的远端；都没有说明已被编译删掉。"""
    b = outbox_get(rel)
    if b is None and lake_clone(cfg) and (lake_clone(cfg) / ".git").exists():
        b = remote_blob(lake_clone(cfg), rel, cfg.get("lake_branch") or "main")
    return b.decode("utf-8", "replace") if b is not None else None


def refresh(cfg: dict) -> bool:
    clone = lake_clone(cfg)
    return bool(clone and (clone / ".git").exists() and fetch(clone, cfg.get("lake_branch") or "main", timeout=30))


def enqueue_sessions(cfg: dict, conn, session_ids: list[str] | None = None, since: str | None = None,
                     out_dir: Path | None = None) -> dict:
    """把会话导出成 brain-lake 的文件。和远端一样的跳过；out_dir 给了就直接写到那个目录，否则放进 outbox。"""
    clone = lake_clone(cfg)
    remote = remote_tree(clone, cfg.get("lake_branch") or "main", SESSIONS_DIR) \
        if clone and (clone / ".git").exists() and out_dir is None else {}
    if session_ids is not None:
        sids = list(session_ids)
    elif since:
        sids = [r["session_id"] for r in conn.execute("SELECT session_id FROM sessions WHERE ended >= ? ORDER BY ended", (since,))]
    else:
        sids = [r["session_id"] for r in conn.execute("SELECT session_id FROM sessions ORDER BY started")]
    stats = {"sessions": 0, "files": 0, "unchanged": 0, "skipped": 0}
    for sid in sids:
        files = export_session(conn, sid)
        if not files:
            stats["skipped"] += 1
            continue
        stats["sessions"] += 1
        for rel, data in files.items():
            if out_dir is not None:
                f = Path(out_dir) / rel
                if f.is_file() and f.read_bytes() == data:
                    stats["unchanged"] += 1
                    continue
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(data)
            elif remote.get(rel) == blob_sha(data) or outbox_get(rel) == data:
                stats["unchanged"] += 1
                continue
            else:
                outbox_put(rel, data)
            stats["files"] += 1
    return stats


def flush(cfg: dict, rounds: int = 3) -> dict:
    """把 outbox 推到 brain-lake。没配置克隆、离线、被别的进程占着，都只是留在队列里等下次。"""
    clone = lake_clone(cfg)
    queued = len(outbox_files())
    if not queued:
        return {"status": "ok", "pushed": 0, "queued": 0}
    if not clone or not (clone / ".git").exists():
        return {"status": "queued", "queued": queued, "reason": f"没有可用的 brain-lake 克隆（{clone or '未配置'}）"}
    try:
        lock = FileLock(SB_HOME / "lake-push.lock", stale=900)
        lock.__enter__()
    except SystemExit:
        return {"status": "busy", "queued": queued, "reason": "另一个进程正在推送，文件留在队列里"}
    pushed, out = 0, {"status": "ok"}
    try:
        for _ in range(rounds):
            files = outbox_files()
            if not files:
                break
            snap = {rel: p.read_bytes() for rel, p in files.items()}
            n_cards = sum(1 for r in snap if r.startswith(CARDS_DIR + "/"))
            n_sess = len({r.rsplit(".", 1)[0] for r in snap if r.startswith(SESSIONS_DIR + "/")})
            n_voice = sum(1 for r in snap if r.startswith("voice/"))
            msg = f"claude: {n_sess} 个会话、{n_cards} 张会话卡{f'、{n_voice} 天录音卡' if n_voice else ''}（本机 {fmt(now_bj())}）\n\nPushed-By: second-brain\n"
            res = overlay_push(clone, snap, message=msg, branch=cfg.get("lake_branch") or "main")
            if res.get("status") != "ok":
                out = {"status": "queued", "error": res.get("error"), "queued": len(files)}
                break
            for rel, p in files.items():   # 推送期间又被改过的文件留着，下一轮再推
                if p.is_file() and p.read_bytes() == snap[rel]:
                    p.unlink()
            pushed += len(files)
            out = {"status": "ok", "commit": res.get("commit")}
        _prune_empty(OUTBOX)
    finally:
        lock.__exit__(None, None, None)
    out.update(pushed=pushed, queued=len(outbox_files()))
    log_line(PUSH_LOG, json.dumps(out, ensure_ascii=False))
    return out


def _prune_empty(root: Path) -> None:
    if not root.is_dir():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        try:
            d.rmdir()
        except OSError:
            pass

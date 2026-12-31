"""second-brain 公共部分：配置、时间、极简 YAML、脱敏、原始湖数据库。

只用标准库（Python 3.10+），方便在 hook、本机和 Claude 云端定时任务里直接跑。
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BJ = timezone(timedelta(hours=8))
SCRIPTS = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS.parent

# 永不读取的路径片段（可能带环境变量、token 或登录凭据）
NEVER_READ = (".credentials.json", "session-env", "shell-snapshots")


# ---------------- 时间 ----------------

def now_bj() -> datetime:
    return datetime.now(BJ)


def fmt(dt: datetime) -> str:
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M")


def iso_min(dt: datetime) -> str:
    """frontmatter 里 as_of 的写法：2026-12-03T22:00+08:00"""
    return dt.astimezone(BJ).strftime("%Y-%m-%dT%H:%M+08:00")


def parse_ts(s) -> datetime | None:
    if s in (None, ""):
        return None
    try:
        if isinstance(s, (int, float)) or (isinstance(s, str) and s.isdigit()):
            v = float(s)
            if v > 1e12:
                v /= 1000.0
            return datetime.fromtimestamp(v, BJ)
        s = str(s).strip().replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", s):  # 库里的北京时间格式
            return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=BJ)
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=BJ)
    except ValueError:
        return None


def to_bj(s) -> str:
    d = parse_ts(s)
    return fmt(d) if d else ""


def day_bounds(date: str) -> tuple[str, str]:
    """某个北京日期在库里的 ts 范围 [当天 00:00, 次日 00:00)。"""
    d = datetime.strptime(date, "%Y-%m-%d")
    return d.strftime("%Y-%m-%d 00:00"), (d + timedelta(days=1)).strftime("%Y-%m-%d 00:00")


# ---------------- 配置 ----------------

SB_HOME = Path(os.environ.get("SECOND_BRAIN_HOME") or (Path.home() / ".second-brain"))
CONFIG_FILE = SB_HOME / "config.json"
DEFAULTS = {
    "brain_repo": "",                       # 私有知识仓库的本机路径，init 时写入
    "lake_home": "~/agent-sessions",        # agent-sessions 原始湖
    "feishu_kb_home": "~/feishu-kb",        # 飞书湖（fde-feishu-skills/feishu-kb）
    "kb_script": "~/fde-feishu-skills/skills/feishu-kb/scripts/kb.py",
    "claude_projects": "~/.claude/projects",
    "exports_dir": "~/.second-brain/claude-exports",  # claude.ai 导出包放这里，每日任务自动解析
    "voice_history": True,
    "voice_names": "model",                 # rules / model / both，待登记机构识别
    "voice_due": True,
    "voice_fill": True,
    "voice_fill_due": True,                # 只补台账中依据一致的空到期日
    "voice_unclaimed": True,
    "voice_fix_owner": True,
    "voice_output_names": True,
    "voice_match_replacement": False,
    "voice_restore_owner": True,
    "voice_current_speaker": True,
    "voice_numbered_unknown": True,
    "voice_rescan": False,
    "voice_merge_legacy": False,
    "voice_local_colleague": True,
    "voice_shallow_history": True,
    "voice_resegment": True,
    "voice_hold_legacy": True,
    "voice_legacy_anchor": True,
    "owner": "",                            # 写进 author 字段的名字，默认取系统用户名
    "cards_since": "",                      # 只给这天以后的会话补写会话卡（YYYY-MM-DD），init 时写入
    "card_idle_hours": 2,                   # 会话闲置多久算结束（兜底补卡用）
    "card_llm": "auto",                     # off | auto | always：auto 只在手动 card / sweep 时让 claude -p 补写，
                                            # hook 和 session-start 只按规则写；always 连 hook 也补写
    "card_model": "haiku",
    "brain_lake": "",                       # 本机 brain-lake 克隆：会话和会话卡推到这里（也可用环境变量 BRAIN_LAKE）
    "lake_branch": "main",
    "brain_branch": "",                     # 知识仓库推到哪个分支：空 = 云端推 main、本机推当前分支
    "compile_runner": "auto",               # auto | claude | none
    "compile_model": "",                    # 空 = claude CLI 默认模型
    "compile_timeout_min": 40,
    "claude_bin": "",                       # 空 = 自动找 ~/.local/bin/claude(.exe) 或 PATH
    "push": True,
    "voice_dir": "",                        # 录音 App 的「记录」文件夹（voice.py install 写入），空 = 没接入
    "voice_since": "",                      # 只处理这天以后的录音
    "voice_model": "sonnet",                # 过滤转写用的模型
    "voice_proxy": "",                      # 计划任务里 claude 和 git 走的代理
    "mirrors": [],                          # 本机只读镜像（mirror.py install 写入）：给人用 Obsidian 看
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except ValueError as e:
            raise SystemExit(f"配置文件不是合法 JSON：{CONFIG_FILE}：{e}")
    for env, key in (("BRAIN_REPO", "brain_repo"), ("AGENT_SESSIONS_HOME", "lake_home"),
                     ("FEISHU_KB_HOME", "feishu_kb_home"), ("CLAUDE_PROJECTS_DIR", "claude_projects"),
                     ("BRAIN_LAKE", "brain_lake")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    if not cfg.get("owner"):
        cfg["owner"] = os.environ.get("USERNAME") or os.environ.get("USER") or "me"
    return cfg


def save_config(cfg: dict) -> None:
    SB_HOME.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in cfg.items() if k in DEFAULTS}
    CONFIG_FILE.write_text(json.dumps(keep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def path_of(cfg: dict, key: str) -> Path:
    v = cfg.get(key) or ""
    return Path(os.path.expanduser(str(v))) if v else Path()


def brain_repo(cfg: dict) -> Path:
    p = path_of(cfg, "brain_repo")
    if not cfg.get("brain_repo") or not (p / ".brain").is_dir():
        raise SystemExit("没有配置知识仓库：先运行 brain.py init --brain <仓库路径>")
    return p


def safe_name(s: str, n: int = 60) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (s or "").strip()) or "未命名"
    return s[:n].rstrip(" .")


def log_line(path: Path, msg: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{fmt(now_bj())} {msg}\n")


def emit(obj) -> None:
    """stdout 只输出一个 JSON（和 feishu-kb 的约定一致）。"""
    if sys.stdout is None:   # 计划任务用 pythonw 跑，没有标准输出
        return
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=1))


class FileLock:
    """跨进程的简单锁：O_EXCL 建文件；超过 stale 秒的旧锁视为残留。"""

    def __init__(self, path: Path, stale: int = 3600):
        self.path, self.stale, self.fd = path, stale, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                if time.time() - self.path.stat().st_mtime > self.stale:
                    self.path.unlink(missing_ok=True)
                    continue
                raise SystemExit(f"另一个任务正在运行（锁文件 {self.path}）")
        raise SystemExit(f"拿不到锁 {self.path}")

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        self.path.unlink(missing_ok=True)


# ---------------- 极简 YAML（只覆盖 .brain/*.yml 用到的写法） ----------------

def _strip_comment(line: str) -> str:
    out, q = [], None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _split_top(s: str, sep: str = ",") -> list[str]:
    parts, buf, depth, q = [], [], 0, None
    for ch in s:
        if q:
            buf.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def _scalar(v: str):
    v = v.strip()
    if not v:
        return None
    if v[0] == v[-1] and v[0] in "'\"" and len(v) >= 2:
        return v[1:-1].replace("''", "'") if v[0] == "'" else v[1:-1]
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in _split_top(v[1:-1])]
    if v.startswith("{") and v.endswith("}"):
        out = {}
        for part in _split_top(v[1:-1]):
            k, _, val = part.partition(":")
            out[_scalar(k)] = _scalar(val)
        return out
    low = v.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return v


_KEY = re.compile(r"""^("[^"]*"|'[^']*'|[^:'"][^:]*?)\s*:(?:\s+(.*))?$""")


def yaml_load(text: str):
    lines = []
    for raw in text.splitlines():
        s = _strip_comment(raw.replace("\t", "  "))
        if s.strip() and s.strip() != "---":
            lines.append((len(s) - len(s.lstrip(" ")), s.strip()))
    pos = 0

    def block(indent: int):
        nonlocal pos
        if pos < len(lines) and (lines[pos][1] == "-" or lines[pos][1].startswith("- ")):
            out = []
            while pos < len(lines) and lines[pos][0] == indent and (lines[pos][1] == "-" or lines[pos][1].startswith("- ")):
                item = lines[pos][1][1:].strip()
                pos += 1
                if not item:
                    out.append(block(lines[pos][0]) if pos < len(lines) and lines[pos][0] > indent else None)
                else:
                    out.append(_scalar(item))
            return out
        out = {}
        while pos < len(lines) and lines[pos][0] == indent:
            m = _KEY.match(lines[pos][1])
            pos += 1
            if not m:
                continue
            key, val = _scalar(m.group(1)), (m.group(2) or "").strip()
            if val:
                out[key] = _scalar(val)
            elif pos < len(lines) and (lines[pos][0] > indent or
                                       (lines[pos][0] == indent and lines[pos][1].startswith("- "))):
                out[key] = block(lines[pos][0])
            else:
                out[key] = None
        return out

    return block(lines[0][0]) if lines else {}


def yaml_file(path: Path):
    try:
        return yaml_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    except OSError:
        return {}


# ---------------- 脱敏 ----------------

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/\-]{20,}=*"),
    re.compile(r"\b[ut]-[A-Za-z0-9_.\-]{30,}"),  # 飞书 user / tenant access token
]
# 键值对形式：保留键名，只遮值
SECRET_KV = re.compile(
    r"""(?ix)\b(password|passwd|pwd|secret|app[_-]?secret|client[_-]?secret|api[_-]?key|access[_-]?key|token|cookie)
        (\s*["']?\s*[:=：]\s*["']?)([^\s"',;，；]{6,})""")
SECRET_ZH = re.compile(r"(密码|口令|密钥)(\s*(?:是|为|[:：=])\s*)(\S{4,})")
PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
IDCARD = re.compile(r"(?<![\dA-Za-z])\d{17}[\dXx](?![\dA-Za-z])")
MASK = "«已脱敏»"


def mask_secrets(text: str) -> str:
    """原始湖用：遮住疑似密钥，其余原样保留。"""
    if not text:
        return text or ""
    for p in SECRET_PATTERNS:
        text = p.sub(MASK, text)
    text = SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    return SECRET_ZH.sub(lambda m: m.group(1) + m.group(2) + MASK, text)


def aliases_file(repo: Path | None) -> Path | None:
    """对照表在哪：环境变量 BRAIN_ALIASES（云端由 --lake 设置）> <repo>/.brain/local/aliases.yml（本机）
    > $BRAIN_LAKE/config/aliases.yml。都没有返回 None。"""
    cands = [os.environ.get("BRAIN_ALIASES")]
    if repo:
        cands.append(str(Path(repo) / ".brain" / "local" / "aliases.yml"))
    if os.environ.get("BRAIN_LAKE"):
        cands.append(str(Path(os.path.expanduser(os.environ["BRAIN_LAKE"])) / "config" / "aliases.yml"))
    for c in cands:
        if c and Path(c).is_file():
            return Path(c)
    return None


def load_aliases(repo: Path | None) -> list[tuple[str, str]]:
    """真名 → 代号（来源见 aliases_file）。按长度倒序，先换长的。"""
    f = aliases_file(repo)
    if not f:
        return []
    d = yaml_file(f) or {}
    pairs: list[tuple[str, str]] = []
    for code, real in (d.get("customers") or {}).items():
        for r in (real if isinstance(real, list) else [real]):
            if r:
                pairs.append((str(r), str(code)))
    for code, kws in (d.get("search_keywords") or {}).items():
        for kw in (kws if isinstance(kws, list) else [kws]):
            if kw and len(str(kw)) >= 2:
                pairs.append((str(kw), str(code)))
    for code, roles in (d.get("roles") or {}).items():
        for role, name in (roles or {}).items():
            if name:
                pairs.append((str(name), f"{code} {role}"))
    seen, out = set(), []
    for real, code in sorted(pairs, key=lambda x: -len(x[0])):
        if real not in seen and real != code:
            seen.add(real)
            out.append((real, code))
    return out


def _alias_re(real: str) -> re.Pattern:
    if re.fullmatch(r"[A-Za-z][A-Za-z .'\-]*", real):
        return re.compile(r"(?<![A-Za-z])" + re.escape(real) + r"(?![A-Za-z])")
    return re.compile(re.escape(real))


def find_real_names(text: str, aliases: list[tuple[str, str]]) -> list[str]:
    return [real for real, _ in aliases if _alias_re(real).search(text or "")]


def sanitize_for_brain(text: str, aliases: list[tuple[str, str]]) -> str:
    """写进知识仓库前：删密钥、手机号、身份证号，真名换代号，本机用户目录缩成 ~。"""
    if not text:
        return text or ""
    for p in SECRET_PATTERNS:
        text = p.sub("«已删除疑似密钥»", text)
    text = SECRET_KV.sub("«已删除疑似密钥»", text)
    text = SECRET_ZH.sub("«已删除疑似密钥»", text)
    text = PHONE.sub("«手机号已删»", text)
    text = IDCARD.sub("«证件号已删»", text)
    home = str(Path.home())
    for h in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(h, "~")
    for real, code in aliases:
        text = _alias_re(real).sub(code, text)
    return text


# ---------------- 项目归属 ----------------

def load_project_map(repo: Path | None) -> dict:
    if not repo:
        return {}
    return (yaml_file(repo / ".brain" / "project-map.yml") or {}).get("projects") or {}


def rel_home(p: str) -> str:
    p = (p or "").replace("\\", "/")
    home = str(Path.home()).replace("\\", "/")
    if p.lower().startswith(home.lower() + "/"):
        return p[len(home) + 1:]
    return p


def project_for_cwd(cwd: str, pmap: dict) -> str:
    """按工作目录找项目 ID（project-map.yml 的 claude_cwd / local_paths，支持 * 通配和前缀）。"""
    rel = rel_home(cwd)
    rel = re.sub(r"^(?:[A-Za-z]:/Users|/Users|/home)/[^/]+/", "", rel)  # 别的用户目录或别的机器上的路径
    best, best_len = "unknown", 0
    for pid, spec in (pmap or {}).items():
        for pat in list((spec or {}).get("claude_cwd") or []) + list((spec or {}).get("local_paths") or []):
            pat = str(pat).replace("\\", "/").rstrip("/")
            if not pat:
                continue
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat + "/*") or rel == pat or rel.startswith(pat + "/"):
                if len(pat) > best_len:
                    best, best_len = pid, len(pat)
    return best


def project_for_chat(chat_id: str, pmap: dict) -> str:
    for pid, spec in (pmap or {}).items():
        if chat_id and chat_id in ((spec or {}).get("feishu_chats") or []):
            return pid
    return ""


# ---------------- 原始湖数据库（条目格式与 feishu-kb 一致） ----------------

ITEM_FIELDS = ("id", "source", "container", "container_name", "title", "author", "ts", "url", "path", "body", "extra",
               "updated_at", "kind", "origin_updated")
ITEMS_TABLE = """
CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY, source TEXT NOT NULL, container TEXT, container_name TEXT,
  title TEXT, author TEXT, ts TEXT, url TEXT, path TEXT, body TEXT, extra TEXT, updated_at TEXT,
  kind TEXT, origin_updated TEXT);
CREATE INDEX IF NOT EXISTS idx_items_src_ts ON items(source, ts);
CREATE INDEX IF NOT EXISTS idx_items_container ON items(container, ts);
"""
ITEMS_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
  title, body, container_name, author, content='items', content_rowid='rowid', tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
  INSERT INTO items_fts(rowid, title, body, container_name, author)
  VALUES (new.rowid, new.title, new.body, new.container_name, new.author); END;
CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
  INSERT INTO items_fts(items_fts, rowid, title, body, container_name, author)
  VALUES ('delete', old.rowid, old.title, old.body, old.container_name, old.author); END;
CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
  INSERT INTO items_fts(items_fts, rowid, title, body, container_name, author)
  VALUES ('delete', old.rowid, old.title, old.body, old.container_name, old.author);
  INSERT INTO items_fts(rowid, title, body, container_name, author)
  VALUES (new.rowid, new.title, new.body, new.container_name, new.author); END;
"""
# 飞书湖（feishu-kb 的 kb.sqlite）在 items 之外的表；云端从 brain-lake 重建时照建
KB_EXTRA = """
CREATE TABLE IF NOT EXISTS docs(
  token TEXT PRIMARY KEY, url TEXT, title TEXT, type TEXT, owner TEXT, update_time INTEGER,
  fetched_update_time INTEGER, path TEXT, status TEXT, error TEXT, found_by TEXT, checked_at TEXT, folders TEXT);
CREATE TABLE IF NOT EXISTS chats(
  chat_id TEXT PRIMARY KEY, name TEXT, mode TEXT, external INTEGER, extra TEXT);
CREATE TABLE IF NOT EXISTS tags(container TEXT, tag TEXT, PRIMARY KEY(container, tag));
"""
SESSIONS_TABLES = """
CREATE TABLE IF NOT EXISTS sessions(
  session_id TEXT PRIMARY KEY, source TEXT, title TEXT, cwd TEXT, project TEXT, trigger TEXT,
  started TEXT, ended TEXT, n_turns INTEGER, n_human INTEGER, file TEXT, url TEXT, path TEXT,
  carded_turns INTEGER DEFAULT 0, card_path TEXT, carded_at TEXT, extra TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, size INTEGER, mtime REAL, session_id TEXT, harvested_at TEXT);
CREATE TABLE IF NOT EXISTS imports(key TEXT PRIMARY KEY, updated TEXT, imported_at TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
LAKE_SCHEMA = ITEMS_TABLE + ITEMS_FTS + SESSIONS_TABLES


def lake_db(home: Path, readonly: bool = False) -> sqlite3.Connection:
    path = home / "lake.sqlite"
    if readonly:
        if not path.exists():
            raise SystemExit(f"找不到原始湖：{path}（先运行 sessions.py harvest）")
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    else:
        home.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=60)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(LAKE_SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def meta_get(conn, key: str, default=None):
    r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def meta_set(conn, key: str, value) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False)))


URL_RE = re.compile(r"https?://[^\s<>\"'`）)\]】，。、；;|\\]+")


def find_urls(text: str, limit: int = 50) -> list[str]:
    out = []
    for u in URL_RE.findall(text or ""):
        u = u.rstrip(".,:;!?*_~")
        if u not in out:
            out.append(u)
        if len(out) >= limit:
            break
    return out


def clip(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n].rstrip() + f"…（截断，原长 {len(s)} 字）"


def find_claude_bin(cfg: dict) -> str | None:
    if cfg.get("claude_bin") and Path(os.path.expanduser(cfg["claude_bin"])).exists():
        return os.path.expanduser(cfg["claude_bin"])
    for c in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if c.exists():
            return str(c)
    from shutil import which
    return which("claude")


def clean_child_env(extra: dict | None = None) -> dict:
    """给 claude -p 子进程用的环境：去掉桌面版注入的会话变量，带上防递归标记。"""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE_CODE_") or k.startswith("CLAUDE_AGENT_SDK") or k in
                   ("CLAUDECODE", "CLAUDE_PID", "ANTHROPIC_BASE_URL", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR"))}
    env["SECOND_BRAIN_CHILD"] = "1"
    env.update(extra or {})
    return env


def deny_patterns(repo: Path) -> list[tuple[str, re.Pattern]]:
    pats = [(f"内置规则 {i + 1}", p) for i, p in enumerate(SECRET_PATTERNS)]
    pats += [("键值形式的密钥", SECRET_KV), ("中文密码", SECRET_ZH), ("手机号", PHONE), ("证件号", IDCARD)]
    for i, raw in enumerate((yaml_file(repo / ".brain" / "redact.yml") or {}).get("deny_patterns") or []):
        try:
            pats.append((f"redact.yml 第 {i + 1} 条", re.compile(str(raw))))
        except re.error:
            pass
    return pats


class OutputRules:
    """脚本和 validate 共用同一套逐行检查，无需将内容写入日志。"""
    def __init__(self, repo):
        self.deny = deny_patterns(repo)
        self.aliases = load_aliases(repo)
        self.blocked = 0
        self.pending = set()

    def problem(self, line):
        for name, pat in self.deny:
            if pat.search(line) and MASK not in line:
                return f"命中密钥/敏感规则（{name}），内容不在报告里重复"
        if find_real_names(line, self.aliases):
            return "出现客户或人员真名（对照 .brain/local/aliases.yml 换成代号）"
        return None

    def ledger_line(self, row):
        line = json.dumps({k: v for k, v in row.items() if k != "_n"}, ensure_ascii=False)
        if self.problem(line):
            self.blocked += 1
            self.pending.update(row["evidence"])
            return None
        return line + "\n"

    def reference(self, ref):
        line = json.dumps(ref, ensure_ascii=False)
        if not self.problem(line):
            return line
        self.blocked += 1
        safe = dict(ref, note=BLOCKED_TEXT, author="", container="", url="")
        line = json.dumps(safe, ensure_ascii=False)
        if self.problem(line):
            self.pending.add(ref["ev"])
            return None
        return line

    def display(self, line):
        if not self.problem(line):
            return line
        self.blocked += 1
        _, sep, refs = line.rpartition(" ← ")
        return "- " + BLOCKED_TEXT + (sep + refs if sep else "")


BLOCKED_TEXT = "（内容已遮挡，见录音卡）"

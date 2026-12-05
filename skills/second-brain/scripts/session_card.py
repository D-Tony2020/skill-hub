#!/usr/bin/env python3
"""会话卡：Claude Code 会话结束时写一张会话卡（格式见知识仓库 .brain/schema.md）。

配置了 brain-lake 克隆（配置 brain_lake 或环境变量 BRAIN_LAKE）时，卡和过滤后的会话一起推到 brain-lake
（claude/cards/、claude/sessions/），由云端每日编译并入；没配置时照旧写进知识仓库的 inbox/agents/。

子命令：
  hook                         SessionEnd hook 入口：从 stdin 读 hook JSON，后台写卡并推送，立刻返回，不拖住会话退出
  session-start                SessionStart hook 入口：后台补推漏掉的会话；前台对本机知识仓库 git pull --ff-only（最多 8 秒）
  card --session <id> [--transcript <路径>] [--no-llm] [--push]
                               给一个会话写卡（只写还没写过卡的轮次）；会话还有未编译的卡就原地更新那张
  sweep [--idle-hours N] [--since YYYY-MM-DD] [--dry-run] [--push]
                               兜底：闲置超过 N 小时、还没写卡的会话补写卡（桌面端会话不一定触发 SessionEnd）
  push [--since YYYY-MM-DD]    把有变化的会话导出进队列并推到 brain-lake（session-start 的后台部分也是它）

卡的 7 项（意图、决策、产出、外部动作、输入材料、未完成、纠错）先按规则从转录里抽事实。
hook 和 session-start 只按规则写；手动 card / sweep 在 claude CLI 已登录且 card_llm 是 auto 时，
再让 claude -p 补写"意图、决策、未完成、纠错"（card_llm: always 连 hook 也补写，off 一律不补）。
写进仓库前一律脱敏：删密钥、手机号、证件号，客户真名换代号（.brain/local/aliases.yml）。
定时任务触发的会话、编译和写卡自己起的会话不写卡。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sbcommon import (SB_HOME, brain_repo, clean_child_env, clip, emit, find_claude_bin, find_urls, fmt, iso_min,  # noqa: E402
                      lake_db, load_aliases, load_config, load_project_map, log_line, now_bj, parse_ts, path_of,
                      project_for_cwd, rel_home, sanitize_for_brain, to_bj)
import lake as L  # noqa: E402
import sessions as S  # noqa: E402

LOG = SB_HOME / "logs" / "cards.log"
DECISION_HINT = re.compile(r"(就按|按这个|定了|确定|拍板|决定|就用|改成|不要|别用|先做|先不|只做|暂缓|放弃|选\s*\S|go ahead|用.+不用)")
CORRECTION_HINT = re.compile(r"(?i)(不对|错了|搞错|不是这样|不是这个|应该是|理解错|你漏了|漏掉|重新来|别再|不要再|又错|没听懂|wrong|not what i)")
PATH_HINT = re.compile(r"(?:[A-Za-z]:\\|~/|/c/Users/)[^\s\"'<>|，。；、）)]+")
CARD_KEYS = ["意图", "决策", "产出", "外部动作", "输入材料", "未完成", "纠错"]


# ---------------- 规则抽取 ----------------

def _first_line(s: str, n: int = 160) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip())
    return clip(s, n)


def _short_path(p: str, cwd: str) -> str:
    """会话目录下的文件写相对路径；Cowork 临时目录很长，缩成"工作区/…"。"""
    pn, cn = p.replace("\\", "/"), (cwd or "").replace("\\", "/").rstrip("/")
    if cn and pn.lower().startswith(cn.lower() + "/"):
        return pn[len(cn) + 1:]
    return rel_home(p)


def _cwd_label(cwd: str) -> str:
    if "scratch-workspaces" in (cwd or "").replace("\\", "/"):
        return "Cowork 临时工作区"
    return rel_home(cwd) or "—"


def rule_card(sess: S.Session, turns: list) -> dict:
    owner_turns = [t for t in turns if t.trigger in ("human", "parent")]
    sec = {k: [] for k in CARD_KEYS}
    for i, t in enumerate(owner_turns[:6]):
        who = "父会话" if t.trigger == "parent" else "用户"
        sec["意图"].append(f"【陈述·{who}】{_first_line(t.prompt, 220 if i == 0 else 120)}")
    if len(owner_turns) > 6:
        sec["意图"].append(f"……另有 {len(owner_turns) - 6} 轮用户消息，见原文")
    for t in owner_turns[1:]:
        if DECISION_HINT.search(t.prompt or "") and len(t.prompt) < 600:
            sec["决策"].append(f"【候选·待核】{_first_line(t.prompt, 140)}")
        if CORRECTION_HINT.search(t.prompt or "") and len(t.prompt) < 600:
            sec["纠错"].append(f"【候选·待核】{_first_line(t.prompt, 140)}")
    files, seen = [], set()
    for t in turns:
        for w in t.writes:
            m = re.match(r"(Write|Edit|MultiEdit|NotebookEdit) (.+?)(（\d+ 字）)?$", w["text"])
            if m:
                p = _short_path(m.group(2), sess.cwd)
                if p not in seen and "/Temp/" not in p and "\\Temp\\" not in m.group(2) and "scratchpad" not in p:
                    seen.add(p)
                    files.append(p)
            else:
                line = w["text"] + ("（失败）" if w["failed"] else "")
                if w["text"].startswith("Artifact「") or w["text"].startswith("Artifact publish"):
                    if line not in sec["产出"]:
                        sec["产出"].append(line)
                elif w["cat"] == "external" or re.search(r"git (push|commit|merge|tag)|gh (pr|issue|release)|lark-cli|"
                                                          r"ScheduledTask|schtasks|npm publish|skillhub", w["text"]):
                    if line not in sec["外部动作"]:
                        sec["外部动作"].append(clip(line, 220))
    if files:
        sec["产出"].insert(0, "改动的文件：" + "、".join(files[:12]) + (f" 等 {len(files)} 个" if len(files) > 12 else ""))
    for t in turns:
        for u in t.links:
            if re.search(r"/pull/\d+|/merge_requests/\d+|/issues/\d+|claude\.ai/(artifact|code/artifact)", u):
                line = f"链接：{u}"
                if line not in sec["产出"]:
                    sec["产出"].append(line)
    for t in owner_turns:
        for u in find_urls(t.prompt):
            if f"链接：{u}" not in sec["输入材料"]:
                sec["输入材料"].append(f"链接：{u}")
        for p in PATH_HINT.findall(t.prompt or ""):
            p = rel_home(p.rstrip(".,"))
            if f"本机文件：{p}" not in sec["输入材料"]:
                sec["输入材料"].append(f"本机文件：{p}")
        for a in t.attachments:
            sec["输入材料"].append(f"附件：{a}")
    if sec["输入材料"]:
        sec["输入材料"] = sec["输入材料"][:12] + ["（只记来源和名字，未复制内容）"]
    last = turns[-1] if turns else None
    recap = next((t.recap for t in reversed(turns) if t.recap), "")
    if recap:
        sec["未完成"].append(f"【陈述·Claude 收尾】{_first_line(recap, 300)}")
    elif last and last.reply:
        tail = last.reply.strip().split("\n\n")[-1]
        sec["未完成"].append(f"【陈述·Claude 最后一轮】{_first_line(tail, 240)}")
    return sec


# ---------------- LLM 补写 ----------------

LLM_PROMPT = """[second-brain:card] 你在给一次 Claude 会话写"会话卡"，供第二大脑的每日编译使用。下面是这次会话的摘录
（只有用户消息、每轮最终回复、写操作和链接）。只依据摘录，不要编造。

输出一个 JSON 对象，不要任何别的文字，键固定为：
"意图"、"决策"、"未完成"、"纠错"，每个值是字符串数组（没有就给空数组），每条一句话、不超过 80 字。
- 意图：用户让它做什么、为什么。用【陈述·用户】开头。
- 决策：用户在会话里拍板的选择和理由。只收用户明确同意或提出的；Agent 的建议没被采纳就不算。用【决策·用户】开头。
- 未完成：会话结束时没做完、等别人、待确认的事。
- 纠错：Claude 做错、被用户纠正的地方，写清错在哪、怎么改的。可作为评测候选的，在末尾加"→ eval 候选"。
不要写密码、密钥、手机号；不要大段引用原话（引用不超过 20 字）。

会话标题：{title}
工作目录：{cwd}

摘录：
{digest}
"""


def claude_logged_in(bin_path: str) -> bool:
    try:
        r = subprocess.run([bin_path, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                           timeout=30, env=clean_child_env())
        return bool(json.loads(r.stdout or "{}").get("loggedIn"))
    except Exception:
        return False


def llm_sections(cfg: dict, sess: S.Session, turns: list) -> dict | None:
    if str(cfg.get("card_llm", "auto")).lower() == "off":
        return None
    bin_path = find_claude_bin(cfg)
    if not bin_path or not claude_logged_in(bin_path):
        return None
    digest = "\n\n---\n\n".join(S.render_turn(t) for t in turns)
    if len(digest) > 60000:
        digest = digest[:20000] + "\n\n……（中间省略）……\n\n" + digest[-38000:]
    prompt = LLM_PROMPT.format(title=sess.title, cwd=rel_home(sess.cwd), digest=digest)
    work = SB_HOME / "work"
    work.mkdir(parents=True, exist_ok=True)
    # 提示词走 stdin（--tools 是变长参数，放在命令行末尾会把提示词吞掉）；不留转录、不起 MCP
    cmd = [bin_path, "-p", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config", "--tools", ""]
    if cfg.get("card_model"):
        cmd += ["--model", cfg["card_model"]]
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=240,
                           cwd=work, env=clean_child_env())
        out = json.loads(r.stdout or "{}")
        text = out.get("result") or ""
        m = re.search(r"\{[\s\S]*\}", text)
        data = json.loads(m.group(0)) if m else None
        if isinstance(data, dict):
            return {k: [str(x) for x in (data.get(k) or []) if str(x).strip()][:8] for k in ("意图", "决策", "未完成", "纠错")}
    except Exception as e:
        log_line(LOG, f"WARN llm 补写失败 {sess.session_id[:8]}: {type(e).__name__}: {e}")
    return None


# ---------------- 写卡 ----------------

def _turn_start(text: str | None) -> int | None:
    m = re.search(r"^turns:\s*(\d+)-(\d+)", text or "", re.M)
    return int(m.group(1)) - 1 if m else None


def _existing_turn_start(card: Path) -> int | None:
    try:
        return _turn_start(card.read_text(encoding="utf-8"))
    except OSError:
        return None


def render_card(cfg: dict, repo: Path, sess: S.Session, turns: list, start: int, project: str, sec: dict, by: str) -> str:
    aliases = load_aliases(repo)
    t0, t1 = parse_ts(turns[0].start), parse_ts(turns[-1].end or turns[-1].start)
    day = to_bj(turns[0].start)[:10]
    span = f"{to_bj(turns[0].start)}–{to_bj(turns[-1].end or turns[-1].start)[11:]}" if t0 and t1 and \
        to_bj(turns[0].start)[:10] == to_bj(turns[-1].end or turns[-1].start)[:10] else \
        f"{to_bj(turns[0].start)} – {to_bj(turns[-1].end or turns[-1].start)}"
    agent = sess.source if sess.source in ("claude-code", "cowork", "claude-chat", "claude-project") else "claude-code"
    pid = project if project and project != "unknown" else "unknown"
    fm = [
        "---",
        f"id: card-{sess.session_id[:8]}-{start + 1:03d}",
        "type: session-card",
        "visibility: private",
        f"as_of: {iso_min(now_bj())}",
        f"agent: {agent}",
        f"session: ev:claude/{sess.session_id}",
        f"time: {span}",
        f"project: {('proj-' + pid) if pid != 'unknown' and not pid.startswith('proj-') else pid}",
        f"turns: {start + 1}-{start + len(turns)}",
        f"generated_by: {by}",
        "---",
    ]
    title = sanitize_for_brain(sess.title or "（无标题）", aliases).replace("\n", " ")
    meta = [f"# {title}", "",
            f"- 日期：{day}；工作目录：{sanitize_for_brain(_cwd_label(sess.cwd), aliases)}"
            + (f"；分支 {sess.branch}" if sess.branch and sess.branch not in ("HEAD", "main", "master") else ""),
            f"- 原文：`ev:claude/{sess.session_id}`（`sessions.py get {sess.session_id} --whole`）", ""]
    body = []
    for k in CARD_KEYS:
        items = sec.get(k) or []
        body.append(f"## {k}\n")
        body += [f"- {sanitize_for_brain(x, aliases)}" for x in items] if items else \
            ["- 无" if k in ("产出", "外部动作", "输入材料", "纠错") else "- （未抽取到，编译时回原文核对）"]
        body.append("")
    return "\n".join(fm) + "\n\n" + "\n".join(meta) + "\n" + "\n".join(body)


def write_card(cfg: dict, session_id: str, transcript: Path | None = None, use_llm: bool = True, force: bool = False) -> dict:
    repo = brain_repo(cfg)
    home = path_of(cfg, "lake_home")
    conn = lake_db(home)
    try:
        row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        path = transcript or (Path(row["file"]) if row and row["file"] else None)
        if not path or not path.exists():
            hits = list(path_of(cfg, "claude_projects").glob(f"*/{session_id}.jsonl"))
            path = hits[0] if hits else None
        if not path:
            return {"status": "skip", "reason": "找不到转录", "session": session_id}
        sess = S.parse_transcript(path)
        S.store_session(conn, home, sess, cfg["owner"], load_project_map(repo))
        conn.commit()
        row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if sess.trigger in ("scheduled", "automation", "none"):
            return {"status": "skip", "reason": f"会话类型 {sess.trigger} 不写卡", "session": session_id}
        carded = int(row["carded_turns"] or 0)
        lake_on = L.lake_clone(cfg) is not None
        cp = row["card_path"] or ""
        start, pending, pending_rel = carded, None, None
        if lake_on:
            # 卡在 brain-lake：还没推的在 outbox，推了的看远端；远端没有了说明已被编译并入，从下一轮开新卡
            if cp.startswith("lake:"):
                s0 = _turn_start(L.card_text(cfg, cp[5:]))
                if s0 is not None:
                    start, pending_rel = s0, cp[5:]
        elif cp and not cp.startswith("lake:") and Path(cp).exists():
            pending = Path(cp)
            s0 = _existing_turn_start(pending)
            start = s0 if s0 is not None else carded
        if force:
            start = 0
        turns = sess.turns[start:]
        if not any(t.trigger in ("human", "parent") for t in turns):
            return {"status": "skip", "reason": "没有新的用户消息", "session": session_id}
        sec = rule_card(sess, turns)
        by = "rules"
        if use_llm:
            extra = llm_sections(cfg, sess, turns)
            if extra:
                for k, v in extra.items():
                    if v:
                        sec[k] = v
                by = "rules+llm"
        project = project_for_cwd(sess.cwd, load_project_map(repo))
        text = render_card(cfg, repo, sess, turns, start, project, sec, by)
        day = to_bj(turns[-1].end or turns[-1].start)[:10]
        if lake_on:
            rel = pending_rel
            if not rel:
                base = f"{L.CARDS_DIR}/{day}-{session_id[:8]}"
                rel, n = base + ".md", 2
                while L.card_text(cfg, rel) is not None:
                    rel, n = f"{base}-{n}.md", n + 1
            target = L.outbox_put(rel, text.encode("utf-8"))
            stored = "lake:" + rel
        else:
            inbox = repo / "inbox" / "agents"
            inbox.mkdir(parents=True, exist_ok=True)
            if pending:
                target = pending
            else:
                target = inbox / f"{day}-{session_id[:8]}.md"
                n = 2
                while target.exists():
                    target = inbox / f"{day}-{session_id[:8]}-{n}.md"
                    n += 1
            tmp = target.with_suffix(".md.tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            os.replace(tmp, target)
            stored = str(target)
        conn.execute("UPDATE sessions SET carded_turns=?, card_path=?, carded_at=? WHERE session_id=?",
                     (start + len(turns), stored, fmt(now_bj()), session_id))
        conn.commit()
    finally:
        conn.close()
    log_line(LOG, f"card {session_id[:8]} turns {start + 1}-{start + len(turns)} by={by} -> {target.name}")
    return {"status": "ok", "session": session_id, "card": str(target), "turns": f"{start + 1}-{start + len(turns)}", "by": by}


def mark_compiled(cfg: dict, card_paths: list[Path]) -> None:
    """编译并入并删掉卡以后调用：清掉 sessions.card_path，下次写卡从下一轮开始新卡。"""
    home = path_of(cfg, "lake_home")
    if not (home / "lake.sqlite").exists():
        return
    conn = lake_db(home)
    try:
        for p in card_paths:
            conn.execute("UPDATE sessions SET card_path=NULL WHERE card_path=?", (str(p),))
        conn.commit()
    finally:
        conn.close()


def sweep(cfg: dict, idle_hours: float | None = None, since: str | None = None, dry: bool = False,
          use_llm: bool = True, harvest: bool = True) -> dict:
    if harvest:
        S.harvest(cfg)
    idle = float(idle_hours if idle_hours is not None else cfg.get("card_idle_hours") or 2)
    since = since or cfg.get("cards_since") or now_bj().strftime("%Y-%m-%d")
    cutoff = fmt(now_bj() - timedelta(hours=idle))
    conn = lake_db(path_of(cfg, "lake_home"))
    rows = conn.execute("SELECT session_id, title, ended, n_turns, carded_turns, trigger FROM sessions "
                        "WHERE trigger IN ('human', 'child') AND ended >= ? AND ended <= ? AND n_turns > COALESCE(carded_turns, 0) "
                        "AND source IN ('claude-code', 'cowork') ORDER BY ended", (since, cutoff)).fetchall()
    conn.close()
    out = {"status": "ok", "since": since, "idle_hours": idle, "candidates": len(rows), "written": [], "skipped": []}
    for r in rows:
        if dry:
            out["written"].append({"session": r["session_id"], "title": r["title"], "ended": r["ended"]})
            continue
        res = write_card(cfg, r["session_id"], use_llm=use_llm)
        (out["written"] if res.get("status") == "ok" else out["skipped"]).append(res)
    return out


# ---------------- 推到 brain-lake ----------------

PUSH_DAYS = 14   # session-start 只比对最近两周有动静的会话；全量回填用 sessions.py push-backfill


def push_changed(cfg: dict, session_ids: list[str] | None = None, since: str | None = None, refresh: bool = True) -> dict:
    """把有变化的会话（.md + .json）导出进 outbox，连同 outbox 里排队的会话卡一起推到 brain-lake。"""
    if L.lake_clone(cfg) is None:
        return {"status": "skip", "reason": "没有配置 brain-lake 克隆（配置 brain_lake 或环境变量 BRAIN_LAKE）"}
    if refresh:   # 和远端比对之前先拉一次，免得把远端已有的文件再排进队列
        L.refresh(cfg)
    home = path_of(cfg, "lake_home")
    out = {}
    if (home / "lake.sqlite").exists():
        conn = lake_db(home, readonly=True)
        try:
            out["export"] = L.enqueue_sessions(cfg, conn, session_ids=session_ids, since=since)
        finally:
            conn.close()
    out["push"] = L.flush(cfg)
    out["status"] = out["push"].get("status")
    return out


def hook_llm(cfg: dict) -> bool:
    return str(cfg.get("card_llm") or "").lower() == "always"


def worker_end(cfg: dict, sid: str, transcript: Path | None) -> dict:
    """SessionEnd 的后台部分：写卡（规则版），再把这个会话和卡推到 brain-lake。"""
    L.refresh(cfg)   # 先看远端：上一张卡如果已被编译删掉，这次从下一轮开新卡
    try:
        res = {"card": write_card(cfg, sid, transcript, use_llm=hook_llm(cfg))}
    except (Exception, SystemExit) as e:   # 写卡失败也照样推会话
        res = {"card": {"status": "error", "error": f"{type(e).__name__}: {e}"}}
    res["lake"] = push_changed(cfg, session_ids=[sid], refresh=False)
    return res


def worker_start(cfg: dict) -> dict:
    """SessionStart 的后台部分：收割 → 解析丢进来的导出包 → 闲置会话补卡 → 有变化的会话补推。"""
    res = {"harvest": {k: v for k, v in S.harvest(cfg).items() if k != "errors"}}
    res["import_export"] = S.import_dropped_exports(cfg)
    L.refresh(cfg)
    if cfg.get("brain_repo"):
        sw = sweep(cfg, use_llm=hook_llm(cfg), harvest=False)
        res["cards"] = {"written": len(sw["written"]), "skipped": len(sw["skipped"])}
    since = fmt(now_bj() - timedelta(days=PUSH_DAYS))[:10]
    res["lake"] = push_changed(cfg, since=since, refresh=False)
    return res


def pull_brain(cfg: dict, timeout: int = 8) -> dict:
    """本机知识仓库 git pull --ff-only：云端编译推上去的日回顾、now.md 马上能读到。超时就放弃，不拖住会话。"""
    repo = path_of(cfg, "brain_repo") if cfg.get("brain_repo") else None
    if not repo or not (repo / ".git").exists():
        return {"status": "skip", "reason": "没有配置知识仓库"}
    try:
        r = subprocess.run(["git", "-C", str(repo), "pull", "--ff-only", "-q"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           env={**os.environ, **L.GIT_ENV}, stdin=subprocess.DEVNULL)
        return {"status": "ok" if r.returncode == 0 else "error", "detail": (r.stderr or r.stdout).strip()[-300:]}
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}


# ---------------- hook 入口 ----------------

def _spawn(args: list[str]) -> None:
    """起一个脱离当前会话的后台进程（hook 返回后它继续跑）。"""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    out = open(LOG.parent / "card-worker.log", "a", encoding="utf-8")
    kw = dict(stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=clean_child_env(), close_fds=True)
    if os.name == "nt":
        # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW：给 worker 一个看不见的控制台，它跑的 git 等子进程都继承它。
        # 不能加 DETACHED_PROCESS：那样 CREATE_NO_WINDOW 会被忽略，worker 没有控制台，
        # 每个子进程都会新开一个控制台，Win11 默认交给 Windows Terminal，就是一串抢焦点的空白窗口。
        flags = 0x00000200 | 0x08000000
        try:
            subprocess.Popen(args, creationflags=flags | 0x01000000, **kw)  # 能脱离作业对象就脱离
        except OSError:
            subprocess.Popen(args, creationflags=flags, **kw)
    else:
        subprocess.Popen(args, start_new_session=True, **kw)


def _read_hook_input() -> dict:
    raw = sys.stdin.read() if sys.stdin and not sys.stdin.isatty() else ""
    return json.loads(raw) if raw.strip() else {}


def hook() -> int:
    """SessionEnd hook：不阻塞，不报错（任何异常都只写日志），后台进程去写卡和推送。"""
    try:
        if os.environ.get("SECOND_BRAIN_CHILD"):
            return 0
        data = _read_hook_input()
        sid = data.get("session_id") or ""
        if not sid:
            return 0
        args = [sys.executable, str(Path(__file__).resolve()), "worker-end", "--session", sid]
        if data.get("transcript_path"):
            args += ["--transcript", data["transcript_path"]]
        _spawn(args)
        log_line(LOG, f"hook {data.get('hook_event_name', 'SessionEnd')} {sid[:8]} reason={data.get('reason', '')} -> worker")
    except (Exception, SystemExit) as e:
        try:
            log_line(LOG, f"ERROR hook {type(e).__name__}: {e}")
        except Exception:
            pass
    return 0


def session_start() -> int:
    """SessionStart hook：后台补推，前台拉一下知识仓库。stdout 不输出任何东西（会进会话上下文），任何异常只写日志。"""
    t0 = time.time()
    try:
        if os.environ.get("SECOND_BRAIN_CHILD"):
            return 0
        try:
            data = _read_hook_input()
        except ValueError:
            data = {}
        _spawn([sys.executable, str(Path(__file__).resolve()), "worker-start"])
        pull = pull_brain(load_config())
        log_line(LOG, f"session-start {(data.get('session_id') or '')[:8]} source={data.get('source', '')} "
                      f"pull={pull.get('status')} {round(time.time() - t0, 1)}s -> worker")
    except (Exception, SystemExit) as e:
        try:
            log_line(LOG, f"ERROR session-start {type(e).__name__}: {e}")
        except Exception:
            pass
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="会话卡")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hook")
    sub.add_parser("session-start")
    c = sub.add_parser("card")
    c.add_argument("--session", required=True)
    c.add_argument("--transcript")
    c.add_argument("--no-llm", action="store_true")
    c.add_argument("--force", action="store_true", help="从第一轮重写")
    c.add_argument("--push", action="store_true", help="写完推到 brain-lake")
    s = sub.add_parser("sweep")
    s.add_argument("--idle-hours", type=float)
    s.add_argument("--since")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--no-llm", action="store_true")
    s.add_argument("--push", action="store_true", help="补完推到 brain-lake")
    p = sub.add_parser("push")
    p.add_argument("--since", help="只比对这天以后结束的会话（默认最近 14 天）")
    w = sub.add_parser("worker-end")
    w.add_argument("--session", required=True)
    w.add_argument("--transcript")
    sub.add_parser("worker-start")
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        return hook()
    if a.cmd == "session-start":
        return session_start()
    cfg = load_config()
    if a.cmd in ("worker-end", "worker-start"):
        try:
            res = worker_end(cfg, a.session, Path(a.transcript) if a.transcript else None) if a.cmd == "worker-end" \
                else worker_start(cfg)
            log_line(LOG, f"{a.cmd} " + json.dumps(res, ensure_ascii=False, default=str)[:1500])
        except (Exception, SystemExit) as e:
            log_line(LOG, f"ERROR {a.cmd} {type(e).__name__}: {e}")
            return 1
        return 0
    if a.cmd == "card":
        try:
            res = write_card(cfg, a.session, Path(a.transcript) if a.transcript else None, use_llm=not a.no_llm, force=a.force)
            if a.push:
                res["lake"] = push_changed(cfg, session_ids=[a.session])
            emit(res)
        except SystemExit:
            raise
        except Exception as e:
            log_line(LOG, f"ERROR card {a.session[:8]}: {type(e).__name__}: {e}")
            raise
        return 0
    if a.cmd == "push":
        emit(push_changed(cfg, since=a.since or fmt(now_bj() - timedelta(days=PUSH_DAYS))[:10]))
        return 0
    res = sweep(cfg, a.idle_hours, a.since, a.dry_run, use_llm=not a.no_llm)
    if a.push and not a.dry_run:
        res["lake"] = push_changed(cfg, since=res["since"])
    emit(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())

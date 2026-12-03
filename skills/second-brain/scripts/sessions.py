#!/usr/bin/env python3
"""agent-sessions：把 Claude 的会话收进本机原始湖，条目格式与 feishu-kb 一致。

来源：
  - Claude Code / Cowork：本机 ~/.claude/projects/<目录>/<session>.jsonl（Cowork 的转录也落在这里）
  - Claude Chat / Projects：claude.ai「设置 → 隐私 → 导出数据」得到的 zip（手动导出，这里只解析）

每一轮（用户发一句话到下一句话之前）存成一条，只保留：用户消息、这一轮的最终回复、写操作的工具调用
（改文件、commit、推送、发布、发消息……）、出现的链接、收尾小结。只读工具的输出一律丢掉。
永不读取 .credentials.json、session-env、shell-snapshots；疑似密钥在入库前遮掉。

存储：~/agent-sessions/（可用 AGENT_SESSIONS_HOME 或配置 lake_home 改）
  lake.sqlite   items（与 feishu-kb 同字段）+ 全文索引；sessions 表是每个会话一行
  sessions/<YYYY-MM>/<日期> <标题>__<会话前 8 位>.md   人和 Grep 直接读
  README.md     自动生成的总览

子命令（stdout 只输出一个 JSON）：
  harvest [--full] [--file 路径]     增量收割本机转录（只处理有变化的文件）
  import-export <zip 或目录> [--force] 解析 claude.ai 导出包
  search <词> [--source] [--since] [--until] [--project] [--limit] [--text]
  get <id> [--whole]                 取一条；--whole 取整个会话
  list [--date YYYY-MM-DD]           某天有动静的会话
  status
  push-backfill [--out 目录] [--no-push] [--harvest]
                                     把整个原始湖按 brain-lake 的目录（claude/sessions/<YYYY-MM>/<sid>.md|.json）导出：
                                     默认放进队列并推到 brain-lake 克隆（远端没有 state/second-brain.json 时顺带用本机的
                                     编译记录初始化）；--out 只写到那个目录，不碰 git
全局参数 --lake <brain-lake 路径>：search / get / list / status 改查从 brain-lake 重建的会话湖（云端用）。
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sbcommon import (NEVER_READ, SB_HOME, clip, day_bounds, emit, find_urls, fmt, lake_db, load_config, load_project_map,  # noqa: E402
                      log_line, mask_secrets, meta_get, meta_set, now_bj, parse_ts, path_of, project_for_cwd,
                      safe_name, to_bj)

PROMPT_MAX = 20000
AUTOMATION_MARK = "[second-brain:"   # 编译、写卡时 claude -p 的提示词以此开头，这类会话不写卡、不进日回顾
REPLY_MAX = 4000
_KINDS = ("user", "assistant", "custom-title", "agent-name", "frame-link")
# 先按字面量粗筛再 json.loads：转录里大头是 api-request 等记录，跳过它们收割快一个量级
WANTED = tuple(f'"type":"{k}"' for k in _KINDS) + tuple(f'"type": "{k}"' for k in _KINDS)

# ---------------- 工具调用分类 ----------------

FILE_WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
SKIP_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch", "ToolSearch", "TaskStop", "TaskGet", "TaskList",
              "TaskOutput", "ScheduleWakeup", "Monitor", "ReadNotifications", "AskUserQuestion", "EnterPlanMode",
              "ExitPlanMode", "Agent", "Task", "TodoWrite", "ListAgents", "LS", "BashOutput", "KillShell",
              "mcp__ccd_turn__update_plan"}
WRITE_SHELL = re.compile(r"""(?ix)
   \bgit\s+(?:-C\s+\S+\s+)?(commit|push|merge|rebase|reset|tag|cherry-pick|revert|rm|mv|worktree\s+add|branch\s+-[dDmM]|checkout\s+-b|switch\s+-c|clone|init|stash)\b
 | \bgh\s+(pr|issue|release|repo|gist|workflow|secret|label)\s+(create|merge|close|edit|comment|delete|review|ready|reopen|run|set|fork|clone)\b
 | \bgh\s+api\b.*(-X\s*(POST|PATCH|PUT|DELETE)|--method\s+(POST|PATCH|PUT|DELETE)|\s-f\s)
 | \b(rm|rmdir|mv|cp|mkdir|touch|ln|chmod|unzip|tar\s+-x|curl\s+[^|]*\s-o|wget)\s
 | \b(Remove-Item|Move-Item|Copy-Item|New-Item|Rename-Item|Set-Content|Add-Content|Out-File|Expand-Archive|Set-ItemProperty|New-ItemProperty)\b
 | \b(Register|Unregister|Set|Start|Stop|Enable|Disable)-ScheduledTask\b|\bschtasks\b
 | \b(npm|pnpm|yarn)\s+(publish|install|i|add|uninstall|run\s+publish)\b|\bnpx\s+\S*publish|\bpip\s+install\b|\bwinget\s+(install|uninstall)\b|\buv\s+(add|pip\s+install)\b
 | \blark-cli\s+\S+\s+\+?\S*(create|send|update|delete|write|reply|upload|share|patch|append|add|remove|move|transfer)\S*
 | \bclaude\s+(mcp\s+add|mcp\s+remove|plugin\s+install|plugin\s+uninstall|auth\s+login)\b
 | \bskillhub\s+(publish|install|upgrade|delete|suite)\b
 | \bdocker\s+(compose\s+)?(up|down|run|rm|build|push)\b
 | \bsed\s+-i\b|\btee\s|(?<![0-9&<\-=])>{1,2}\s*(?!/dev/null|\$null|&|NUL\b)[\w~./\\"'$]
 | \b(Stop-Process|taskkill|kill)\b|\b(shutdown|Restart-Computer)\b
""")
WRITE_VERB = re.compile(r"(?i)(create|update|delete|remove|send|write|publish|post|reply|share|upload|move|trash|rename|"
                        r"bind|unbind|set_|add_|apply|label|forward|archive|merge|submit|start_session|stop_session|"
                        r"copy|draft|respond|use_figma|generate|modify|insert|append|patch|transfer|approve|reject|"
                        r"comment|install|enable|disable|clear|schedule|cancel|invite|book|run_tool|run_model)")
READ_VERB = re.compile(r"(?i)^(get|list|search|read|fetch|find|query|status|help|guide|schema|check|whoami|"
                       r"screenshot|read_me|describe|preview|lookup|explain|view|zoom|cursor|tabs_context)")


def _short_input(inp: dict, n: int = 240) -> str:
    """把工具入参缩成一行：长字段只记长度（正文本身不进湖）。"""
    if not isinstance(inp, dict):
        return clip(str(inp), n)
    parts = []
    for k, v in inp.items():
        if k in ("action_summary",):
            continue
        s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        parts.append(f"{k}={s}" if len(s) <= 120 else f"{k}=<{len(s)} 字>")
    return clip(" ".join(parts), n)


BULKY_FIELDS = {"content", "new_string", "old_string", "edits", "text", "body", "html", "widget_code", "source",
                "markdown", "stdin", "data", "new_source", "old_source"}


def _input_urls(inp, limit: int = 5) -> list[str]:
    """工具入参里的链接：跳过文件正文这类大字段（里面的链接是正文内容，不是这次动作的去向）。"""
    out: list[str] = []

    def walk(v, key=""):
        if key in BULKY_FIELDS:
            return
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v[:20]:
                walk(x, key)
        elif isinstance(v, str) and len(v) <= 2000:
            for u in find_urls(v):
                if u not in out:
                    out.append(u)

    walk(inp)
    return out[:limit]


def classify_tool(name: str, inp: dict) -> tuple[str, str] | None:
    """返回 (类别, 一行摘要)；只读工具返回 None。类别：write / external / recap / skill。"""
    inp = inp if isinstance(inp, dict) else {}
    if name in SKIP_TOOLS:
        return None
    if name in FILE_WRITE_TOOLS:
        p = inp.get("file_path") or inp.get("notebook_path") or ""
        extra = f"（{len(inp.get('content') or '')} 字）" if name == "Write" else ""
        return "write", f"{name} {p}{extra}"
    if name in SHELL_TOOLS:
        cmd = (inp.get("command") or "").strip()
        if WRITE_SHELL.search(cmd):
            return "write", "$ " + clip(cmd.replace("\r", "").replace("\n", " ⏎ "), 400)
        return None
    if name == "mcp__ccd_turn__wrap_up":
        return "recap", (inp.get("recap") or "").strip()
    if name == "Skill":
        return "skill", f"Skill {inp.get('skill', '')}"
    if name == "Artifact":
        act = inp.get("action") or "publish"
        if act in ("publish", "delete", "pin", "unpin"):
            return "external", f"Artifact {act} {inp.get('file_path') or inp.get('url') or inp.get('type_url') or ''}".strip()
        return None
    if name in ("ArtifactData", "ArtifactComments"):
        act = inp.get("action") or ""
        if act and not READ_VERB.match(act):
            return "external", f"{name} {act} {inp.get('url', '')}".strip()
        return None
    if name in ("SendMessage", "SendUserFile", "PushNotification", "CronCreate", "CronDelete", "RemoteTrigger"):
        return "external", f"{name} {_short_input(inp, 200)}"
    if name.startswith("mcp__"):
        parts = name.split("__")
        server, tool = (parts[1] if len(parts) > 1 else ""), parts[-1]
        server = re.sub(r"^[0-9a-f]{8}-[0-9a-f-]{27}$", "connector", server)
        if tool in ("computer", "browser_batch"):
            act = inp.get("action") or ""
            summ = inp.get("action_summary") or ""
            if summ and act in ("left_click", "double_click", "type", "key", "left_click_drag"):
                return "external", f"{server}.{tool} {summ}"
            return None
        if tool == "form_input":
            return "external", f"{server}.form_input {inp.get('action_summary', '')}".strip()
        if tool == "feishu_write" or (WRITE_VERB.search(tool) and not READ_VERB.match(tool)):
            return "external", f"{server}.{tool} {_short_input(inp)}"
        return None
    if WRITE_VERB.search(name) and not READ_VERB.match(name):
        return "external", f"{name} {_short_input(inp)}"
    return None


# ---------------- 转录解析 ----------------

SYS_BLOCKS = re.compile(r"<system-reminder>.*?</system-reminder>|<artifact-content-authored-by-others\s*/>|"
                        r"<local-command-(stdout|stderr)>.*?</local-command-(stdout|stderr)>|<command-message>.*?</command-message>|"
                        r"<command-args>\s*</command-args>", re.S)


def clean_prompt(text: str) -> str:
    text = SYS_BLOCKS.sub("", text or "")
    text = re.sub(r"</?pasted_content[^>]*>", "", text)
    text = re.sub(r"<command-name>(.*?)</command-name>", r"\1", text)
    text = re.sub(r"<command-args>(.*?)</command-args>", r" \1", text, flags=re.S)
    return text.strip()


# 桌面端自动塞进来的用户侧消息，不是人说的话
APP_EVENTS = ("[Request interrupted", "This session is being continued", "<side-sessions-event>",
              "The summarized conversation included", "<ci-monitor-event>", "<task-notification>")
RELAY = re.compile(r"^\s*<(?:relay|wake)(?:\s[^>]*)?>", re.S)
NOTE = re.compile(r"<note>(.*?)</note>", re.S)


def classify_prompt(rec: dict, text: str) -> tuple[str | None, str]:
    """用户侧消息是什么：human（人发的）/ parent（父会话或协调会话交给的任务）/ scheduled（定时任务）/ peer（别的会话发来的）/ None。"""
    origin = rec.get("origin") or {}
    kind = origin.get("kind")
    if RELAY.match(text or "") and kind in (None, "human"):
        notes = NOTE.findall(text)   # 先取 <note> 再清洗：note 正文里可能提到 system-reminder 之类的标签
        inner = "\n".join(clean_prompt(n) for n in notes) if notes else re.sub(r"<[^>]+>", " ", clean_prompt(text))
        inner = re.sub(r"\n\s+", "\n", inner).strip()
        return ("parent", "【协调会话交代】" + inner) if inner else (None, "")
    cleaned = clean_prompt(text)
    if not cleaned or cleaned.startswith(APP_EVENTS):
        return None, ""
    if kind == "peer":
        return "peer", cleaned
    if kind == "task-notification":
        return ("scheduled", cleaned) if origin.get("subkind") == "scheduled-trigger" else (None, "")
    if rec.get("isMeta") or rec.get("promptSource") == "system":
        return None, ""
    if kind is None and cleaned.startswith("Background (from the session that started this one)"):
        return "parent", cleaned
    return "human", cleaned


def _block_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


@dataclass
class Turn:
    idx: int
    trigger: str
    start: str
    prompt: str
    end: str = ""
    notes: list = field(default_factory=list)
    writes: list = field(default_factory=list)   # [{"cat","text","failed"}]
    links: list = field(default_factory=list)
    reply: str = ""
    recap: str = ""
    skills: list = field(default_factory=list)
    n_tools: int = 0
    attachments: list = field(default_factory=list)

    def add_links(self, urls):
        for u in urls:
            if u not in self.links:
                self.links.append(u)


@dataclass
class Session:
    session_id: str
    source: str
    file: str = ""
    title: str = ""
    cwd: str = ""
    branch: str = ""
    url: str = ""
    models: set = field(default_factory=set)
    turns: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def trigger(self) -> str:
        if self.extra.get("automation"):
            return "automation"
        kinds = {t.trigger for t in self.turns}
        for k in ("human", "parent", "scheduled"):
            if k in kinds:
                return {"parent": "child"}.get(k, k)
        return "none"

    @property
    def n_human(self) -> int:
        return sum(1 for t in self.turns if t.trigger in ("human", "parent"))


def agent_kind(cwd: str) -> str:
    c = (cwd or "").replace("\\", "/").lower()
    return "cowork" if "/scratch-workspaces/" in c else "claude-code"


def parse_transcript(path: Path) -> Session:
    if any(part in NEVER_READ for part in path.parts):
        raise ValueError(f"拒绝读取：{path}")
    s = Session(session_id=path.stem, source="claude-code", file=str(path))
    cur: Turn | None = None
    pending: list[str] = []
    last_text = ""
    tools: dict[str, dict] = {}
    agent_name = ""

    def close():
        if cur is not None:
            cur.reply = clip(("\n\n".join(pending) or last_text).strip(), REPLY_MAX)

    def new_turn(trigger, ts, prompt):
        nonlocal cur, pending, last_text
        close()
        cur = Turn(idx=len(s.turns), trigger=trigger, start=ts, end=ts, prompt=clip(prompt, PROMPT_MAX))
        cur.add_links(find_urls(prompt))
        s.turns.append(cur)
        pending, last_text = [], ""

    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not any(w in line for w in WANTED):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            if t == "custom-title":
                s.title = d.get("customTitle") or s.title
                continue
            if t == "agent-name":
                agent_name = d.get("agentName") or agent_name
                continue
            if t == "frame-link":
                if cur is not None and d.get("frameUrl"):
                    cur.add_links([d["frameUrl"]])
                    note = f"Artifact「{d.get('title') or ''}」{d['frameUrl']}"
                    if not any(note == w["text"] for w in cur.writes):
                        cur.writes.append({"cat": "external", "text": note, "failed": False})
                continue
            if t not in ("user", "assistant") or d.get("isSidechain"):
                continue
            ts = d.get("timestamp") or ""
            s.cwd = d.get("cwd") or s.cwd
            s.branch = d.get("gitBranch") or s.branch
            msg = d.get("message") if isinstance(d.get("message"), dict) else {}
            content = msg.get("content")
            if t == "user":
                blocks = content if isinstance(content, list) else []
                results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
                for r in results:
                    w = tools.get(r.get("tool_use_id"))
                    if not w:
                        continue
                    if r.get("is_error"):
                        w["failed"] = True
                    if w["cat"] in ("write", "external") and cur is not None:
                        cur.add_links(find_urls(_block_text(r.get("content")), limit=5))
                if results:
                    if cur is not None:
                        cur.end = ts or cur.end
                    continue
                text = content if isinstance(content, str) else _block_text(content)
                if not text:
                    continue
                kind, cleaned = classify_prompt(d, text)
                if kind in ("human", "parent", "scheduled"):
                    new_turn(kind, ts, cleaned)
                elif kind == "peer" and cur is not None:
                    cur.notes.append(clip(cleaned.replace("\n", " "), 300))
                continue
            # assistant
            if msg.get("model"):
                s.models.add(msg["model"])
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text" and (b.get("text") or "").strip():
                    if cur is None:
                        new_turn("none", ts, "")
                    pending.append(b["text"])
                    last_text = b["text"]
                    cur.add_links(find_urls(b["text"]))
                elif bt == "tool_use":
                    if cur is None:
                        new_turn("none", ts, "")
                    pending = []
                    cur.n_tools += 1
                    c = classify_tool(b.get("name") or "", b.get("input") or {})
                    if not c:
                        continue
                    cat, text = c
                    if cat == "recap":
                        cur.recap = clip(text, 1500)
                    elif cat == "skill":
                        if text not in cur.skills:
                            cur.skills.append(text)
                    else:
                        w = {"cat": cat, "text": text, "failed": False}
                        cur.writes.append(w)
                        tools[b.get("id")] = w
                        cur.add_links(_input_urls(b.get("input") or {}))
            if cur is not None and ts:
                cur.end = ts
    close()
    s.source = agent_kind(s.cwd)
    first = next((t.prompt for t in s.turns if t.prompt), "")
    if first.startswith(AUTOMATION_MARK):
        s.extra["automation"] = True
    s.title = s.title or agent_name or first.replace("【协调会话交代】", "")[:40].replace("\n", " ")
    s.turns = [t for t in s.turns if t.prompt or t.writes or t.reply]
    for i, t in enumerate(s.turns):
        t.idx = i
    return s


# ---------------- 渲染与入库 ----------------

TRIGGER_LABEL = {"human": "用户", "parent": "父会话交代的任务", "scheduled": "定时任务", "none": "（无用户消息）"}


def collapse_writes(writes: list) -> list[str]:
    """同一个动作连着出现多次（比如连续 Edit 同一个文件）合成一行"×N"。"""
    lines: list[list] = []
    for w in writes:
        text = w["text"] + ("（失败）" if w["failed"] else "")
        if lines and lines[-1][0] == text:
            lines[-1][1] += 1
        else:
            lines.append([text, 1])
    return [t if n == 1 else f"{t} ×{n}" for t, n in lines]


def render_turn(t: Turn) -> str:
    out = [f"**{TRIGGER_LABEL.get(t.trigger, t.trigger)}**（{to_bj(t.start)[11:]}）：{t.prompt}".rstrip("：")]
    if t.attachments:
        out.append("**附件**：" + "、".join(t.attachments))
    if t.notes:
        out.append("**收到的会话消息**\n" + "\n".join(f"- {n}" for n in t.notes))
    if t.skills:
        out.append("**用到的 Skill**：" + "、".join(x.replace("Skill ", "") for x in t.skills))
    if t.writes:
        out.append("**写操作**\n" + "\n".join(f"- {w['text']}{'（失败）' if w['failed'] else ''}" for w in t.writes))
    if t.links:
        out.append("**链接**\n" + "\n".join(f"- {u}" for u in t.links))
    if t.reply:
        out.append(f"**回复**：{t.reply}")
    if t.recap:
        out.append(f"**收尾**：{t.recap}")
    return mask_secrets("\n\n".join(out))


def item_id(s: Session, idx: int) -> str:
    prefix = "claude" if s.source in ("claude-code", "cowork") else s.source
    return f"{prefix}:{s.session_id}#{idx:03d}"


def store_session(conn, home: Path, s: Session, owner: str, pmap: dict) -> int:
    """把一个会话写进库：整会话重算，只改有变化的轮次；删掉多出来的旧轮次；重写 Markdown。"""
    project = project_for_cwd(s.cwd, pmap) if s.cwd else (s.extra.get("project") or "unknown")
    now = fmt(now_bj())
    old = {r["id"]: r for r in conn.execute("SELECT id, body, origin_updated FROM items WHERE container=?", (s.session_id,))}
    changed = 0
    keep = set()
    for t in s.turns:
        iid = item_id(s, t.idx)
        keep.add(iid)
        body = render_turn(t)
        end = to_bj(t.end or t.start)
        if iid in old and old[iid]["body"] == body and old[iid]["origin_updated"] == end:
            continue
        extra = {"cwd": s.cwd, "git_branch": s.branch, "project": project, "trigger": t.trigger,
                 "writes": [w["text"] for w in t.writes], "links": t.links, "n_tools": t.n_tools,
                 "file": s.file, **{k: v for k, v in s.extra.items() if k != "project"}}
        title = (t.prompt or t.reply or "").strip().split("\n")[0][:80]
        conn.execute("INSERT OR REPLACE INTO items(id, source, container, container_name, title, author, ts, url, path, body,"
                     " extra, updated_at, kind, origin_updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (iid, s.source, s.session_id, s.title, mask_secrets(title), owner if t.trigger == "human" else s.source,
                      to_bj(t.start), s.url, "", body, json.dumps(extra, ensure_ascii=False), now,
                      "scheduled" if t.trigger == "scheduled" else "turn", end))
        changed += 1
    for iid in set(old) - keep:
        conn.execute("DELETE FROM items WHERE id=?", (iid,))
        changed += 1
    started = to_bj(s.turns[0].start) if s.turns else ""
    ended = max((to_bj(t.end or t.start) for t in s.turns), default="")
    prev = conn.execute("SELECT path, carded_turns, card_path, carded_at FROM sessions WHERE session_id=?", (s.session_id,)).fetchone()
    rel = ""
    if s.turns:
        rel = f"sessions/{started[:7]}/{started[:10]} {safe_name(s.title, 50)}__{s.session_id[:8]}.md"
        if prev and prev["path"] and prev["path"] != rel:
            (home / prev["path"]).unlink(missing_ok=True)
        if changed or not (home / rel).exists():
            write_markdown(home / rel, s, project)
        conn.execute("UPDATE items SET path=? WHERE container=?", (rel, s.session_id))
    conn.execute("INSERT OR REPLACE INTO sessions(session_id, source, title, cwd, project, trigger, started, ended, n_turns,"
                 " n_human, file, url, path, carded_turns, card_path, carded_at, extra, updated_at)"
                 " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (s.session_id, s.source, s.title, s.cwd, project, s.trigger, started, ended, len(s.turns), s.n_human,
                  s.file, s.url, rel, prev["carded_turns"] if prev else 0, prev["card_path"] if prev else None,
                  prev["carded_at"] if prev else None,
                  json.dumps({"models": sorted(m for m in s.models if m), "branch": s.branch, **s.extra}, ensure_ascii=False), now))
    return changed


def write_markdown(path: Path, s: Session, project: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = [f"# {s.title}", "",
            f"- 会话：`{s.session_id}`（{s.source}）",
            f"- 时间：{to_bj(s.turns[0].start)} — {max(to_bj(t.end or t.start) for t in s.turns)}",
            f"- 工作目录：{s.cwd or '—'}" + (f"（分支 {s.branch}）" if s.branch and s.branch != "HEAD" else ""),
            f"- 项目：{project}"]
    if s.url:
        head.append(f"- 链接：{s.url}")
    body = [f"## 第 {t.idx + 1} 轮 · {to_bj(t.start)}\n\n{render_turn(t)}" for t in s.turns]
    path.write_text("\n".join(head) + "\n\n" + "\n\n".join(body) + "\n", encoding="utf-8")


# ---------------- harvest ----------------

def iter_transcripts(root: Path):
    if not root.is_dir():
        return
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name in NEVER_READ:
            continue
        for f in sorted(d.glob("*.jsonl")):   # 只要顶层会话文件；<session>/subagents/ 下的子代理不收
            yield f


def harvest(cfg: dict, full: bool = False, files: list[Path] | None = None) -> dict:
    home = path_of(cfg, "lake_home")
    root = path_of(cfg, "claude_projects")
    repo = path_of(cfg, "brain_repo") if cfg.get("brain_repo") else None
    pmap = load_project_map(repo)
    t0 = time.time()
    conn = lake_db(home)
    stats = {"scanned": 0, "changed_files": 0, "sessions": 0, "items_changed": 0, "errors": []}
    try:
        targets = files if files else list(iter_transcripts(root))
        for f in targets:
            stats["scanned"] += 1
            try:
                st = f.stat()
            except OSError:
                continue
            row = conn.execute("SELECT size, mtime FROM files WHERE path=?", (str(f),)).fetchone()
            if row and not full and row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1e-6:
                continue
            try:
                s = parse_transcript(f)
                stats["items_changed"] += store_session(conn, home, s, cfg["owner"], pmap)
                stats["sessions"] += 1
            except Exception as e:  # 一个坏文件不影响其他
                stats["errors"].append(f"{f.name}: {type(e).__name__}: {e}")
                continue
            conn.execute("INSERT OR REPLACE INTO files(path, size, mtime, session_id, harvested_at) VALUES (?,?,?,?,?)",
                         (str(f), st.st_size, st.st_mtime, f.stem, fmt(now_bj())))
            stats["changed_files"] += 1
            conn.commit()
        if not files:
            meta_set(conn, "last_harvest", {"at": fmt(now_bj()), **{k: v for k, v in stats.items() if k != "errors"},
                                            "errors": len(stats["errors"])})
        conn.commit()
        write_readme(conn, home)
    finally:
        conn.close()
    stats["took_s"] = round(time.time() - t0, 1)
    log_line(home / "logs" / "harvest.log", "harvest " + json.dumps({k: v for k, v in stats.items() if k != "errors"},
                                                                     ensure_ascii=False) + (f" errors={stats['errors'][:3]}" if stats["errors"] else ""))
    return stats


# ---------------- claude.ai 导出包 ----------------

def _read_export(path: Path) -> dict:
    """返回 {'conversations': [...], 'projects': [...]}；支持 zip、解压后的目录、单个 conversations.json。"""
    data = {"conversations": [], "projects": []}

    def take(name: str, raw: bytes):
        base = name.replace("\\", "/").split("/")[-1].lower()
        if base in ("conversations.json", "projects.json"):
            v = json.loads(raw.decode("utf-8"))
            data[base[:-5]].extend(v if isinstance(v, list) else v.get(base[:-5], []))
        elif name.replace("\\", "/").lower().split("/")[-2:-1] == ["projects"] and base.endswith(".json"):
            v = json.loads(raw.decode("utf-8"))
            if isinstance(v, dict):
                data["projects"].append(v)

    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.lower().endswith(".json"):
                    take(n, z.read(n))
    elif path.is_dir():
        for f in path.rglob("*.json"):
            take(str(f.relative_to(path)), f.read_bytes())
    elif path.is_file():
        take(path.name, path.read_bytes())
    else:
        raise SystemExit(f"找不到导出包：{path}")
    return data


def _msg_text(m: dict) -> str:
    content = m.get("content")
    if isinstance(content, list):
        t = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        if t.strip():
            return t
    return m.get("text") or ""


def conversation_to_session(conv: dict, project: dict | None) -> Session:
    uuid = conv.get("uuid") or conv.get("id") or ""
    s = Session(session_id=uuid, source="claude-project" if project else "claude-chat",
                title=(conv.get("name") or "").strip(), url=f"https://claude.ai/chat/{uuid}")
    if project:
        s.extra = {"claude_project": project.get("name") or "", "claude_project_uuid": project.get("uuid") or ""}
    cur: Turn | None = None
    pending: list[str] = []
    for m in conv.get("chat_messages") or []:
        sender = m.get("sender") or m.get("role")
        ts = m.get("created_at") or ""
        if sender == "human":
            if cur is not None:
                cur.reply = clip("\n\n".join(pending).strip() or cur.reply, REPLY_MAX)
            text = _msg_text(m)
            cur = Turn(idx=len(s.turns), trigger="human", start=ts, end=ts, prompt=clip(text, PROMPT_MAX))
            cur.add_links(find_urls(text))
            cur.attachments = [a.get("file_name") or a.get("name") or "" for a in (m.get("attachments") or []) + (m.get("files") or [])
                               if isinstance(a, dict)]
            cur.attachments = [a for a in cur.attachments if a]
            s.turns.append(cur)
            pending = []
            continue
        if cur is None:
            cur = Turn(idx=0, trigger="none", start=ts, end=ts, prompt="")
            s.turns.append(cur)
        cur.end = ts or cur.end
        for b in m.get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and (b.get("text") or "").strip():
                pending.append(b["text"])
                cur.add_links(find_urls(b["text"]))
            elif b.get("type") == "tool_use":
                pending = []
                name, inp = b.get("name") or "", b.get("input") or {}
                if name == "artifacts" and isinstance(inp, dict) and inp.get("command") in ("create", "update", "rewrite"):
                    cur.writes.append({"cat": "write", "failed": False,
                                       "text": f"Artifact {inp.get('command')} 「{inp.get('title') or inp.get('id') or ''}」"})
                    continue
                c = classify_tool(name, inp)
                if c and c[0] in ("write", "external"):
                    cur.writes.append({"cat": c[0], "text": c[1], "failed": False})
        if not (m.get("content") or []) and m.get("text"):
            pending.append(m["text"])
    if cur is not None:
        cur.reply = clip("\n\n".join(pending).strip() or cur.reply, REPLY_MAX)
    s.title = s.title or next((t.prompt for t in s.turns if t.prompt), "")[:40].replace("\n", " ")
    return s


def import_export(cfg: dict, path: Path, force: bool = False) -> dict:
    home = path_of(cfg, "lake_home")
    data = _read_export(path)
    projects = {p.get("uuid"): p for p in data["projects"] if isinstance(p, dict) and p.get("uuid")}
    conv_project = {}
    for p in projects.values():   # 有的导出把会话挂在项目下面
        for c in p.get("conversations") or []:
            cid = c.get("uuid") if isinstance(c, dict) else c
            if cid:
                conv_project[cid] = p
    conn = lake_db(home)
    stats = {"conversations": 0, "imported": 0, "skipped": 0, "projects": 0, "items_changed": 0}
    try:
        for conv in data["conversations"]:
            if not isinstance(conv, dict):
                continue
            stats["conversations"] += 1
            uuid = conv.get("uuid") or ""
            key, upd = f"chat:{uuid}", conv.get("updated_at") or ""
            row = conn.execute("SELECT updated FROM imports WHERE key=?", (key,)).fetchone()
            if row and row["updated"] == upd and not force:
                stats["skipped"] += 1
                continue
            proj = conv.get("project")
            pid = conv.get("project_uuid") or (proj.get("uuid") if isinstance(proj, dict) else proj)
            s = conversation_to_session(conv, projects.get(pid) or conv_project.get(uuid))
            if not s.turns:
                stats["skipped"] += 1
                continue
            stats["items_changed"] += store_session(conn, home, s, cfg["owner"], {})
            conn.execute("INSERT OR REPLACE INTO imports(key, updated, imported_at) VALUES (?,?,?)", (key, upd, fmt(now_bj())))
            stats["imported"] += 1
        for p in projects.values():
            uuid = p.get("uuid")
            key, upd = f"project:{uuid}", p.get("updated_at") or ""
            row = conn.execute("SELECT updated FROM imports WHERE key=?", (key,)).fetchone()
            if row and row["updated"] == upd and not force:
                continue
            docs = [f"- {d.get('filename') or d.get('name') or '未命名'}（{len(d.get('content') or '')} 字）"
                    for d in p.get("docs") or [] if isinstance(d, dict)]
            body = "\n\n".join(x for x in [
                f"**项目**：{p.get('name') or ''}", f"**说明**：{p.get('description') or ''}" if p.get("description") else "",
                f"**项目指令**：{clip(p.get('prompt_template') or '', 6000)}" if p.get("prompt_template") else "",
                "**知识文件**\n" + "\n".join(docs) if docs else ""] if x)
            conn.execute("INSERT OR REPLACE INTO items(id, source, container, container_name, title, author, ts, url, path, body,"
                         " extra, updated_at, kind, origin_updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (f"claude-project:{uuid}", "claude-project", uuid, p.get("name") or "", p.get("name") or "",
                          cfg["owner"], to_bj(p.get("created_at")), f"https://claude.ai/project/{uuid}", "",
                          mask_secrets(body), json.dumps({"docs": len(docs)}, ensure_ascii=False), fmt(now_bj()),
                          "project", to_bj(upd)))
            conn.execute("INSERT OR REPLACE INTO imports(key, updated, imported_at) VALUES (?,?,?)", (key, upd, fmt(now_bj())))
            stats["projects"] += 1
        meta_set(conn, "last_import", {"at": fmt(now_bj()), "file": str(path), **stats})
        conn.commit()
        write_readme(conn, home)
    finally:
        conn.close()
    log_line(home / "logs" / "harvest.log", "import-export " + json.dumps(stats, ensure_ascii=False) + f" {path}")
    return stats


def import_dropped_exports(cfg: dict) -> list[dict]:
    """每日任务用：解析 exports_dir 里还没处理过的导出包，处理过的挪进 done/。"""
    d = path_of(cfg, "exports_dir")
    out = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.zip")):
        try:
            res = import_export(cfg, f)
            done = d / "done"
            done.mkdir(exist_ok=True)
            f.replace(done / f.name)
            out.append({"file": f.name, **res})
        except Exception as e:
            out.append({"file": f.name, "error": f"{type(e).__name__}: {e}"})
    return out


# ---------------- 查询 ----------------

def write_readme(conn, home: Path) -> None:
    rows = conn.execute("SELECT source, COUNT(*) n, MAX(ts) last FROM items GROUP BY source ORDER BY source").fetchall()
    sess = conn.execute("SELECT source, COUNT(*) n FROM sessions GROUP BY source").fetchall()
    last = meta_get(conn, "last_harvest", {}) or {}
    imp = meta_get(conn, "last_import", {}) or {}
    lines = ["# agent-sessions · Claude 会话原始湖（只在本机）", "",
             f"更新时间：{fmt(now_bj())}（北京时间）。上次收割：{last.get('at', '—')}；上次解析导出包：{imp.get('at', '—')}。", "",
             "| 来源 | 会话数 | 条目（轮次）| 最近一条 |", "|---|---|---|---|"]
    sn = {r["source"]: r["n"] for r in sess}
    for r in rows:
        lines.append(f"| {r['source']} | {sn.get(r['source'], '—')} | {r['n']} | {r['last'] or '—'} |")
    lines += ["", "只保留用户消息、每轮最终回复、写操作、链接；只读工具的输出不收。原文在 `~/.claude/projects`。", "",
              "查询：`python <second-brain>/scripts/sessions.py search \"关键词\" --text`，"
              "`get <id> [--whole]`，`list --date YYYY-MM-DD`。也可以直接 Grep `sessions/`。"]
    (home / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_search(cfg, a) -> dict | None:
    conn = lake_db(path_of(cfg, "lake_home"), readonly=True)
    terms = [t for t in re.split(r"\s+", a.query.strip()) if t]
    where, params = [], []
    if a.source:
        srcs = a.source.split(",")
        where.append(f"i.source IN ({','.join('?' * len(srcs))})")
        params += srcs
    if a.since:
        where.append("i.ts >= ?")
        params.append(a.since)
    if a.until:
        where.append("i.ts <= ?")
        params.append(a.until + " 23:59")
    if a.project:
        where.append("json_extract(i.extra, '$.project') = ?")
        params.append(a.project)
    w = (" AND " + " AND ".join(where)) if where else ""
    if terms and all(len(t) >= 3 for t in terms):
        match = "{title body container_name} : (" + " AND ".join('"' + t.replace('"', '""') + '"' for t in terms) + ")"
        rows = conn.execute(f"SELECT i.* FROM items_fts JOIN items i ON i.rowid=items_fts.rowid WHERE items_fts MATCH ?{w} "
                            "ORDER BY bm25(items_fts) LIMIT ?", [match, *params, a.limit]).fetchall()
    else:
        conds = " AND ".join("(i.body LIKE ? OR i.title LIKE ? OR i.container_name LIKE ?)" for _ in terms) or "1=1"
        p = [x for t in terms for x in (f"%{t}%",) * 3]
        rows = conn.execute(f"SELECT i.* FROM items i WHERE {conds}{w} ORDER BY i.ts DESC LIMIT ?", [*p, *params, a.limit]).fetchall()
    home = path_of(cfg, "lake_home")
    res = []
    for r in rows:
        body = r["body"] or ""
        pos = min([body.find(t) for t in terms if body.find(t) >= 0] or [0])
        res.append({"id": r["id"], "source": r["source"], "ts": r["ts"], "session": r["container"], "where": r["container_name"],
                    "title": r["title"], "snippet": body[max(0, pos - 60): pos + 140].replace("\n", " "), "url": r["url"],
                    "path": str(home / r["path"]) if r["path"] else ""})
    conn.close()
    if a.text:
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"共 {len(res)} 条")
        for r in res:
            print(f"[{r['source']}] {r['ts']} · {r['where']}\n  {r['snippet']}\n  {r['id']}  {r['path']}")
        return None
    return {"status": "ok", "count": len(res), "results": res}


def cmd_get(cfg, a) -> dict:
    home = path_of(cfg, "lake_home")
    conn = lake_db(home, readonly=True)
    sid = a.id.split(":", 1)[-1].split("#")[0] if ":" in a.id else a.id
    if a.whole or "#" not in a.id:
        s = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        rows = conn.execute("SELECT * FROM items WHERE container=? ORDER BY id", (sid,)).fetchall()
        if not rows:
            raise SystemExit(f"没有这个会话：{a.id}")
        out = {"status": "ok", "session": dict(s) if s else {"session_id": sid},
               "turns": [{"id": r["id"], "ts": r["ts"], "body": r["body"]} for r in rows]}
    else:
        r = conn.execute("SELECT * FROM items WHERE id=?", (a.id,)).fetchone()
        if not r:
            raise SystemExit(f"没有这一条：{a.id}")
        out = {"status": "ok", "item": dict(r)}
    conn.close()
    return out


def sessions_on(conn, date: str) -> list[dict]:
    lo, hi = day_bounds(date)
    rows = conn.execute("SELECT DISTINCT container FROM items WHERE origin_updated >= ? AND origin_updated < ?", (lo, hi)).fetchall()
    out = []
    for r in rows:
        s = conn.execute("SELECT * FROM sessions WHERE session_id=?", (r["container"],)).fetchone()
        if s:
            out.append(dict(s))
    return sorted(out, key=lambda x: x["started"] or "")


def cmd_list(cfg, a) -> dict:
    conn = lake_db(path_of(cfg, "lake_home"), readonly=True)
    date = a.date or now_bj().strftime("%Y-%m-%d")
    res = sessions_on(conn, date)
    conn.close()
    return {"status": "ok", "date": date, "count": len(res),
            "sessions": [{k: s[k] for k in ("session_id", "source", "title", "project", "trigger", "started", "ended", "n_turns")} for s in res]}


def cmd_status(cfg, a) -> dict:
    home = path_of(cfg, "lake_home")
    conn = lake_db(home, readonly=True)
    out = {"status": "ok", "home": str(home),
           "items": {r["source"]: r["n"] for r in conn.execute("SELECT source, COUNT(*) n FROM items GROUP BY source")},
           "sessions": {r["source"]: r["n"] for r in conn.execute("SELECT source, COUNT(*) n FROM sessions GROUP BY source")},
           "last_harvest": meta_get(conn, "last_harvest"), "last_import": meta_get(conn, "last_import")}
    conn.close()
    return out


def push_backfill(cfg: dict, out_dir: Path | None = None, push: bool = True) -> dict:
    """一次性回填：原始湖里的全部会话按 brain-lake 目录导出。"""
    import lake as L   # 延迟导入：lake.py 重建会话湖时也会导入本模块
    if out_dir is None:
        L.refresh(cfg)   # 先拉远端，和远端一样的文件不再排队
    home = path_of(cfg, "lake_home")
    conn = lake_db(home, readonly=True)
    try:
        res = {"status": "ok", "export": L.enqueue_sessions(cfg, conn, out_dir=out_dir)}
    finally:
        conn.close()
    # 编译记录：云端第一次运行时据此判断哪些日期已经编过，不会把本机编过的日子再编一遍
    local = {}
    try:
        local = json.loads((SB_HOME / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    seed = {"compiled": local.get("compiled") or {}, "since": cfg.get("cards_since") or "", "owner": cfg.get("owner") or ""}
    seed_bytes = (json.dumps(seed, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    clone = L.lake_clone(cfg)
    if out_dir is not None:
        f = Path(out_dir) / L.STATE
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(seed_bytes)
            res["state_seeded"] = True
        return res
    if clone and (clone / ".git").exists():
        if L.remote_blob(clone, L.STATE, cfg.get("lake_branch") or "main") is None and L.outbox_get(L.STATE) is None:
            L.outbox_put(L.STATE, seed_bytes)
            res["state_seeded"] = True
    res["queued"] = len(L.outbox_files())
    if push:
        res["push"] = L.flush(cfg, rounds=2)
        if res["push"].get("status") != "ok":
            res["status"] = res["push"]["status"]
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lake", help="查 brain-lake 重建出来的会话湖（云端用；只对 search / get / list / status 有效）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("harvest")
    h.add_argument("--full", action="store_true", help="忽略文件指纹，全部重算")
    h.add_argument("--file", action="append", help="只处理这些转录文件")
    ie = sub.add_parser("import-export")
    ie.add_argument("path")
    ie.add_argument("--force", action="store_true")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--source")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("--project")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--text", action="store_true")
    g = sub.add_parser("get")
    g.add_argument("id")
    g.add_argument("--whole", action="store_true")
    li = sub.add_parser("list")
    li.add_argument("--date")
    sub.add_parser("status")
    pb = sub.add_parser("push-backfill")
    pb.add_argument("--out", help="只写到这个目录（例如 brain-lake 的工作区），不碰 git")
    pb.add_argument("--no-push", action="store_true", help="只放进队列 ~/.second-brain/outbox/，不推")
    pb.add_argument("--harvest", action="store_true", help="先增量收割一次")
    a = ap.parse_args(argv)
    if a.lake:
        if a.cmd not in ("search", "get", "list", "status"):
            raise SystemExit("--lake 只用于 search / get / list / status")
        import lake as L
        L.activate(L.resolve(a.lake, use_env=False))
    cfg = load_config()
    if a.cmd == "push-backfill":
        if a.harvest:
            harvest(cfg)
        emit(push_backfill(cfg, Path(a.out).expanduser() if a.out else None, push=not a.no_push))
        return 0
    if a.cmd == "harvest":
        res = harvest(cfg, full=a.full, files=[Path(x) for x in a.file] if a.file else None)
    elif a.cmd == "import-export":
        res = import_export(cfg, Path(a.path).expanduser(), force=a.force)
    elif a.cmd == "search":
        res = cmd_search(cfg, a)
    elif a.cmd == "get":
        res = cmd_get(cfg, a)
    elif a.cmd == "list":
        res = cmd_list(cfg, a)
    else:
        res = cmd_status(cfg, a)
    if res is not None:
        emit(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())

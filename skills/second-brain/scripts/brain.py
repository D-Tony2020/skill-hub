#!/usr/bin/env python3
"""second-brain 每日编译：读当天增量（飞书湖、Claude 会话湖、会话卡、Granola），写日回顾，
只把影响后续行动的变化更新进 now.md 和项目卡，每条结论挂 ev: 并登记 evidence/refs.jsonl；
校验（frontmatter、引用可解析、无密钥、无客户真名）通过后 commit + push 到 main。

云端模式（0.2.0 起的默认运行方式）：数据来自私有仓库 brain-lake（目录约定见 lake.py），
由 Claude 云端定时任务每天北京时间 22:00 运行，会话本身就是编译器，不调用 claude -p：
  cloud-daily   --lake L --brain B [--date D] [--owner 名字]
                                   选日期 → prepare → 打印编译提示词（纯文本，照着做）；没有要编的日期就打印一句话
  cloud-prepare --lake L --brain B [--date D]   同上，但只输出 JSON（提示词写进 runs/<D>/compile-prompt.md）
  cloud-finish  --lake L --brain B --date D [--no-push]
                                   validate → commit 并推送知识仓库 → 删掉 brain-lake 里已并入的会话卡、写编译状态、推回 brain-lake
  kb --lake L search "词" [--since D] [--source im] [--chat 名字] | get <id> [--context N] [--whole]
                                   查重建出来的飞书湖（云端没有 feishu-kb 的 kb.py）

子命令（stdout 只输出一个 JSON）：
  init --brain <仓库> [--lake <brain-lake 克隆>] [--owner 名字] [--cards-since YYYY-MM-DD]
                                   写 ~/.second-brain/config.json
  install-hook [--remove]          在 ~/.claude/settings.json 注册 / 移除 SessionEnd（写卡、推送）和 SessionStart（补推、拉仓库）hook
  prepare [--date D] [--lake L --brain B]
                                   生成当天编译输入 ~/.second-brain/runs/<D>/digest.md；--lake（或环境变量 BRAIN_LAKE）时数据来自 brain-lake
  prompt [--date D] [--lake L --brain B]   打印填好变量的编译提示词
  validate [--all] [--paths ...] [--lake L --brain B]
                                   校验仓库里改动的文件（--all 全部）
  commit [--date D] [--no-push]    删掉已并入的会话卡，提交并推送
  status [--lake L]                上次运行的结果、编过哪些日期
本机旧流程（已废弃，保留给没有 brain-lake 的环境）：
  compile [--date D] [--runner auto|claude|none]   claude -p 无人值守编译 / 机械汇总
  daily [--date D] [--runner ...] [--no-push]      收割 → 解析导出包 → 补会话卡 → prepare → compile → validate → commit
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sbcommon import (MASK, PHONE, IDCARD, SB_HOME, SECRET_KV, SECRET_PATTERNS, SECRET_ZH, SKILL_DIR, FileLock,  # noqa: E402
                      brain_repo, clean_child_env, clip, day_bounds, emit, find_claude_bin, find_real_names, fmt,
                      iso_min, lake_db, load_aliases, load_config, load_project_map, log_line, meta_get, now_bj,
                      parse_ts, path_of, project_for_chat, sanitize_for_brain, save_config, yaml_file, yaml_load,
                      aliases_file)
import lake as L  # noqa: E402
import sessions as S  # noqa: E402
import session_card as C  # noqa: E402

RUNS = SB_HOME / "runs"
LOGF = SB_HOME / "logs" / "daily.log"
LOCAL_STATUS = SB_HOME / "status.json"
COMPILE_MARK = "[second-brain:compile]"
TYPES = {"index", "now", "project-card", "decisions", "timeline", "evidence-index", "entity", "domain", "playbook",
         "eval", "journal", "profile", "session-card"}
EV_RE = re.compile(r"ev:[A-Za-z0-9_\-]+/[^\s，。、；;：:）)\]】`\"'<>|]+")
EV_FORMAT = re.compile(r"^ev:(feishu/(im|doc|minutes|calendar|task|approval)/[A-Za-z0-9_\-#@.:]+|granola/[A-Za-z0-9_\-]+|"
                       r"claude/[0-9A-Za-z\-]{8,}|local/\S+|gitlab/\S+|github/\S+)$")


def today() -> str:
    return now_bj().strftime("%Y-%m-%d")


def git(repo: Path, *args, check=True, input_text=None) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", input=input_text, env={**os.environ, **L.GIT_ENV})
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])} 失败：{(r.stderr or r.stdout).strip()[-400:]}")
    return r


# ---------------- init / install-hook ----------------

def cmd_init(a) -> dict:
    cfg = load_config()
    repo = Path(a.brain).expanduser().resolve()
    if not (repo / ".brain").is_dir() or not (repo / ".git").exists():
        raise SystemExit(f"{repo} 不像知识仓库（需要有 .brain/ 和 .git）")
    cfg["brain_repo"] = str(repo).replace("\\", "/")
    if a.owner:
        cfg["owner"] = a.owner
    if getattr(a, "lake", None):
        clone = Path(a.lake).expanduser().resolve()
        if not (clone / ".git").exists():
            raise SystemExit(f"{clone} 不是 git 克隆（先 git clone brain-lake 到这里）")
        cfg["brain_lake"] = str(clone).replace("\\", "/")
    cfg["cards_since"] = a.cards_since or cfg.get("cards_since") or today()
    save_config(cfg)
    for d in (path_of(cfg, "exports_dir"), RUNS, SB_HOME / "logs"):
        d.mkdir(parents=True, exist_ok=True)
    return {"status": "ok", "config": str(SB_HOME / "config.json"), "brain_repo": cfg["brain_repo"],
            "brain_lake": cfg.get("brain_lake") or None, "lake_home": str(path_of(cfg, "lake_home")),
            "cards_since": cfg["cards_since"]}


HOOKS = (("SessionEnd", "hook"), ("SessionStart", "session-start"))


def hook_entries() -> dict:
    """install-hook 写进 settings.json 的内容（PR 说明和测试也用它）。"""
    script = str(Path(__file__).resolve().parent / "session_card.py").replace("\\", "/")
    return {event: {"matcher": "", "hooks": [{"type": "command", "command": sys.executable.replace("\\", "/"),
                                              "args": [script, sub], "timeout": 15}]} for event, sub in HOOKS}


def cmd_install_hook(a) -> dict:
    settings = Path.home() / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    hooks = data.setdefault("hooks", {})
    removed = 0
    for event, entry in hook_entries().items():
        entries = hooks.setdefault(event, [])
        kept = [e for e in entries if not any("session_card.py" in " ".join(h.get("args") or []) + h.get("command", "")
                                              for h in e.get("hooks") or [])]
        removed += len(entries) - len(kept)
        if not a.remove:
            kept.append(entry)
        hooks[event] = kept
    script = hook_entries()["SessionEnd"]["hooks"][0]["args"][0]
    if settings.exists():
        backup = settings.with_name(f"settings.json.bak-second-brain-{now_bj().strftime('%Y%m%d%H%M%S')}")
        backup.write_text(settings.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = settings.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, settings)
    return {"status": "ok", "settings": str(settings), "removed_old": removed, "installed": not a.remove,
            "commands": [f"{sys.executable} {script} {sub}" for _, sub in HOOKS]}


# ---------------- prepare ----------------

def _kb(cfg) -> sqlite3.Connection | None:
    p = path_of(cfg, "feishu_kb_home") / "kb.sqlite"
    if not p.exists():
        return None
    c = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def _feishu_status(cfg) -> dict:
    home = path_of(cfg, "feishu_kb_home")
    st = {}
    try:
        st = json.loads((home / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"available": False, "reason": f"读不到 {home / 'state.json'}"}
    out = {"available": True, "sources": {}}
    for k, v in st.items():
        if isinstance(v, dict):
            out["sources"][k] = {"last_ok": v.get("last_ok"), "fail_count": v.get("fail_count", 0),
                                 "last_error": (v.get("last_error") or "")[:200], "unavailable": v.get("unavailable")}
    return out


def _feishu_section(cfg, date: str, pmap: dict) -> tuple[list[str], dict]:
    kb = _kb(cfg)
    if kb is None:
        return ["（飞书湖不可用）"], {"available": False}
    lo, hi = day_bounds(date)
    nxt = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=2)).strftime("%Y-%m-%d 00:00")
    out, counts = [], {}
    try:
        modes = {r["chat_id"]: r["mode"] for r in kb.execute("SELECT chat_id, mode FROM chats")}
        rows = kb.execute("SELECT id, container, container_name, author, ts, body FROM items WHERE source='im' AND ts>=? AND ts<? "
                          "ORDER BY container, ts", (lo, hi)).fetchall()
        chats: dict[str, list] = {}
        for r in rows:
            chats.setdefault(r["container"], []).append(r)
        counts["im"] = len(rows)

        def rank(cid):
            return (0 if project_for_chat(cid, pmap) else 1, 2 if modes.get(cid) == "p2p" else 1, -len(chats[cid]))
        out.append(f"### 消息（{len(rows)} 条，{len(chats)} 个会话）\n")
        budget = 140000
        for cid in sorted(chats, key=rank):
            msgs = chats[cid]
            proj = project_for_chat(cid, pmap)
            head = f"#### {msgs[0]['container_name'] or cid}（{modes.get(cid) or 'group'}，{len(msgs)} 条{'，项目 ' + proj if proj else ''}）"
            block = [head]
            for m in msgs[-80:]:
                body = re.sub(r"\s+", " ", m["body"] or "").strip()
                block.append(f"- {m['ts'][11:]} {m['author'] or '?'}：{clip(body, 300)}  [{m['id']}]")
            if len(msgs) > 80:
                block.insert(1, f"（只列最后 80 条，前面 {len(msgs) - 80} 条用 kb.py search --chat 查）")
            text = "\n".join(block) + "\n"
            if budget - len(text) < 0:
                out.append(f"- {msgs[0]['container_name']}：{len(msgs)} 条（篇幅所限未展开，用 kb.py 查）")
                continue
            budget -= len(text)
            out.append(text)
        docs = kb.execute("SELECT container, MAX(title) title, MAX(kind) kind, MAX(author) author, MAX(origin_updated) upd, MAX(url) url "
                          "FROM items WHERE source='docs' AND origin_updated>=? AND origin_updated<? GROUP BY container "
                          "ORDER BY upd DESC LIMIT 60", (lo, hi)).fetchall()
        counts["docs"] = len(docs)
        out.append(f"### 当天更新的云文档（{len(docs)} 份）\n")
        out += [f"- {d['upd'][11:]} {d['title']}（{d['kind']}，{d['author'] or '?'}）[doc:{d['container']}] {d['url']}" for d in docs] or ["- 无"]
        mins = kb.execute("SELECT container, MAX(title) title, MAX(url) url, MIN(ts) ts FROM items WHERE source='minutes' AND ts>=? AND ts<? "
                          "GROUP BY container", (lo, hi)).fetchall()
        counts["minutes"] = len(mins)
        out.append(f"\n### 妙记（{len(mins)} 场）\n")
        for m in mins:
            first = kb.execute("SELECT body FROM items WHERE source='minutes' AND container=? ORDER BY id LIMIT 1", (m["container"],)).fetchone()
            summary = clip(re.sub(r"\s+", " ", first["body"] if first else ""), 800)
            out.append(f"- {m['ts']} {m['title']} [minutes:{m['container']}] {m['url']}\n  {summary}")
        if not mins:
            out.append("- 无")
        cal = kb.execute("SELECT id, title, ts, body FROM items WHERE source='calendar' AND ts>=? AND ts<? ORDER BY ts", (lo, nxt)).fetchall()
        counts["calendar"] = len(cal)
        out.append("\n### 日程（当天和次日）\n")
        out += [f"- {c['ts']} {c['title']} [{c['id']}]" for c in cal] or ["- 无"]
        other = kb.execute("SELECT id, source, title, ts, author FROM items WHERE source IN ('tasks','approvals','mail') AND "
                           "((ts>=? AND ts<?) OR (updated_at>=? AND updated_at<? AND origin_updated>=?)) ORDER BY ts LIMIT 60",
                           (lo, hi, lo, hi, lo)).fetchall()
        counts["tasks_approvals_mail"] = len(other)
        out.append("\n### 任务、审批、邮件\n")
        out += [f"- [{o['source']}] {o['ts']} {o['title']}（{o['author'] or ''}）[{o['id']}]" for o in other] or ["- 无"]
    finally:
        kb.close()
    return out, counts


def _sessions_section(cfg, date: str) -> tuple[list[str], list[str]]:
    home = path_of(cfg, "lake_home")
    if not (home / "lake.sqlite").exists():
        return ["（Claude 会话湖不可用）"], []
    conn = lake_db(home, readonly=True)
    lo, hi = day_bounds(date)
    out, ids = [], []
    seen: set = set()   # fork 出来的会话会带着父会话的前几轮，同样的轮次只列一次
    try:
        for s in S.sessions_on(conn, date):
            if s["trigger"] in ("automation",):
                continue
            ids.append(s["session_id"])
            rows = conn.execute("SELECT id, ts, body FROM items WHERE container=? AND origin_updated>=? AND origin_updated<? ORDER BY id",
                                (s["session_id"], lo, hi)).fetchall()
            turns, dup = [], 0
            for t in rows:
                key = (t["ts"], (t["body"] or "")[:300])
                if key in seen:
                    dup += 1
                    continue
                seen.add(key)
                turns.append(t)
            if dup:
                out.append(f"（会话 {s['session_id'][:8]} 有 {dup} 轮和上面的会话相同，是 fork 带过来的，已省略）\n")
            card = Path(s["card_path"]).name if s["card_path"] else "无"
            out.append(f"#### {s['title']}\n- 会话：ev:claude/{s['session_id']}（{s['source']}，{s['trigger']}，项目 {s['project']}）"
                       f"\n- 时间：{s['started']} — {s['ended']}，当天 {len(turns)} 轮；工作目录 {s['cwd']}\n- 会话卡：{card}\n")
            per = 2500 if len(turns) <= 8 else 1200
            for t in turns:
                out.append(f"**{t['id'].split('#')[-1]}** · {t['ts']}\n{clip(t['body'], per)}\n")
    finally:
        conn.close()
    return out, ids


def _lake_meta(cfg) -> dict:
    """会话湖的状态：本机是上次收割时间；云端是 brain-lake 里有多少会话、最近一个会话什么时候结束。"""
    home = path_of(cfg, "lake_home")
    if not (home / "lake.sqlite").exists():
        return {}
    c = lake_db(home, readonly=True)
    try:
        if L.ACTIVE:
            n, last = c.execute("SELECT COUNT(*), MAX(ended) FROM sessions").fetchone()
            return {"source": "brain-lake claude/sessions", "sessions": n, "last_session_ended": last}
        return {"last_harvest": meta_get(c, "last_harvest"), "last_import": meta_get(c, "last_import")}
    finally:
        c.close()


def prepare(cfg: dict, date: str) -> dict:
    repo = brain_repo(cfg)
    run = RUNS / date
    run.mkdir(parents=True, exist_ok=True)
    pmap = load_project_map(repo)
    cards = sorted(p for p in (repo / "inbox").rglob("*.md") if p.name.lower() != "readme.md")
    lake_cards = L.committed_cards(L.ACTIVE) if L.ACTIVE else {}
    lake_meta = _lake_meta(cfg)
    feishu_st = _feishu_status(cfg)
    sess_lines, sess_ids = _sessions_section(cfg, date)
    fei_lines, fei_counts = _feishu_section(cfg, date, pmap)
    where = "本次云端运行的临时目录" if L.ACTIVE else "本机"
    lines = [f"# 编译输入 · {date}", "",
             f"生成：{fmt(now_bj())}（北京时间）。这份文件只在{where}；里面的原文只供你理解，不能抄进仓库。", "",
             "## 1. 来源状态", ""]
    if L.ACTIVE:
        al = aliases_file(repo)
        lines.append(f"- brain-lake：{L.ACTIVE.as_posix()}（客户代号对照：{al.as_posix() if al else '缺 config/aliases.yml，真名检查没有生效'}）")
    lines += [f"- 飞书湖：{json.dumps(feishu_st, ensure_ascii=False)}",
              f"- Claude 会话湖：{json.dumps(lake_meta, ensure_ascii=False)}",
              "- Granola：这里不预取。你有 Granola 工具（名字里带 search_meetings / get_meetings）就自己查当天的会；没有就记进「缺源」。", "",
              "## 2. 待并入的投递（inbox 和 brain-lake 里的会话卡）", ""]
    lines += [f"- {p.relative_to(repo).as_posix()}" for p in cards]
    lines += [f"- {(L.ACTIVE / rel).as_posix()}" for rel in sorted(lake_cards)]
    if not cards and not lake_cards:
        lines.append("- 无")
    lines += ["", "## 3. Claude 会话（当天有动静的）", ""] + (sess_lines or ["- 无"])
    lines += ["", "## 4. 飞书（当天增量）", ""] + fei_lines
    lines += ["", "## 5. 仓库现状", ""]
    for p in sorted((repo / "projects").glob("*/card.md")):
        fm = read_frontmatter(p) or {}
        lines.append(f"- projects/{p.parent.name}/card.md · as_of {fm.get('as_of', '?')}")
    nfm = read_frontmatter(repo / "now.md") or {}
    lines.append(f"- now.md · as_of {nfm.get('as_of', '?')}")
    jp = repo / "journal" / date[:4] / date[5:7] / f"{date}.md"
    lines.append(f"- 当天日回顾：{'已存在（在原文件上合并，不要删人写的内容）' if jp.exists() else '还没有'} {jp.relative_to(repo).as_posix()}")
    digest = run / "digest.md"
    digest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = {"date": date, "generated_at": fmt(now_bj()), "digest": str(digest),
                "cards": [p.relative_to(repo).as_posix() for p in cards], "lake_cards": lake_cards,
                "brain_lake": str(L.ACTIVE) if L.ACTIVE else None, "sessions": sess_ids,
                "feishu": fei_counts, "feishu_status": feishu_st, "lake": lake_meta,
                "lake_head": _git_head(L.ACTIVE) if L.ACTIVE else None}
    (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"status": "ok", "digest": str(digest), "bytes": digest.stat().st_size, "cards": len(cards) + len(lake_cards),
            "sessions": len(sess_ids), "feishu": fei_counts}


# ---------------- compile ----------------

def _manifest(date: str) -> dict:
    p = RUNS / date / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


MODE_BLOCK = re.compile(r"<!-- if:(local|cloud) -->\n?([\s\S]*?)<!-- /if -->\n?")


def _q(p) -> str:
    """命令行里的路径：有空格就加引号。"""
    s = str(p).replace("\\", "/")
    return f'"{s}"' if " " in s else s


def cloud_args(cfg: dict) -> str:
    return f"--lake {_q(L.ACTIVE)} --brain {_q(brain_repo(cfg))}"


def compile_prompt(cfg: dict, date: str, auto: bool = False) -> str:
    """填好变量的编译提示词。brain-lake 模式（云端）和本机模式各取 compile-prompt.md 里对应的段落。"""
    tpl = (SKILL_DIR / "references" / "compile-prompt.md").read_text(encoding="utf-8")
    tpl = tpl.split("<!-- prompt -->", 1)[-1]
    mode = "cloud" if L.ACTIVE else "local"
    tpl = MODE_BLOCK.sub(lambda m: m.group(2) if m.group(1) == mode else "", tpl)
    repo = brain_repo(cfg)
    scripts = Path(__file__).resolve().parent
    py = _q(sys.executable)
    brain_cmd = f"{py} {_q(scripts / 'brain.py')}"
    # 截至时点写编译输入的实际截止：当天就是现在，补编往日就是那天结束
    as_of = iso_min(now_bj()) if date == today() else f"{date}T23:59+08:00"
    al = aliases_file(repo)
    vals = {"MARK": COMPILE_MARK, "OWNER": cfg.get("owner") or "仓库主人", "DATE": date, "AS_OF": as_of, "REPO": str(repo).replace("\\", "/"),
            "DIGEST": str(RUNS / date / "digest.md").replace("\\", "/"),
            "KB": f"{py} {_q(path_of(cfg, 'kb_script'))}",
            "SESSIONS": f"{py} {_q(scripts / 'sessions.py')}",
            "BRAIN": brain_cmd, "VALIDATE": f"{brain_cmd} validate",
            "ALIASES": al.as_posix() if al else ".brain/local/aliases.yml",
            "JOURNAL": f"journal/{date[:4]}/{date[5:7]}/{date}.md"}
    if L.ACTIVE:
        args = cloud_args(cfg)
        vals.update(KB=f"{brain_cmd} kb --lake {_q(L.ACTIVE)}", SESSIONS=f"{py} {_q(scripts / 'sessions.py')} --lake {_q(L.ACTIVE)}",
                    VALIDATE=f"{brain_cmd} validate {args}",
                    FINISH=f"{brain_cmd} cloud-finish {args} --date {date}" + (" --auto" if auto else ""),
                    LAKE=L.ACTIVE.as_posix())
    for k, v in vals.items():
        tpl = tpl.replace("{{" + k + "}}", v)
    return tpl.strip() + "\n"


def claude_ready(cfg) -> tuple[str | None, str]:
    b = find_claude_bin(cfg)
    if not b:
        return None, "找不到 claude CLI"
    if not C.claude_logged_in(b):
        return None, "claude CLI 没有登录（桌面版会话的登录不共享给命令行）"
    return b, ""


def compile_run(cfg: dict, date: str, runner: str = "auto") -> dict:
    if not _manifest(date):
        prepare(cfg, date)
    run = RUNS / date
    runner = runner or cfg.get("compile_runner") or "auto"
    reason = ""
    bin_path = None
    if runner in ("auto", "claude"):
        bin_path, reason = claude_ready(cfg)
        if not bin_path and runner == "claude":
            return {"status": "error", "runner": "claude", "error": reason}
    if not bin_path:
        res = mechanical_journal(cfg, date, reason or "配置为只做机械汇总")
        return {"status": "ok", "runner": "none", "reason": reason, **res}
    prompt = compile_prompt(cfg, date)
    (run / "compile-prompt.md").write_text(prompt, encoding="utf-8")
    repo = brain_repo(cfg)
    py = sys.executable.replace("\\", "/")
    tools = ["Read", "Write", "Edit", "Glob", "Grep", f"Bash({py}:*)", "Bash(python:*)", "Bash(py:*)"]
    tools += list(cfg.get("compile_extra_tools") or [])
    cmd = [bin_path, "-p", "--output-format", "json", "--permission-mode", "acceptEdits",
           "--allowedTools", *tools, "--add-dir", str(run), str(path_of(cfg, "feishu_kb_home")), str(path_of(cfg, "lake_home"))]
    if cfg.get("compile_model"):
        cmd += ["--model", cfg["compile_model"]]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=repo, env=clean_child_env(), timeout=int(cfg.get("compile_timeout_min") or 40) * 60)
    except subprocess.TimeoutExpired:
        return {"status": "error", "runner": "claude", "error": "claude -p 超时"}
    (run / "compile-output.json").write_text(r.stdout or "", encoding="utf-8")
    if r.stderr:
        (run / "compile-stderr.txt").write_text(r.stderr, encoding="utf-8")
    try:
        out = json.loads(r.stdout or "{}")
    except ValueError:
        out = {}
    result = out.get("result") or ""
    (run / "compile-result.md").write_text(result, encoding="utf-8")
    ok = r.returncode == 0 and not out.get("is_error")
    return {"status": "ok" if ok else "error", "runner": "claude", "took_s": round(time.time() - t0),
            "cost_usd": out.get("total_cost_usd"), "summary": clip(result, 600),
            **({} if ok else {"error": clip((r.stderr or result or "无输出").strip(), 600)})}


def _append_refs(repo: Path, refs: list[dict]) -> int:
    f = repo / "evidence" / "refs.jsonl"
    have = set()
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                have.add(json.loads(line).get("ev"))
            except ValueError:
                pass
    new = [r for r in refs if r["ev"] not in have]
    if new:
        text = f.read_text(encoding="utf-8") if f.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        text += "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new)
        f.write_text(text, encoding="utf-8", newline="\n")
    return len(new)


def mechanical_journal(cfg: dict, date: str, reason: str) -> dict:
    """LLM 编译跑不了时的兜底：只汇总事实，不下结论、不改 now.md 和项目卡。"""
    repo = brain_repo(cfg)
    aliases = load_aliases(repo)
    man = _manifest(date)
    home = path_of(cfg, "lake_home")
    lo, hi = day_bounds(date)
    lines, refs = [], []
    if (home / "lake.sqlite").exists():
        conn = lake_db(home, readonly=True)
        for sid in man.get("sessions", []):
            s = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if not s or s["trigger"] in ("automation",):
                continue
            n = conn.execute("SELECT COUNT(*) FROM items WHERE container=? AND origin_updated>=? AND origin_updated<?", (sid, lo, hi)).fetchone()[0]
            title = sanitize_for_brain(s["title"] or "（无标题）", aliases).replace("\n", " ")
            kind = {"scheduled": "定时任务", "child": "子会话", "human": "会话"}.get(s["trigger"], "会话")
            lines.append(f"- 【事实】{s['source']} {kind}「{clip(title, 60)}」当天 {n} 轮 ← ev:claude/{sid}")
            refs.append({"ev": f"ev:claude/{sid}", "source": "claude", "kind": "session", "container": s["source"],
                         "ts": s["started"], "author": cfg["owner"], "url": s["url"] or "",
                         "note": clip(f"Claude 会话：{title}", 80), "visibility": "private"})
        conn.close()
    fei = []
    kb = _kb(cfg)
    if kb is not None:
        rows = kb.execute("SELECT container, MAX(container_name) name, COUNT(*) n, MAX(id) last_id, MAX(ts) last_ts, MAX(url) url "
                          "FROM items WHERE source='im' AND ts>=? AND ts<? GROUP BY container ORDER BY n DESC LIMIT 15", (lo, hi)).fetchall()
        for r in rows:
            name = sanitize_for_brain(r["name"] or r["container"], aliases)
            last = kb.execute("SELECT id FROM items WHERE source='im' AND container=? AND ts>=? AND ts<? ORDER BY ts DESC, id DESC LIMIT 1",
                              (r["container"], lo, hi)).fetchone()
            mid = (last["id"] if last else r["last_id"]).split(":", 1)[-1]
            fei.append(f"- 【事实】「{name}」{r['n']} 条消息 ← ev:feishu/im/{mid}")
            refs.append({"ev": f"ev:feishu/im/{mid}", "source": "feishu", "kind": "im", "container": name, "ts": r["last_ts"],
                         "author": "", "url": r["url"] or "", "note": f"{date} 该会话当天最后一条消息（机械汇总）", "visibility": "private"})
        kb.close()
    stamp = fmt(now_bj())
    section = [f"## 自动汇总（{stamp}，未经 LLM 编译）", "",
               f"> LLM 编译没有运行：{reason}。下面只是机械汇总，没有结论，now.md 和项目卡没有更新。"
               f"补跑：`brain.py compile --date {date} --runner claude`，或在桌面端会话里按 references/compile-prompt.md 编译。", "",
               "### Claude 会话", ""] + (lines or ["- 无"]) + ["", "### 飞书消息（按会话）", ""] + (fei or ["- 无"])
    section += ["", "### 待并入的会话卡", ""] + ([f"- {c}" for c in man.get("cards", [])] or ["- 无"])
    section += ["", "### 缺源", "", f"- LLM 编译：{reason}", "- Granola：无人值守运行时读不到 Granola（只在桌面端会话里有连接器）"]
    jp = repo / "journal" / date[:4] / date[5:7] / f"{date}.md"
    jp.parent.mkdir(parents=True, exist_ok=True)
    if jp.exists():
        text = jp.read_text(encoding="utf-8")
        text = re.sub(r"\n## 自动汇总（[^\n]*未经 LLM 编译）[\s\S]*?(?=\n## (?!#)|\Z)", "\n", text).rstrip() + "\n\n"
        jp.write_text(text + "\n".join(section) + "\n", encoding="utf-8", newline="\n")
    else:
        fm = ["---", f"id: journal-{date}", "type: journal", "visibility: private", f"as_of: {iso_min(now_bj())}", "---", "",
              f"# {date} 日回顾", ""]
        jp.write_text("\n".join(fm + section) + "\n", encoding="utf-8", newline="\n")
    added = _append_refs(repo, refs)
    return {"journal": jp.relative_to(repo).as_posix(), "refs_added": added, "sessions": len(lines), "chats": len(fei)}


# ---------------- validate ----------------

def read_frontmatter(p: Path) -> dict | None:
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.match(r"^---\s*\n([\s\S]*?)\n---\s*(\n|$)", text)
    if not m:
        return None
    try:
        v = yaml_load(m.group(1))
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def _deny_patterns(repo: Path) -> list[tuple[str, re.Pattern]]:
    pats = [(f"内置规则 {i + 1}", p) for i, p in enumerate(SECRET_PATTERNS)]
    pats += [("键值形式的密钥", SECRET_KV), ("中文密码", SECRET_ZH), ("手机号", PHONE), ("证件号", IDCARD)]
    for i, raw in enumerate((yaml_file(repo / ".brain" / "redact.yml") or {}).get("deny_patterns") or []):
        try:
            pats.append((f"redact.yml 第 {i + 1} 条", re.compile(str(raw))))
        except re.error:
            pass
    return pats


def changed_files(repo: Path) -> list[Path]:
    r = git(repo, "status", "--porcelain", "-uall", "-z")
    out = []
    parts = r.stdout.split("\0")
    i = 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        code, path = e[:2], e[3:]
        if code[0] in "RC":
            i += 1  # 重命名的旧路径
        if "D" in code:
            continue
        out.append(repo / path)
    return out


def _resolve_ev(cfg: dict, ev: str, kb, lake) -> str | None:
    """新登记的引用能不能在本机湖里找到；找不到返回原因。"""
    m = re.match(r"ev:([^/]+)/(.+)$", ev)
    src, rest = m.group(1), m.group(2)
    if src == "feishu" and kb is not None:
        kind, ident = rest.split("/", 1)
        ident = ident.split("@")[0].split("#")[0]
        if kind == "im":
            ok = kb.execute("SELECT 1 FROM items WHERE id=?", (f"im:{ident}",)).fetchone()
        elif kind == "doc":
            ok = kb.execute("SELECT 1 FROM docs WHERE token=?", (ident,)).fetchone() or \
                kb.execute("SELECT 1 FROM items WHERE source='docs' AND container=? LIMIT 1", (ident,)).fetchone()
        elif kind == "minutes":
            ok = kb.execute("SELECT 1 FROM items WHERE source='minutes' AND container=? LIMIT 1", (ident,)).fetchone()
        elif kind == "calendar":
            ok = kb.execute("SELECT 1 FROM items WHERE id=? OR id=?", (ident, f"cal:{ident}")).fetchone()
        else:
            ok = True
        return None if ok else f"飞书湖里找不到 {ev}"
    if src == "claude" and lake is not None:
        sid = rest.split("/")[0]
        ok = lake.execute("SELECT 1 FROM sessions WHERE session_id=?", (sid,)).fetchone()
        return None if ok else f"Claude 会话湖里找不到 {ev}"
    if src == "local":
        p = Path(os.path.expanduser(rest.split("@")[0]))
        if not p.is_absolute():
            p = Path.home() / p
        return None if p.exists() else f"本机找不到文件 {rest}"
    return None


def _exempt(rel: str) -> bool:
    """不要求 frontmatter、不查引用的文件：入口契约、README、模板、规则目录。"""
    name = rel.rsplit("/", 1)[-1].lower()
    return name in ("readme.md", "agents.md", "claude.md") or rel.startswith(".brain/") or rel.startswith("projects/_template/")


def validate(cfg: dict, all_files: bool = False, paths: list[str] | None = None) -> dict:
    repo = brain_repo(cfg)
    aliases = load_aliases(repo)
    deny = _deny_patterns(repo)
    errors, warnings = [], []
    all_md = [p for p in repo.rglob("*.md") if ".git" not in p.parts and ".brain" not in p.parts]
    if paths:
        targets = [repo / p for p in paths]
    elif all_files:
        targets = all_md + [repo / "evidence" / "refs.jsonl"]
    else:
        targets = changed_files(repo)
    targets = [p for p in targets if p.exists() and ".git" not in p.parts and not (".brain" in p.parts and "local" in p.parts)]
    refs_file = repo / "evidence" / "refs.jsonl"
    registered = {}
    if refs_file.exists():
        for n, line in enumerate(refs_file.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                errors.append(f"evidence/refs.jsonl:{n} 不是合法 JSON")
                continue
            if not r.get("ev") or not EV_FORMAT.match(r["ev"]):
                errors.append(f"evidence/refs.jsonl:{n} ev 字段格式不对：{r.get('ev')}")
                continue
            missing = [k for k in ("source", "kind", "note", "visibility") if k not in r]
            if missing:
                errors.append(f"evidence/refs.jsonl:{n} 缺字段 {missing}")
            registered.setdefault(r["ev"], n)
    # id 全库唯一
    ids: dict[str, str] = {}
    for p in all_md:
        if _exempt(p.relative_to(repo).as_posix()):
            continue
        fm = read_frontmatter(p) or {}
        if fm.get("id"):
            rel = p.relative_to(repo).as_posix()
            if fm["id"] in ids:
                errors.append(f"{rel}：id {fm['id']} 和 {ids[fm['id']]} 重复")
            ids[fm["id"]] = rel
    for p in targets:
        rel = p.relative_to(repo).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        is_inbox = rel.startswith("inbox/")
        if p.suffix == ".md" and not _exempt(rel):
            fm = read_frontmatter(p)
            if fm is None:
                errors.append(f"{rel}：缺 frontmatter")
            else:
                need = ["id", "type", "visibility", "as_of"]
                if fm.get("type") == "session-card":
                    need += ["agent", "session", "time", "project"]
                for k in need:
                    if not fm.get(k):
                        errors.append(f"{rel}：frontmatter 缺 {k}")
                if fm.get("type") and fm["type"] not in TYPES:
                    errors.append(f"{rel}：type {fm['type']} 不在 schema 里")
                vis = str(fm.get("visibility") or "")
                if vis and not re.fullmatch(r"private|team|project:[a-z0-9\-]+", vis):
                    errors.append(f"{rel}：visibility {vis} 不合法")
                if fm.get("as_of") and not parse_ts(str(fm["as_of"]).replace("T", " ")[:16]) and not parse_ts(str(fm["as_of"])):
                    errors.append(f"{rel}：as_of {fm['as_of']} 解析不了")
                if vis != "private" and (rel == "now.md" or rel.startswith("journal/") or rel == "me/people.md"):
                    errors.append(f"{rel}：这个文件只能是 private")
            if text.count("<!-- private -->") != text.count("<!-- /private -->"):
                errors.append(f"{rel}：<!-- private --> 和 <!-- /private --> 不成对")
            for ev in sorted(set(x.rstrip(".,") for x in EV_RE.findall(text))):
                if not EV_FORMAT.match(ev):
                    errors.append(f"{rel}：引用格式不对 {ev}")
                elif not is_inbox and ev not in registered:
                    errors.append(f"{rel}：引用 {ev} 没有登记到 evidence/refs.jsonl")
        for n, line in enumerate(text.splitlines(), 1):
            for name, pat in deny:
                if pat.search(line) and MASK not in line:
                    errors.append(f"{rel}:{n} 命中密钥/敏感规则（{name}），内容不在报告里重复")
                    break
        for real in find_real_names(text, aliases):
            line_no = next((i for i, l in enumerate(text.splitlines(), 1) if real in l), 0)
            errors.append(f"{rel}:{line_no} 出现客户或人员真名（对照 .brain/local/aliases.yml 换成代号）")
    # 新登记的引用要能在本机湖里解析
    new_refs = []
    if refs_file.exists():
        head = git(repo, "show", "HEAD:evidence/refs.jsonl", check=False).stdout
        old = {json.loads(l).get("ev") for l in head.splitlines() if l.strip().startswith("{")}
        new_refs = [ev for ev in registered if ev not in old]
    kb = _kb(cfg)
    lake = lake_db(path_of(cfg, "lake_home"), readonly=True) if (path_of(cfg, "lake_home") / "lake.sqlite").exists() else None
    if L.ACTIVE and not aliases_file(repo):
        warnings.append("brain-lake 里没有 config/aliases.yml：客户真名检查没有生效")
    try:
        for ev in new_refs:
            if L.ACTIVE and ev.startswith("ev:local/"):
                warnings.append(f"{ev}：本机文件引用在云端核验不了，只查了格式")
                continue
            why = _resolve_ev(cfg, ev, kb, lake)
            if why:
                errors.append(f"evidence/refs.jsonl:{registered[ev]} {why}")
            elif ev.startswith("ev:granola/"):
                warnings.append(f"{ev}：Granola 引用离线核验不了，只查了格式")
    finally:
        if kb is not None:
            kb.close()
        if lake is not None:
            lake.close()
    return {"ok": not errors, "checked": len(targets), "new_refs": len(new_refs), "errors": errors, "warnings": warnings}


# ---------------- commit ----------------

def commit(cfg: dict, date: str, push: bool = True, runner: str = "") -> dict:
    repo = brain_repo(cfg)
    man = _manifest(date)
    removed = []
    # 机械汇总没有真正并入会话卡：卡留在 inbox（随这次提交进 git），等下一次 LLM 编译
    for rel in man.get("cards", []) if runner != "none" else []:
        p = repo / rel
        if p.exists():
            p.unlink()
            removed.append(p)
    if not L.ACTIVE:   # 云端的会话湖是临时重建的，卡的去留由 brain-lake 里的文件决定
        C.mark_compiled(cfg, removed)
    git(repo, "add", "-A")
    staged = git(repo, "-c", "core.quotePath=false", "diff", "--cached", "--name-only").stdout.splitlines()
    n_lake = len(man.get("lake_cards") or {}) if runner != "none" else 0
    if not staged:
        mark_compiled_date(date, {"commit": None, "runner": runner, "note": "没有改动"})
        return {"status": "ok", "committed": False, "reason": "没有改动", "cards_merged": len(removed) + n_lake}
    msg = f"compile: {date} 日回顾\n\n" + f"改动 {len(staged)} 个文件：" + "、".join(staged[:12]) + \
          ("…" if len(staged) > 12 else "") + f"\n并入会话卡 {len(removed) + n_lake} 张。runner={runner or '?'}\n\nCompiled-By: second-brain\n"
    ident = [] if git(repo, "config", "user.email", check=False).stdout.strip() else \
        ["-c", f"user.name={L.IDENTITY[0]}", "-c", f"user.email={L.IDENTITY[1]}"]
    git(repo, *ident, "commit", "-q", "-F", "-", input_text=msg)
    sha = git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    out = {"status": "ok", "committed": True, "commit": sha, "files": len(staged), "cards_merged": len(removed) + n_lake}
    if push and cfg.get("push", True):
        # 云端（brain-lake 模式）固定推 main，不管检出的是哪个分支；本机推当前分支。配置 brain_branch 可改
        branch = cfg.get("brain_branch") or ("main" if L.ACTIVE else git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip())
        git(repo, "fetch", "-q", "origin", check=False)
        behind = git(repo, "rev-list", "--count", f"HEAD..origin/{branch}", check=False).stdout.strip()
        if behind and behind != "0":
            r = git(repo, *ident, "rebase", f"origin/{branch}", check=False)
            if r.returncode != 0:
                git(repo, "rebase", "--abort", check=False)
                out.update(status="error", pushed=False, error="远端有新提交且自动 rebase 冲突，提交留在本地")
                return out
        git(repo, "push", "-q", "origin", f"HEAD:{branch}")
        out.update(pushed=True, branch=branch)
    mark_compiled_date(date, {"commit": sha, "runner": runner, "pushed": out.get("pushed", False)})
    return out


# ---------------- daily ----------------

def notify(title: str, msg: str) -> None:
    if os.name != "nt":
        return
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
          "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "$x=$t.GetElementsByTagName('text');$x.Item(0).AppendChild($t.CreateTextNode($env:SB_T))|Out-Null;"
          "$x.Item(1).AppendChild($t.CreateTextNode($env:SB_M))|Out-Null;"
          "$a='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($a).Show([Windows.UI.Notifications.ToastNotification]::new($t))")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=20, capture_output=True,
                       env={**os.environ, "SB_T": title, "SB_M": msg[:200]})
    except Exception:
        pass


def load_status() -> dict:
    """运行状态：brain-lake 模式读 state/second-brain.json，本机模式读 ~/.second-brain/status.json。"""
    if L.ACTIVE:
        return L.load_state()
    try:
        return json.loads(LOCAL_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_status(**kw) -> None:
    st = load_status()
    st.update(kw)
    if L.ACTIVE:
        L.save_state(st)
        return
    LOCAL_STATUS.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_STATUS.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def mark_compiled_date(date: str, info: dict) -> None:
    st = load_status()
    done = st.get("compiled") or {}
    done[date] = {"at": fmt(now_bj()), **info}
    save_status(compiled=dict(sorted(done.items())[-60:]))


INTRADAY_INPUTS = ("feishu/items", "claude", "exports", "config")   # brain-lake 里算"新原料"的路径
FINAL_AT = (21, 45)   # 北京时间这之后的那次编译算当天定稿


def _git_head(repo) -> str | None:
    if not repo or not (Path(repo) / ".git").exists():
        return None
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() or None if r.returncode == 0 else None


def _changed_since(repo, sha: str | None, paths) -> bool:
    """repo 里从 sha 到 HEAD 有没有动过 paths。判断不了（没有 sha、浅克隆缺这个提交）一律当作有变化。"""
    if not repo or not sha or not (Path(repo) / ".git").exists():
        return True
    def has(s):
        return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{s}^{{commit}}"], capture_output=True).returncode == 0
    if not has(sha):   # 云端克隆可能是浅的，先往深拉一点
        subprocess.run(["git", "-C", str(repo), "fetch", "-q", "--deepen=500"], capture_output=True)
        if not has(sha):
            return True
    r = subprocess.run(["git", "-C", str(repo), "log", "--format=%H", f"{sha}..HEAD", "--", *paths],
                       capture_output=True, text=True)
    return r.returncode != 0 or bool(r.stdout.strip())


def _has_new_inputs(ref: dict, cfg: dict | None = None) -> bool:
    """上次编译（ref 记着当时 brain-lake 和知识仓库的 HEAD）之后有没有新原料：
    brain-lake 的飞书条目、Claude 会话、导出包、对照表，或知识仓库 inbox/ 的投递。"""
    if not ref or not L.ACTIVE:
        return True
    if _changed_since(L.ACTIVE, ref.get("lake_head"), INTRADAY_INPUTS):
        return True
    return _changed_since(brain_repo(cfg or load_config()), ref.get("brain_head"), ("inbox",))


def pick_dates(explicit: str | None, intraday: bool = False, cfg: dict | None = None) -> list[str]:
    """没指定日期时：21:45（北京时间）以后编今天，之前编昨天；再补上最近 3 天里漏掉的（电脑关机、睡眠错过 22:00）。
    intraday=True（云端白天每小时跑）：先补前两天漏编的；当天在 21:45 以后必编（定稿），之前只在有新原料时编。"""
    if explicit:
        return [explicit]
    now = now_bj()
    final = (now.hour, now.minute) >= FINAL_AT
    target = now.date() if (final or intraday) else (now - timedelta(days=1)).date()
    # 只有在当天 21:45 以后编过才算编完；白天编的那几次，晚上还会再编一遍把后半天并进去
    st = load_status()
    compiled = st.get("compiled") or {}
    done = {d for d, info in compiled.items() if (info.get("at") or "") >= f"{d} {FINAL_AT[0]}:{FINAL_AT[1]:02d}"}
    since = st.get("since") or load_config().get("cards_since")
    if not intraday:
        cands = [(target - timedelta(days=k)).isoformat() for k in (2, 1, 0)]
        return [d for d in cands if d not in done and d >= (since or d)]
    out = [d for d in ((target - timedelta(days=k)).isoformat() for k in (2, 1)) if d not in done and d >= (since or d)]
    t = target.isoformat()
    if t not in done and t >= (since or t):
        ref = compiled.get(t) or max(compiled.values(), key=lambda i: i.get("at") or "", default={})
        if final or _has_new_inputs(ref, cfg):
            out.append(t)
    return out


def daily(cfg: dict, date: str | None, runner: str = "", push: bool = True) -> dict:
    dates = pick_dates(date)
    if not dates:
        log_line(LOGF, "SKIP 最近几天都已编译过（或早于 cards_since），没有要做的")
        save_status(last_check=fmt(now_bj()))
        return {"ok": True, "dates": [], "note": "最近几天都已编译过，没有要做的"}
    out = {"ok": True, "dates": dates, "runs": []}
    for i, d in enumerate(dates):
        rep = daily_one(cfg, d, runner, push, harvest=(i == 0))
        out["runs"].append(rep)
        if not rep.get("ok"):
            out["ok"] = False
            break
    return out


def daily_one(cfg: dict, date: str, runner: str = "", push: bool = True, harvest: bool = True) -> dict:
    report = {"date": date, "started": fmt(now_bj()), "steps": {}}
    step = "lock"
    try:
        with FileLock(SB_HOME / "daily.lock", stale=3 * 3600):
            if harvest:
                step = "harvest"
                report["steps"]["harvest"] = {k: v for k, v in S.harvest(cfg).items() if k != "errors"}
                step = "import-export"
                report["steps"]["import_export"] = S.import_dropped_exports(cfg)
                step = "cards"
                sw = C.sweep(cfg)
                report["steps"]["cards"] = {"written": len(sw["written"]), "skipped": len(sw["skipped"])}
            step = "prepare"
            report["steps"]["prepare"] = prepare(cfg, date)
            step = "compile"
            comp = compile_run(cfg, date, runner or cfg.get("compile_runner") or "auto")
            report["steps"]["compile"] = comp
            if comp.get("status") != "ok":
                raise RuntimeError(f"编译失败：{comp.get('error')}")
            step = "validate"
            v = validate(cfg)
            report["steps"]["validate"] = {k: v[k] for k in ("ok", "checked", "new_refs")} | {"errors": v["errors"][:30]}
            (RUNS / date / "validate.json").write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
            if not v["ok"]:
                raise RuntimeError(f"校验没过（{len(v['errors'])} 处），没有提交；详情 {RUNS / date / 'validate.json'}")
            step = "commit"
            report["steps"]["commit"] = commit(cfg, date, push=push, runner=comp.get("runner", ""))
            if report["steps"]["commit"].get("status") != "ok":
                raise RuntimeError(report["steps"]["commit"].get("error"))
            report["ok"] = True
    except SystemExit as e:
        report.update(ok=False, failed_step=step, error=str(e))
    except Exception as e:
        report.update(ok=False, failed_step=step, error=f"{type(e).__name__}: {e}")
        log_line(LOGF, "TRACE " + traceback.format_exc().replace("\n", " | ")[-1500:])
    report["finished"] = fmt(now_bj())
    save_status(last_daily=report)
    log_line(LOGF, ("OK " if report.get("ok") else "FAIL ") + json.dumps(
        {k: report.get(k) for k in ("date", "failed_step", "error")} |
        {"runner": report["steps"].get("compile", {}).get("runner"), "commit": report["steps"].get("commit", {}).get("commit")},
        ensure_ascii=False))
    if not report.get("ok"):
        notify("第二大脑每日编译失败", f"{report.get('failed_step')}：{report.get('error')} 让 Claude 看 ~/.second-brain/logs/daily.log")
    elif report["steps"].get("compile", {}).get("runner") == "none":
        notify("第二大脑：只做了机械汇总", "claude CLI 没登录，今天的日回顾没经过 LLM 编译。让 Claude 帮你登录 claude CLI。")
    return report


# ---------------- 云端（brain-lake + Claude 云端定时任务） ----------------

def cloud_prepare(cfg: dict, date: str | None = None, intraday: bool = False) -> dict:
    """选日期（没指定时：21:45 后编今天、之前编昨天，补最近 3 天漏编的；intraday 时白天有新原料也编今天）
    → prepare → 写好编译提示词。一次只编一天。"""
    dates = pick_dates(date, intraday=intraday, cfg=cfg)
    if not dates:
        note = ("当天已在 21:45 以后定稿，或者上次编译之后没有新原料" if intraday
                else "最近几天都已编译过（state/second-brain.json），没有要做的")
        return {"status": "nothing-to-do", "note": note}
    d = dates[0]
    prep = prepare(cfg, d)
    prompt = compile_prompt(cfg, d, auto=date is None)
    pf = RUNS / d / "compile-prompt.md"
    pf.write_text(prompt, encoding="utf-8")
    return {"status": "ok", "date": d, "remaining": dates[1:], "prompt_file": str(pf), **{k: v for k, v in prep.items() if k != "status"}}


def cloud_finish(cfg: dict, date: str, push: bool = True, explicit: bool = True, intraday: bool = False) -> dict:
    """编译会话写完以后：validate → commit 推送知识仓库 → 删掉 brain-lake 里已并入（且之后没被改过）的会话卡，
    把编译状态写进 state/second-brain.json，推回 brain-lake。校验没过不提交、不推，改好再跑一次。"""
    man = _manifest(date)
    if not man:
        return {"status": "error", "error": f"没有 {date} 的编译输入，先运行 cloud-daily / cloud-prepare"}
    report = {"date": date, "started": fmt(now_bj()), "steps": {}}
    v = validate(cfg)
    (RUNS / date / "validate.json").write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
    report["steps"]["validate"] = {k: v[k] for k in ("ok", "checked", "new_refs")}
    if not v["ok"]:
        return {"status": "error", "step": "validate", "error": f"校验没过（{len(v['errors'])} 处），没有提交；改好后再运行 cloud-finish",
                "errors": v["errors"][:30], "warnings": v["warnings"][:10]}
    try:
        c = commit(cfg, date, push=push, runner="cloud")
    except Exception as e:
        c = {"status": "error", "error": f"{type(e).__name__}: {e}"}
    report["steps"]["commit"] = c
    brain_ok = c.get("status") == "ok" and (not push or not c.get("committed") or c.get("pushed"))
    if brain_ok:   # 记下这次编译看到的两个 HEAD，下次白天编译据此判断有没有新原料
        st = load_status()
        comp = st.get("compiled") or {}
        if date in comp:
            comp[date].update(lake_head=man.get("lake_head"), brain_head=_git_head(brain_repo(cfg)))
            save_status(compiled=comp)
    report.update(ok=brain_ok, finished=fmt(now_bj()))
    if not brain_ok:
        report["error"] = c.get("error") or "知识仓库没有推送成功"
    save_status(last_cloud=report)
    out = {"status": "ok" if brain_ok else "error", "date": date, "brain": c}
    if push:
        deletes = (man.get("lake_cards") or {}) if brain_ok else {}   # 知识仓库没推上去就不删卡，下次再并
        msg = (f"compile: {date} 编译状态" + (f"，并入会话卡 {len(deletes)} 张" if deletes else "") +
               ("" if brain_ok else "（失败）") + "\n\nCompiled-By: second-brain\n")
        lp = L.overlay_push(L.ACTIVE, {L.STATE: L.state_path()}, deletes, message=msg, branch=cfg.get("lake_branch") or "main")
        out["lake"] = lp
        if lp.get("status") != "ok":
            out.update(status="error", error=f"知识仓库已推送，但编译状态没推回 brain-lake：{lp.get('error')}"
                       "（会话卡留在 brain-lake，下次编译会再并入一次）")
    if not brain_ok:
        out["error"] = report["error"]
    if out["status"] == "ok" and not explicit:
        rest = [d for d in pick_dates(None, intraday=intraday, cfg=cfg) if d != date]   # 刚编完的这天不再算
        if rest:
            out["remaining"] = rest
            out["next"] = (f"{_q(sys.executable)} {_q(Path(__file__).resolve())} cloud-daily {cloud_args(cfg)}"
                           + (" --intraday" if intraday else ""))
    return out


def cmd_kb(cfg: dict, a) -> dict:
    """查重建出来的飞书湖（只读）。用法与 feishu-kb 的 kb.py search / get 一致的子集。"""
    kb = _kb(cfg)
    if kb is None:
        raise SystemExit(f"飞书湖不可用：{path_of(cfg, 'feishu_kb_home') / 'kb.sqlite'}")
    try:
        if a.kbcmd == "search":
            terms = [t for t in re.split(r"\s+", a.query.strip()) if t]
            where, params = [], []
            for t in terms:
                where.append("(body LIKE ? OR title LIKE ? OR container_name LIKE ?)")
                params += [f"%{t}%"] * 3
            if a.source:
                srcs = a.source.split(",")
                where.append(f"source IN ({','.join('?' * len(srcs))})")
                params += srcs
            if a.since:
                where.append("ts >= ?")
                params.append(a.since)
            if a.until:
                where.append("ts <= ?")
                params.append(a.until + " 23:59")
            if a.chat:
                where.append("(container_name LIKE ? OR container = ?)")
                params += [f"%{a.chat}%", a.chat]
            rows = kb.execute(f"SELECT id, source, container_name, author, ts, url, body FROM items "
                              f"WHERE {' AND '.join(where) or '1=1'} ORDER BY ts DESC LIMIT ?", [*params, a.limit]).fetchall()
            res = []
            for r in rows:
                body = r["body"] or ""
                pos = min([body.find(t) for t in terms if body.find(t) >= 0] or [0])
                res.append({"id": r["id"], "source": r["source"], "ts": r["ts"], "where": r["container_name"], "author": r["author"],
                            "snippet": body[max(0, pos - 60): pos + 160].replace("\n", " "), "url": r["url"]})
            return {"status": "ok", "count": len(res), "results": res}
        r = kb.execute("SELECT * FROM items WHERE id=?", (a.id,)).fetchone()
        if r is None and ":" not in a.id:
            r = kb.execute("SELECT * FROM items WHERE id=?", (f"im:{a.id}",)).fetchone()
        if r is None:
            raise SystemExit(f"飞书湖里没有这一条：{a.id}")
        item = dict(r)
        if a.context and r["source"] == "im":
            sel = "SELECT id, author, ts, body FROM items WHERE container=? AND (ts {0} ? OR (ts = ? AND id {0} ?)) ORDER BY ts {1}, id {1} LIMIT ?"
            before = kb.execute(sel.format("<", "DESC"), (r["container"], r["ts"], r["ts"], r["id"], a.context)).fetchall()
            after = kb.execute(sel.format(">", "ASC"), (r["container"], r["ts"], r["ts"], r["id"], a.context)).fetchall()
            item["context_before"] = [dict(x) for x in reversed(before)]
            item["context_after"] = [dict(x) for x in after]
        if a.whole and r["source"] != "im":
            parts = kb.execute("SELECT id, body FROM items WHERE source=? AND container=?", (r["source"], r["container"])).fetchall()
            parts = sorted(parts, key=lambda x: int(x["id"].rsplit("#", 1)[-1]) if x["id"].rsplit("#", 1)[-1].isdigit() else 0)
            item["body"] = "\n\n".join(p["body"] or "" for p in parts)
        return {"status": "ok", "item": item}
    finally:
        kb.close()


def _activate_from_args(a) -> Path | None:
    """--lake（或环境变量 BRAIN_LAKE）给了就切到 brain-lake 模式。"""
    lake = L.resolve(getattr(a, "lake", None))
    if not lake:
        return None
    owner = getattr(a, "owner", None) or os.environ.get("SECOND_BRAIN_OWNER") or ""
    L.activate(lake, getattr(a, "brain", None), owner=owner)
    return lake


def _cloud_cfg(a) -> dict:
    cfg = load_config()
    owner = getattr(a, "owner", None) or os.environ.get("SECOND_BRAIN_OWNER") or load_status().get("owner")
    if owner:
        cfg["owner"] = owner
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="second-brain 每日编译")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--brain", required=True)
    i.add_argument("--lake", help="本机 brain-lake 克隆：hook 把会话和会话卡推到这里")
    i.add_argument("--owner")
    i.add_argument("--cards-since")
    h = sub.add_parser("install-hook")
    h.add_argument("--remove", action="store_true")

    def lake_opts(p, required=False):
        p.add_argument("--lake", required=required and not os.environ.get("BRAIN_LAKE"),
                       help="brain-lake 仓库路径（或环境变量 BRAIN_LAKE）")
        p.add_argument("--brain", help="知识仓库路径（默认取配置或环境变量 BRAIN_REPO）")
        p.add_argument("--owner", help="仓库主人的名字（默认取环境变量 SECOND_BRAIN_OWNER 或 state 里的 owner）")

    for name in ("prepare", "compile", "commit", "daily", "prompt"):
        p = sub.add_parser(name)
        p.add_argument("--date", default=None)
        if name in ("compile", "daily"):
            p.add_argument("--runner", choices=["auto", "claude", "none"], default=None)
        if name in ("commit", "daily"):
            p.add_argument("--no-push", action="store_true")
        if name in ("prepare", "prompt", "commit"):
            lake_opts(p)
    v = sub.add_parser("validate")
    v.add_argument("--all", action="store_true")
    v.add_argument("--paths", nargs="*")
    lake_opts(v)
    lake_opts(sub.add_parser("status"))
    for name in ("cloud-daily", "cloud-prepare", "cloud-finish"):
        p = sub.add_parser(name)
        lake_opts(p, required=True)
        p.add_argument("--date", default=None, required=name == "cloud-finish")
        p.add_argument("--intraday", action="store_true",
                       help="白天每小时跑：当天有新原料就增量编，21:45 以后定稿；没有新原料就什么都不做")
        if name == "cloud-finish":
            p.add_argument("--no-push", action="store_true")
            p.add_argument("--auto", action="store_true", help="日期是自动选的：收尾后告诉你还有没有漏编的日期")
    k = sub.add_parser("kb")
    lake_opts(k)
    ks = k.add_subparsers(dest="kbcmd", required=True)
    s = ks.add_parser("search")
    s.add_argument("query")
    s.add_argument("--source")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("--chat")
    s.add_argument("--limit", type=int, default=20)
    g = ks.add_parser("get")
    g.add_argument("id")
    g.add_argument("--context", type=int, default=0)
    g.add_argument("--whole", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        emit(cmd_init(a))
        return 0
    if a.cmd == "install-hook":
        emit(cmd_install_hook(a))
        return 0
    if a.cmd in ("cloud-daily", "cloud-prepare"):
        # 编译前把两个检出快进到远端最新（同一次运行里编第二天时，brain-lake 里已并入的卡已经删了）
        for repo_arg, key in ((getattr(a, "lake", None) or os.environ.get("BRAIN_LAKE"), "lake_branch"),
                              (getattr(a, "brain", None), "brain_branch")):
            rp = Path(repo_arg).expanduser() if repo_arg else None
            if rp and (rp / ".git").exists():
                br = load_config().get(key) or "main"
                if L.fetch(rp, br):
                    L.ff_checkout(rp, br)
    if a.cmd not in ("compile", "daily"):
        _activate_from_args(a)
    if a.cmd.startswith("cloud-") and not L.ACTIVE:
        raise SystemExit(f"{a.cmd} 需要 --lake <brain-lake 路径>")
    cfg = _cloud_cfg(a)
    date = getattr(a, "date", None) or today()
    if a.cmd == "cloud-daily":
        res = cloud_prepare(cfg, a.date, intraday=a.intraday)
        sys.stdout.reconfigure(encoding="utf-8")
        if res["status"] != "ok":
            print(f"第二大脑云端编译：{res['note']}。不需要做任何事，直接结束。")
            return 0
        print(Path(res["prompt_file"]).read_text(encoding="utf-8"))
        return 0
    if a.cmd == "cloud-prepare":
        emit(cloud_prepare(cfg, a.date, intraday=a.intraday))
        return 0
    if a.cmd == "cloud-finish":
        res = cloud_finish(cfg, a.date, push=not a.no_push, explicit=not a.auto, intraday=a.intraday)
        emit(res)
        return 0 if res.get("status") == "ok" else 1
    if a.cmd == "kb":
        emit(cmd_kb(cfg, a))
        return 0
    if a.cmd == "prepare":
        emit(prepare(cfg, date))
    elif a.cmd == "compile":
        res = compile_run(cfg, date, a.runner or cfg.get("compile_runner") or "auto")
        emit(res)
        return 0 if res.get("status") == "ok" else 1
    elif a.cmd == "prompt":
        sys.stdout.reconfigure(encoding="utf-8")
        print(compile_prompt(cfg, date))
    elif a.cmd == "validate":
        res = validate(cfg, a.all, a.paths)
        emit(res)
        return 0 if res["ok"] else 1
    elif a.cmd == "commit":
        res = commit(cfg, date, push=not a.no_push, runner="manual")
        emit(res)
        return 0 if res.get("status") == "ok" else 1
    elif a.cmd == "daily":
        res = daily(cfg, a.date, a.runner or "", push=not a.no_push)
        emit(res)
        return 0 if res.get("ok") else 1
    else:
        emit(load_status() or {"status": "never-run"})
    return 0


if __name__ == "__main__":
    sys.exit(main())

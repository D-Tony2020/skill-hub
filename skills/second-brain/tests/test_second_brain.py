"""second-brain 单元测试：python -m unittest discover -s tests（在 skills/second-brain 目录下运行）。

全部用临时目录和合成数据，不碰本机真实的 ~/.claude、原始湖和知识仓库。
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import date as Date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="sb-test-"))


def _cleanup():
    def force(func, path, _exc):   # Windows 上 .git 里的对象是只读的
        os.chmod(path, 0o700)
        func(path)
    shutil.rmtree(TMP, onerror=force)


atexit.register(_cleanup)
os.environ.update({
    "SECOND_BRAIN_HOME": str(TMP / "home"),
    "AGENT_SESSIONS_HOME": str(TMP / "lake"),
    "CLAUDE_PROJECTS_DIR": str(TMP / "projects"),
    "BRAIN_REPO": str(TMP / "brain"),
    "FEISHU_KB_HOME": str(TMP / "no-feishu"),
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import sbcommon  # noqa: E402
import sessions as S  # noqa: E402
import session_card as C  # noqa: E402
import brain as B  # noqa: E402
import publish as P  # noqa: E402
import ledger as K  # noqa: E402
import voice as V  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"


def rec(**kw):
    base = {"sessionId": SID, "cwd": "C:\\Users\\x\\Desktop\\FDE\\客户\\甲乙丙\\单据 Agent", "gitBranch": "main",
            "isSidechain": False}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def user(text, ts, **kw):
    return rec(type="user", timestamp=ts, message={"role": "user", "content": text}, origin={"kind": "human"}, **kw)


def asst(blocks, ts):
    return rec(type="assistant", timestamp=ts, message={"role": "assistant", "model": "claude-x", "content": blocks})


def result(tid, text, ts, err=False):
    return rec(type="user", timestamp=ts, message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": err}]})


def make_transcript(path: Path, extra_lines=()):
    lines = [
        json.dumps({"type": "custom-title", "customTitle": "甲乙丙单据测试", "sessionId": SID}, ensure_ascii=False),
        user("帮我改一下解析器，参考 https://example.com/spec ，token: abcdefgh12345678", "2026-12-03T02:00:00Z"),
        asst([{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "C:\\a\\b.py"}}], "2026-12-03T02:00:05Z"),
        result("t1", "很长的文件内容 https://should-not-appear.example.com", "2026-12-03T02:00:06Z"),
        asst([{"type": "tool_use", "id": "t2", "name": "Edit", "input": {"file_path": "C:\\a\\b.py", "old_string": "x", "new_string": "y"}}], "2026-12-03T02:01:00Z"),
        result("t2", "ok", "2026-12-03T02:01:01Z"),
        asst([{"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "ls -la"}}], "2026-12-03T02:01:10Z"),
        result("t3", "listing", "2026-12-03T02:01:11Z"),
        asst([{"type": "tool_use", "id": "t4", "name": "Bash", "input": {"command": "git push origin main"}}], "2026-12-03T02:02:00Z"),
        result("t4", "To https://github.com/acme/repo.git", "2026-12-03T02:02:01Z"),
        asst([{"type": "text", "text": "中间的话，不算最终回复"}], "2026-12-03T02:02:30Z"),
        asst([{"type": "tool_use", "id": "t5", "name": "mcp__feishu__feishu_write", "input": {"args": ["im", "+send"]}}], "2026-12-03T02:03:00Z"),
        result("t5", "failed", "2026-12-03T02:03:01Z", err=True),
        asst([{"type": "text", "text": "改好了，PR 在 https://github.com/acme/repo/pull/7"}], "2026-12-03T02:04:00Z"),
        rec(type="user", timestamp="2026-12-03T02:05:00Z", isMeta=True, origin={"kind": "peer", "from": "x"},
            message={"role": "user", "content": "另一个会话发来的消息"}),
        user("不对，应该是按交期排", "2026-12-03T02:10:00Z"),
        asst([{"type": "tool_use", "id": "t6", "name": "mcp__ccd_turn__wrap_up", "input": {"recap": "解析器改完，测试未跑。"}}], "2026-12-03T02:11:00Z"),
        asst([{"type": "text", "text": "已按交期改。"}], "2026-12-03T02:11:05Z"),
        json.dumps({"type": "frame-link", "sessionId": SID, "title": "方案", "frameUrl": "https://claude.ai/artifact/abc",
                    "timestamp": "2026-12-03T02:11:06Z"}),
        *extra_lines,
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_brain(repo: Path):
    (repo / ".brain" / "local").mkdir(parents=True, exist_ok=True)
    (repo / "inbox" / "agents").mkdir(parents=True, exist_ok=True)
    (repo / "evidence").mkdir(parents=True, exist_ok=True)
    (repo / "journal").mkdir(parents=True, exist_ok=True)
    (repo / ".brain" / "local" / "aliases.yml").write_text(
        "customers:\n  JY: 甲乙丙\nsearch_keywords:\n  JY: [甲乙]\nroles:\n  JY:\n    厂长: Zhangsan\n", encoding="utf-8")
    (repo / ".brain" / "project-map.yml").write_text(
        "projects:\n  jy-doc:\n    customer: JY\n    local_paths: ['Desktop/FDE/客户/*/单据 Agent']\n", encoding="utf-8")
    (repo / ".brain" / "redact.yml").write_text("deny_patterns:\n  - '(?i)(password|passwd|pwd)\\s*[:=]'\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".brain/local/\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    (repo / "now.md").write_text("---\nid: now\ntype: now\nvisibility: private\nas_of: 2026-12-03T15:00+08:00\n---\n\n# now\n", encoding="utf-8")
    (repo / "evidence" / "refs.jsonl").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        make_transcript(TMP / "projects" / "C--proj" / f"{SID}.jsonl")
        (TMP / "projects" / "C--proj" / SID / "subagents").mkdir(parents=True, exist_ok=True)
        make_transcript(TMP / "projects" / "C--proj" / SID / "subagents" / "agent-1.jsonl")
        if not (TMP / "brain" / ".git").exists():
            make_brain(TMP / "brain")
        sbcommon.SB_HOME.mkdir(parents=True, exist_ok=True)
        (sbcommon.SB_HOME / "config.json").write_text(json.dumps(
            {"brain_repo": str(TMP / "brain"), "card_llm": "off", "compile_runner": "none", "push": False,
             "cards_since": "2026-12-01", "owner": "tester", "exports_dir": str(TMP / "exports")}), encoding="utf-8")
        cls.cfg = sbcommon.load_config()


class TestYamlAndRedact(Base):
    def test_yaml_subset(self):
        d = sbcommon.yaml_load("a:\n  b: [x, 'y z']  # c\n  c:\n    - 1\n    - two\nd: \"q: r\"\n")
        self.assertEqual(d, {"a": {"b": ["x", "y z"], "c": [1, "two"]}, "d": "q: r"})

    def test_mask_and_sanitize(self):
        self.assertNotIn("abcdefgh12345678", sbcommon.mask_secrets("token: abcdefgh12345678"))
        aliases = sbcommon.load_aliases(TMP / "brain")
        out = sbcommon.sanitize_for_brain("甲乙丙的 Zhangsan 说 13812345678，ghp_" + "a" * 36, aliases)
        self.assertNotIn("甲乙丙", out)
        self.assertNotIn("Zhangsan", out)
        self.assertNotIn("13812345678", out)
        self.assertIn("JY", out)
        self.assertNotIn("ghp_", out)


class TestHarvest(Base):
    def test_parse_keeps_only_what_matters(self):
        s = S.parse_transcript(TMP / "projects" / "C--proj" / f"{SID}.jsonl")
        self.assertEqual(len(s.turns), 2)
        t0 = s.turns[0]
        texts = [w["text"] for w in t0.writes]
        self.assertTrue(any(x.startswith("Edit ") for x in texts))
        self.assertTrue(any("git push" in x for x in texts))
        self.assertFalse(any("ls -la" in x for x in texts))
        self.assertTrue(any(w["failed"] for w in t0.writes if "feishu_write" in w["text"]))
        self.assertEqual(t0.reply, "改好了，PR 在 https://github.com/acme/repo/pull/7")
        self.assertIn("https://github.com/acme/repo/pull/7", t0.links)
        self.assertNotIn("https://should-not-appear.example.com", t0.links)
        self.assertEqual(t0.notes, ["另一个会话发来的消息"])
        self.assertEqual(s.turns[1].recap, "解析器改完，测试未跑。")
        self.assertIn("https://claude.ai/artifact/abc", s.turns[1].links)
        body = S.render_turn(t0)
        self.assertNotIn("abcdefgh12345678", body)

    def test_incremental_and_subagents_skipped(self):
        r1 = S.harvest(self.cfg)
        self.assertEqual(r1["sessions"], 1)          # 子代理转录不收
        r2 = S.harvest(self.cfg)
        self.assertEqual(r2["changed_files"], 0)     # 没变化就不处理
        conn = sbcommon.lake_db(TMP / "lake", readonly=True)
        row = conn.execute("SELECT project, n_turns FROM sessions WHERE session_id=?", (SID,)).fetchone()
        conn.close()
        self.assertEqual(row["project"], "jy-doc")
        self.assertEqual(row["n_turns"], 2)

    def test_never_read_paths(self):
        with self.assertRaises(ValueError):
            S.parse_transcript(TMP / "session-env" / "x.jsonl")


class TestExport(Base):
    def test_import_zip(self):
        conv = {"uuid": "c-1", "name": "定价讨论", "created_at": "2026-12-01T01:00:00Z", "updated_at": "2026-12-01T02:00:00Z",
                "chat_messages": [
                    {"sender": "human", "text": "帮我写个方案", "created_at": "2026-12-01T01:00:00Z",
                     "attachments": [{"file_name": "需求.pdf"}], "content": [{"type": "text", "text": "帮我写个方案"}]},
                    {"sender": "assistant", "created_at": "2026-12-01T01:01:00Z", "content": [
                        {"type": "tool_use", "name": "artifacts", "input": {"command": "create", "title": "方案 v1"}},
                        {"type": "text", "text": "写好了"}]}]}
        proj = {"uuid": "p-1", "name": "FDE", "description": "d", "prompt_template": "按 FDE 规范回答",
                "docs": [{"filename": "规范.md", "content": "xx"}], "updated_at": "2026-12-01T00:00:00Z",
                "conversations": [{"uuid": "c-1"}]}
        z = TMP / "export.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("data/conversations.json", json.dumps([conv], ensure_ascii=False))
            f.writestr("data/projects.json", json.dumps([proj], ensure_ascii=False))
        r = S.import_export(self.cfg, z)
        self.assertEqual((r["imported"], r["projects"]), (1, 1))
        self.assertEqual(S.import_export(self.cfg, z)["skipped"], 1)
        conn = sbcommon.lake_db(TMP / "lake", readonly=True)
        it = conn.execute("SELECT * FROM items WHERE id='claude-project:c-1#000'").fetchone()
        conn.close()
        self.assertIn("Artifact create 「方案 v1」", it["body"])
        self.assertIn("需求.pdf", it["body"])
        self.assertEqual(it["url"], "https://claude.ai/chat/c-1")


class TestCardAndCompile(Base):
    def test_card_then_compile_validate_commit(self):
        S.harvest(self.cfg)
        res = C.write_card(self.cfg, SID, use_llm=False)
        self.assertEqual(res["status"], "ok")
        card = Path(res["card"])
        text = card.read_text(encoding="utf-8")
        self.assertIn("type: session-card", text)
        self.assertIn("project: proj-jy-doc", text)
        self.assertNotIn("甲乙丙", text)
        self.assertIn("【候选·待核】不对，应该是按交期排", text)
        again = C.write_card(self.cfg, SID, use_llm=False)
        self.assertEqual(again["card"], res["card"])          # 未编译前原地更新
        # 编译（机械汇总）+ 校验 + 提交
        B.prepare(self.cfg, "2026-12-03")
        comp = B.compile_run(self.cfg, "2026-12-03", "none")
        self.assertEqual(comp["runner"], "none")
        v = B.validate(self.cfg)
        self.assertTrue(v["ok"], v["errors"])
        c = B.commit(self.cfg, "2026-12-03", push=False, runner="none")
        self.assertTrue(c["committed"])
        self.assertTrue(card.exists())                         # 机械汇总不算并入，卡留着
        self.assertIn("2026-12-03", B.load_status()["compiled"])
        B.prepare(self.cfg, "2026-12-03")
        B.commit(self.cfg, "2026-12-03", push=False, runner="claude")
        self.assertFalse(card.exists())                        # 真正编译并入后删卡

    def test_validate_catches_problems(self):
        repo = TMP / "brain"
        bad = repo / "projects" / "x" / "card.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("---\nid: now\ntype: project-card\nvisibility: private\nas_of: 2026-12-03T15:00+08:00\n---\n"
                       "甲乙丙 的进展 ← ev:feishu/im/om_unregistered\npassword: hunter2\n", encoding="utf-8")
        nofm = repo / "domain" / "x.md"
        nofm.parent.mkdir(parents=True, exist_ok=True)
        nofm.write_text("# no frontmatter\n", encoding="utf-8")
        try:
            v = B.validate(self.cfg)
            joined = "\n".join(v["errors"])
            self.assertFalse(v["ok"])
            self.assertIn("没有登记", joined)
            self.assertIn("真名", joined)
            self.assertIn("密钥", joined)
            self.assertIn("缺 frontmatter", joined)
            self.assertIn("重复", joined)
            self.assertNotIn("hunter2", joined)               # 报告不重复敏感内容
        finally:
            bad.unlink()
            nofm.unlink()

    def test_hook_returns_fast_and_ignores_children(self):
        env = {**os.environ, "SECOND_BRAIN_CHILD": "1"}
        r = subprocess.run([sys.executable, str(Path(C.__file__)), "hook"], input=json.dumps({"session_id": SID}),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)


# ---------------- 云端模式：brain-lake ----------------

import time  # noqa: E402

import lake as L  # noqa: E402

SID2 = "99999999-8888-7777-6666-555555555555"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def sh(*args, cwd=None):
    return subprocess.run(["git", *args], check=True, capture_output=True, cwd=cwd, text=True, encoding="utf-8").stdout


def make_remote(name: str, seed: dict | None = None) -> tuple[Path, Path]:
    """一个裸仓库（当 GitHub）和它的克隆；seed 是要先提交推上去的 {相对路径: 内容}。"""
    bare, clone = TMP / f"{name}.git", TMP / name
    sh("init", "-q", "--bare", str(bare))
    sh("-C", str(bare), "symbolic-ref", "HEAD", "refs/heads/main")
    sh("clone", "-q", str(bare), str(clone))
    sh("-C", str(clone), "symbolic-ref", "HEAD", "refs/heads/main")
    sh("-C", str(clone), "config", "user.name", "t")
    sh("-C", str(clone), "config", "user.email", "t@t")
    if seed:
        for rel, text in seed.items():
            f = clone / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8", newline="\n")
        sh("-C", str(clone), "add", "-A")
        sh("-C", str(clone), "commit", "-q", "-m", "seed")
        sh("-C", str(clone), "push", "-q", "origin", "main")
    return bare, clone


def clone_of(bare: Path, name: str) -> Path:
    """同一个远端的另一份克隆（当另一台机器 / GitHub Actions）。"""
    other = TMP / name
    sh("clone", "-q", str(bare), str(other))
    sh("-C", str(other), "config", "user.name", "o")
    sh("-C", str(other), "config", "user.email", "o@o")
    return other


def remote_files(bare: Path, prefix: str = "") -> dict:
    out = sh("-C", str(bare), "ls-tree", "-r", "main", *(["--", prefix] if prefix else []))
    return {line.split("\t", 1)[1]: line.split()[2] for line in out.splitlines() if "\t" in line}


def remote_text(bare: Path, rel: str) -> str:
    return sh("-C", str(bare), "show", f"main:{rel}")


def isolated_cfg(name: str, **kw) -> dict:
    """lake 测试用的配置：自己的转录目录和原始湖，不影响上面的用例。"""
    cfg = sbcommon.load_config()
    cfg.update({"claude_projects": str(TMP / f"projects-{name}"), "lake_home": str(TMP / f"lake-{name}"), "card_llm": "off",
                "exports_dir": str(TMP / f"exports-{name}")}, **kw)
    return cfg


def jsonl(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def im(mid, ts, body, chat="oc_jy", kind="group", name="甲乙丙项目群"):
    return {"id": f"im:{mid}", "source": "im", "container": chat, "container_name": name, "title": "", "author": "张三",
            "ts": ts, "url": f"https://example.com/{mid}", "path": "", "body": body, "extra": "", "updated_at": ts,
            "kind": kind, "origin_updated": ts}


def voice_day(date: str, *pairs: str) -> str:
    items = [{"id": i, "time": f"{i[:2]}:{i[2:4]}", "kind": "决定", "scope": "工作", "who": "本人", "to": "", "text": t, "due": "", "due_text": ""}
             for i, t in zip(pairs[::2], pairs[1::2])]
    return json.dumps({"format": V.DAY_FORMAT, "date": date, "segments": 1, "latest": "23:00", "items": items}, ensure_ascii=False) + "\n"


def card_md(sid: str, day: str, note: str) -> str:
    return (f"---\nid: card-{sid[:8]}-001\ntype: session-card\nvisibility: private\nas_of: {day}T12:00+08:00\nagent: claude-code\n"
            f"session: ev:claude/{sid}\ntime: {day} 10:00–11:00\nproject: unknown\nturns: 1-2\ngenerated_by: rules\n---\n\n# {note}\n")


class LakeBase(Base):
    def setUp(self):
        shutil.rmtree(L.OUTBOX, ignore_errors=True)

    def tearDown(self):
        L.deactivate()


class TestLakeRebuild(LakeBase):
    def test_rebuild_from_lake(self):
        lake = TMP / "lake-rebuild"
        jsonl(lake / "feishu/items/im/2026-12.jsonl", [
            im("om_1", "2026-12-03 09:00", "旧内容"), im("om_2", "2026-12-03 09:05", "第二条"),
            im("om_1", "2026-12-03 09:00", "改过的内容")])     # 同 id 后出现的覆盖
        jsonl(lake / "feishu/items/docs/2026-12.jsonl", [
            {"id": "doc:tok1#0", "source": "docs", "container": "tok1", "container_name": "方案", "title": "方案", "ts": "2026-12-03 10:00",
             "body": "正文", "kind": "docx", "origin_updated": "2026-12-03 10:00", "extra": {"k": 1}}])
        (lake / "feishu/state.json").write_text('{"im": {"last_ok": "2026-12-03 20:00", "fail_count": 0}}', encoding="utf-8")
        (lake / "config").mkdir(parents=True)
        (lake / "config/aliases.yml").write_text("customers:\n  JY: 甲乙丙\n", encoding="utf-8")
        S.harvest(self.cfg)
        conn = sbcommon.lake_db(TMP / "lake", readonly=True)
        n_items = conn.execute("SELECT COUNT(*) FROM items WHERE container=?", (SID,)).fetchone()[0]
        exp = L.enqueue_sessions(self.cfg, conn, out_dir=lake)
        conn.close()
        self.assertGreaterEqual(exp["sessions"], 1)
        self.assertTrue((lake / "claude/sessions/2026-12" / f"{SID}.md").exists())
        info = L.activate(lake, TMP / "brain")
        self.assertTrue(info["feishu"]["rebuilt"] and info["sessions"]["rebuilt"])
        cfg = sbcommon.load_config()
        kb = B._kb(cfg)
        self.assertEqual(kb.execute("SELECT COUNT(*) FROM items").fetchone()[0], 3)
        self.assertEqual(kb.execute("SELECT body FROM items WHERE id='im:om_1'").fetchone()[0], "改过的内容")
        self.assertEqual(kb.execute("SELECT mode FROM chats WHERE chat_id='oc_jy'").fetchone()[0], "group")
        self.assertEqual(json.loads(kb.execute("SELECT extra FROM items WHERE id='doc:tok1#0'").fetchone()[0]), {"k": 1})
        kb.close()
        self.assertTrue(B._feishu_status(cfg)["available"])
        lk = sbcommon.lake_db(sbcommon.path_of(cfg, "lake_home"), readonly=True)
        self.assertEqual(lk.execute("SELECT COUNT(*) FROM items WHERE container=?", (SID,)).fetchone()[0], n_items)
        self.assertEqual(lk.execute("SELECT project FROM sessions WHERE session_id=?", (SID,)).fetchone()[0], "jy-doc")
        lk.close()
        self.assertEqual(sbcommon.aliases_file(None), lake / "config/aliases.yml")
        self.assertFalse(L.activate(lake, TMP / "brain")["feishu"]["rebuilt"])   # 没变就复用


class TestOverlayPush(LakeBase):
    def test_push_retry_and_safe_delete(self):
        bare, clone = make_remote("ov", {"claude/cards/a.md": "v1\n", "feishu/x.jsonl": "{}\n"})
        other = clone_of(bare, "ov-other")
        # 别人（GitHub Actions）先推了一个提交，这边的远端引用是旧的：第一次推送被拒，重新拉取后再推
        (other / "feishu/x.jsonl").write_text('{"n": 2}\n', encoding="utf-8")
        sh("-C", str(other), "commit", "-qam", "feishu")
        sh("-C", str(other), "push", "-q", "origin", "main")
        real, calls = L.fetch, []

        def lazy_fetch(repo, branch="main", timeout=60):
            calls.append(1)
            return True if len(calls) == 1 else real(repo, branch, timeout)
        L.fetch = lazy_fetch
        try:
            r = L.overlay_push(clone, {"claude/sessions/2026-12/s.md": b"hello\n"}, message="m")
        finally:
            L.fetch = real
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["attempts"], 2)
        files = remote_files(bare)
        self.assertIn("claude/sessions/2026-12/s.md", files)
        self.assertEqual(remote_text(bare, "feishu/x.jsonl"), '{"n": 2}\n')       # 别人的提交没被覆盖
        self.assertEqual(sh("-C", str(clone), "rev-parse", "HEAD").strip(), sh("-C", str(bare), "rev-parse", "main").strip())
        # 卡在读取之后被改过：不删；没改过：删
        (other / "claude/cards/a.md").write_text("v2\n", encoding="utf-8")
        sh("-C", str(other), "pull", "-q", "--ff-only")
        sh("-C", str(other), "commit", "-qam", "card v2")
        sh("-C", str(other), "push", "-q", "origin", "main")
        r = L.overlay_push(clone, {"state/second-brain.json": b"{}\n"}, {"claude/cards/a.md": L.blob_sha(b"v1\n")})
        self.assertEqual(r["kept"], ["claude/cards/a.md"])
        self.assertIn("claude/cards/a.md", remote_files(bare))
        r = L.overlay_push(clone, {}, {"claude/cards/a.md": L.blob_sha(b"v2\n")})
        self.assertEqual(r["deleted"], ["claude/cards/a.md"])
        self.assertNotIn("claude/cards/a.md", remote_files(bare))
        self.assertFalse(L.overlay_push(clone, {"state/second-brain.json": b"{}\n"})["pushed"])   # 没变化不提交


class TestHookToLake(LakeBase):
    def test_card_push_update_and_after_compile(self):
        bare, clone = make_remote("hk")          # 空仓库也能推
        cfg = isolated_cfg("hk", brain_lake=str(clone))
        tr = Path(cfg["claude_projects"]) / "C--proj" / f"{SID2}.jsonl"
        make_transcript(tr)
        tr.write_text(tr.read_text(encoding="utf-8").replace(SID, SID2), encoding="utf-8")
        res = C.worker_end(cfg, SID2, tr)
        self.assertEqual(res["card"]["status"], "ok", res)
        rel = f"claude/cards/2026-12-03-{SID2[:8]}.md"
        self.assertEqual(res["lake"]["status"], "ok", res)
        files = remote_files(bare)
        self.assertIn(rel, files)
        self.assertIn(f"claude/sessions/2026-12/{SID2}.md", files)
        self.assertIn(f"claude/sessions/2026-12/{SID2}.json", files)
        self.assertEqual(L.outbox_files(), {})                     # 推成功就清掉队列
        self.assertNotIn("甲乙丙", remote_text(bare, rel))
        doc = json.loads(remote_text(bare, f"claude/sessions/2026-12/{SID2}.json"))
        self.assertEqual(doc["session"]["card_path"], rel)
        # 卡还没编译：同一个会话再结束一次，原地更新同一张卡
        res = C.worker_end(cfg, SID2, tr)
        self.assertTrue(res["card"]["card"].replace("\\", "/").endswith(rel))
        self.assertEqual(res["card"]["turns"], "1-2")
        # 云端编译并入后删掉了卡：下一次只写新的轮次
        L.overlay_push(clone, {}, {rel: None})
        res = C.worker_end(cfg, SID2, tr)
        self.assertEqual(res["card"]["status"], "skip")            # 没有新的用户消息
        make_transcript(tr, [user("再加一个导出功能", "2026-12-03T05:00:00Z"),
                             asst([{"type": "text", "text": "加好了"}], "2026-12-03T05:01:00Z")])
        tr.write_text(tr.read_text(encoding="utf-8").replace(SID, SID2), encoding="utf-8")
        res = C.worker_end(cfg, SID2, tr)
        self.assertEqual(res["card"]["turns"], "3-3")
        self.assertIn("turns: 3-3", remote_text(bare, rel))

    def test_offline_queues_then_pushes(self):
        bare, clone = make_remote("q")
        cfg = isolated_cfg("q", brain_lake=str(TMP / "not-cloned-yet"))
        L.outbox_put("claude/cards/x.md", b"card\n")
        self.assertEqual(L.flush(cfg)["status"], "queued")
        self.assertEqual(len(L.outbox_files()), 1)
        cfg["brain_lake"] = str(clone)
        self.assertEqual(L.flush(cfg)["status"], "ok")
        self.assertIn("claude/cards/x.md", remote_files(bare))
        self.assertEqual(L.outbox_files(), {})

    def test_push_backfill_out_dir(self):
        S.harvest(self.cfg)
        out = TMP / "backfill-out"
        res = S.push_backfill(self.cfg, out_dir=out)
        self.assertGreaterEqual(res["export"]["sessions"], 1)
        self.assertTrue((out / "claude/sessions/2026-12" / f"{SID}.json").exists())
        self.assertTrue(res.get("state_seeded"))
        self.assertEqual(S.push_backfill(self.cfg, out_dir=out)["export"]["files"], 0)   # 第二次没有变化

    def test_session_start_is_fast_and_silent(self):
        home = TMP / "home-ss"
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.json").write_text(json.dumps({"claude_projects": str(TMP / "empty-projects"),   # 不碰真实的 ~/.claude
                                                      "lake_home": str(TMP / "lake-ss"),
                                                      "exports_dir": str(TMP / "exports-ss")}), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("BRAIN_REPO", "BRAIN_LAKE")}
        env["SECOND_BRAIN_HOME"] = str(home)
        t0 = time.time()
        r = subprocess.run([sys.executable, str(SCRIPTS / "session_card.py"), "session-start"], input='{"session_id": "x", "source": "startup"}',
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertLess(time.time() - t0, 15)
        self.assertEqual((r.returncode, r.stdout), (0, ""))           # SessionStart 的 stdout 会进会话上下文，必须为空
        log = home / "logs" / "cards.log"
        for _ in range(100):                                            # 等后台进程跑完，免得清理临时目录时它还开着文件
            if log.exists() and "worker-start" in log.read_text(encoding="utf-8"):
                break
            time.sleep(0.2)
        self.assertIn("worker-start", log.read_text(encoding="utf-8"))
        self.assertNotIn("ERROR", log.read_text(encoding="utf-8"))


class TestCloudCompile(LakeBase):
    def test_prepare_compile_finish(self):
        S.harvest(self.cfg)
        stage = TMP / "lake-stage"
        conn = sbcommon.lake_db(TMP / "lake", readonly=True)
        L.enqueue_sessions(self.cfg, conn, out_dir=stage)
        conn.close()
        seed = {p.relative_to(stage).as_posix(): p.read_text(encoding="utf-8") for p in stage.rglob("*") if p.is_file()}
        seed.update({
            "feishu/items/im/2026-12.jsonl": json.dumps(im("om_c1", "2026-12-03 09:00", "甲乙丙说下周验收"), ensure_ascii=False) + "\n"
                                             + json.dumps(im("om_c2", "2026-12-03 10:00", "下周三上线，预算二十万"), ensure_ascii=False) + "\n",
            "feishu/state.json": '{"im": {"last_ok": "2026-12-03 21:00", "fail_count": 0}}\n',
            "config/aliases.yml": "customers:\n  JY: 甲乙丙\n",
            "claude/cards/2026-12-03-aaaaaaaa.md": card_md(SID, "2026-12-03", "卡一"),
            "claude/cards/2026-12-03-bbbbbbbb.md": card_md(SID, "2026-12-03", "卡二"),
            "voice/days/2026-12-01.json": voice_day("2026-12-01", "0900-aaaa1111", "补录的旧决定"),
        })
        lake_bare, lake = make_remote("lake-c", seed)
        brain_bare = TMP / "brain-c.git"
        sh("init", "-q", "--bare", str(brain_bare))
        sh("-C", str(brain_bare), "symbolic-ref", "HEAD", "refs/heads/main")
        brain = TMP / "brain-c"
        make_brain(brain)
        sh("-C", str(brain), "branch", "-M", "main")
        sh("-C", str(brain), "remote", "add", "origin", str(brain_bare))
        sh("-C", str(brain), "push", "-q", "-u", "origin", "main")
        (brain / ".brain/local/aliases.yml").unlink()                # 云端没有 .brain/local：只能靠 brain-lake 的 config/aliases.yml
        sh("-C", str(brain), "checkout", "-q", "-b", "claude/run-1")  # 云端检出在别的分支上，也要推到 main
        other = clone_of(lake_bare, "lake-c-other")                     # 克隆之后本机又推了一张卡：编译前要快进拿到
        L.overlay_push(other, {"claude/cards/2026-12-03-cccccccc.md": card_md(SID, "2026-12-03", "卡三").encode("utf-8")})
        env = {k: v for k, v in os.environ.items() if k not in ("BRAIN_REPO", "BRAIN_LAKE", "AGENT_SESSIONS_HOME", "FEISHU_KB_HOME")}
        env.update(SECOND_BRAIN_HOME=str(TMP / "home-cloud"), SECOND_BRAIN_OWNER="Tester", PYTHONIOENCODING="utf-8")

        def run(*args, ok=True):
            r = subprocess.run([sys.executable, str(SCRIPTS / "brain.py"), *args], capture_output=True, text=True,
                               encoding="utf-8", env=env, timeout=120)
            if ok:
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            return r
        common = ["--lake", str(lake), "--brain", str(brain)]
        prep = json.loads(run("cloud-prepare", *common, "--date", "2026-12-03").stdout)
        self.assertEqual((prep["status"], prep["cards"], prep["sessions"], prep["feishu"]["im"]), ("ok", 3, 1, 2))
        self.assertEqual(prep["mode"], "final")                                  # 补编往日：定稿
        digest = Path(prep["digest"]).read_text(encoding="utf-8")
        self.assertIn("claude/cards/2026-12-03-aaaaaaaa.md", digest)
        self.assertIn("甲乙丙说下周验收", digest)
        self.assertIn("往日晚到的录音", digest)                              # 往前补录的，也要进编译
        self.assertIn("ev:voice/2026-12-01/0900-aaaa1111", digest)
        prompt = run("cloud-daily", *common, "--date", "2026-12-03").stdout
        self.assertIn("cloud-finish", prompt)
        self.assertIn("kb --lake", prompt)
        self.assertIn("Tester", prompt)
        self.assertNotIn("<!-- if:", prompt)
        self.assertNotIn("不要运行 git：提交由", prompt)                 # 本机段落不出现在云端提示词里
        self.assertIn("探针自测", prompt)                                  # 定稿段落
        self.assertNotIn("一个文件都不要改", prompt)                        # 增量段落不出现
        self.assertIn("今天第一次编译", digest)
        got = json.loads(run("kb", "--lake", str(lake), "get", "om_c1", "--context", "2").stdout)
        self.assertEqual(got["item"]["id"], "im:om_c1")
        # 编译期间本机又更新了卡二：收尾时不能删
        L.overlay_push(other, {"claude/cards/2026-12-03-bbbbbbbb.md": card_md(SID, "2026-12-03", "卡二·更新").encode("utf-8")})
        # 模拟编译会话：写日回顾、登记引用（先故意写进客户真名）
        jp = brain / "journal/2026/12/2026-12-03.md"
        jp.parent.mkdir(parents=True, exist_ok=True)
        body = ("---\nid: journal-2026-12-03\ntype: journal\nvisibility: private\nas_of: 2026-12-03T22:00+08:00\n---\n\n# 2026-12-03\n\n"
                "- 【事实】甲乙丙下周验收 ← ev:feishu/im/om_c1\n- 【事实】改了解析器 ← ev:claude/" + SID + "\n"
                "- 【陈述·张三 12-03】JY 下周三（12-10）上线，预算 20 万 ← ev:feishu/im/om_c2\n")
        jp.write_text(body, encoding="utf-8")
        logf = brain / "log/2026-12.md"
        logf.parent.mkdir(parents=True, exist_ok=True)
        logf.write_text(B.log_header("2026-12") + "\n## [2026-12-03 22:20] 定稿 | JY 上线时间\n- 改动：日回顾\n", encoding="utf-8")
        refs = [{"ev": "ev:feishu/im/om_c1", "source": "feishu", "kind": "im", "container": "JY 项目群", "ts": "2026-12-03 09:00",
                 "author": "", "url": "", "note": "验收时间", "visibility": "private"},
                {"ev": "ev:feishu/im/om_c2", "source": "feishu", "kind": "im", "container": "JY 项目群", "ts": "2026-12-03 10:00",
                 "author": "", "url": "", "note": "上线时间", "visibility": "private"},
                {"ev": f"ev:claude/{SID}", "source": "claude", "kind": "session", "container": "claude-code", "ts": "",
                 "author": "Tester", "url": "", "note": "解析器", "visibility": "private"}]
        (brain / "evidence/refs.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in refs), encoding="utf-8")
        bad = run("cloud-finish", *common, "--date", "2026-12-03", ok=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("真名", bad.stdout)
        self.assertIn("日期 12-10", bad.stdout)                           # 硬锚点：12-03（周四）的"下周三"是 12-09
        self.assertNotIn("20", "".join(e for e in json.loads(bad.stdout)["errors"] if "金额" in e))   # "二十万"对得上"20 万"
        self.assertEqual(remote_files(brain_bare, "journal"), {})       # 校验没过，什么都没推
        jp.write_text(body.replace("甲乙丙", "JY").replace("12-10", "12-09"), encoding="utf-8")
        # 定稿：探针自测
        sample = json.loads(run("probe-sample", *common, "--date", "2026-12-03").stdout)
        self.assertGreaterEqual(sample["count"], 2)
        self.assertIn("ev:feishu/im/om_c2", [x["ev"] for x in sample["items"]])
        pin = TMP / "probes-in.json"
        pin.write_text(json.dumps([{"ev": "ev:feishu/im/om_c2", "question": "JY 哪天上线", "expected": "12-09", "answer": "库里没有",
                                    "verdict": "漏"}], ensure_ascii=False), encoding="utf-8")
        badp = run("probe-record", *common, "--date", "2026-12-03", "--file", str(pin), ok=False)
        self.assertIn("fixed", badp.stdout)                                 # 判了漏要说补没补
        pin.write_text(json.dumps([{"ev": "ev:feishu/im/om_c2", "question": "JY 哪天上线", "expected": "12-09", "answer": "库里没有",
                                    "verdict": "漏", "fixed": True, "answered_by": "subagent"},
                                   {"ev": "ev:feishu/im/om_c1", "question": "JY 什么时候验收", "expected": "下周", "answer": "下周验收",
                                    "verdict": "对", "answered_by": "subagent"}], ensure_ascii=False), encoding="utf-8")
        rec = json.loads(run("probe-record", *common, "--date", "2026-12-03", "--file", str(pin)).stdout)
        self.assertEqual((rec["stats"]["对"], rec["stats"]["漏"], rec["stats"]["unfixed"]), (1, 1, 0))
        fin = json.loads(run("cloud-finish", *common, "--date", "2026-12-03").stdout)
        self.assertEqual(fin["status"], "ok", fin)
        self.assertEqual(fin["probe"]["total"], 2)
        self.assertIn("state/probes/2026-12-03.json", remote_files(lake_bare, "state"))
        self.assertTrue(fin["brain"]["pushed"])
        self.assertIn("journal/2026/12/2026-12-03.md", remote_files(brain_bare))
        self.assertEqual(fin["lake"]["deleted"], ["claude/cards/2026-12-03-aaaaaaaa.md", "claude/cards/2026-12-03-cccccccc.md"])
        self.assertEqual(fin["lake"]["kept"], ["claude/cards/2026-12-03-bbbbbbbb.md"])
        cards = remote_files(lake_bare, "claude/cards")
        self.assertEqual(list(cards), ["claude/cards/2026-12-03-bbbbbbbb.md"])
        state = json.loads(remote_text(lake_bare, "state/second-brain.json"))
        self.assertIn("2026-12-03", state["compiled"])
        self.assertTrue(state["last_cloud"]["ok"])
        self.assertEqual(state["voice_seen"], {"2026-12-01": ["0900-aaaa1111"]})
        st = json.loads(run("status", "--lake", str(lake)).stdout)
        self.assertIn("2026-12-03", st["compiled"])
        self.assertFalse((lake / "claude/cards/2026-12-03-aaaaaaaa.md").exists())   # 本地克隆也快进了
        # 同一天再编一次（白天增量）：编译输入只展开上次编译之后新进湖的消息
        sh("-C", str(other), "pull", "-q", "origin", "main")
        items = (other / "feishu/items/im/2026-12.jsonl").read_text(encoding="utf-8")
        items += json.dumps(im("om_c3", "2026-12-03 15:00", "测试环境已部署完"), ensure_ascii=False) + "\n"
        sess_rel = next(p.relative_to(other).as_posix() for p in (other / "claude/sessions").rglob(f"{SID}.json"))
        sess = json.loads((other / sess_rel).read_text(encoding="utf-8"))
        first_turn = sess["items"][0]["body"]
        extra = dict(sess["items"][-1], id=f"claude:{SID}#99", body="新的一轮：解析器上线了", ts="2026-12-03 16:00",
                     origin_updated="2026-12-03 16:00")
        sess["items"].append(extra)
        L.overlay_push(other, {"feishu/items/im/2026-12.jsonl": items.encode("utf-8"),
                               sess_rel: json.dumps(sess, ensure_ascii=False, indent=1).encode("utf-8"),
                               "voice/days/2026-12-02.json": voice_day("2026-12-02", "2300-bbbb2222", "定稿以后才整理出来的").encode("utf-8")})
        prep2 = json.loads(run("cloud-prepare", *common, "--date", "2026-12-03", "--mode", "incremental", "--intraday").stdout)
        self.assertEqual(prep2["mode"], "incremental")
        digest2 = Path(prep2["digest"]).read_text(encoding="utf-8")
        self.assertIn("已经编过一次", digest2)
        self.assertIn("测试环境已部署完", digest2)
        self.assertNotIn("下周三上线", digest2)                              # 编过的消息只列条数
        self.assertIn("已在之前的编译里处理过", digest2)
        self.assertIn("新的一轮：解析器上线了", digest2)                      # 会话的新轮次展开
        self.assertIn("更早的已编过", digest2)
        self.assertIn("2300-bbbb2222", digest2)
        self.assertNotIn("0900-aaaa1111", digest2)                          # 编过的晚到录音不再列
        self.assertNotIn(first_turn[:30], digest2)                          # 编过的轮次不再展开
        prompt2 = run("cloud-daily", *common, "--date", "2026-12-03", "--mode", "incremental", "--intraday").stdout
        self.assertIn("一个文件都不要改", prompt2)
        self.assertNotIn("探针自测（收尾前做", prompt2)
        self.assertIn("--intraday", prompt2)                                # 收尾命令带上 --intraday

    def test_pick_dates_reads_lake_state(self):
        lake = TMP / "lake-dates"
        (lake / "state").mkdir(parents=True, exist_ok=True)
        L.activate(lake)
        now = sbcommon.now_bj()
        target = now.date() if (now.hour, now.minute) >= (21, 45) else (now - B.timedelta(days=1)).date()
        days = [(target - B.timedelta(days=k)).isoformat() for k in (2, 1, 0)]
        B.save_status(compiled={d: {"at": f"{d} 22:05"} for d in days[:2]})
        self.assertEqual(B.pick_dates(None), [days[2]])
        self.assertTrue((lake / "state/second-brain.json").exists())
        B.save_status(compiled={d: {"at": f"{d} 22:05"} for d in days})
        self.assertEqual(B.pick_dates(None), [])

    def test_pick_dates_intraday(self):
        lake = TMP / "lake-intraday"
        (lake / "state").mkdir(parents=True, exist_ok=True)
        L.activate(lake)
        orig_now, orig_new = B.now_bj, B._has_new_inputs
        new_inputs = {"v": False}
        B._has_new_inputs = lambda ref, cfg=None: new_inputs["v"]
        try:
            day = B.datetime(2026, 12, 4, 10, 20, tzinfo=sbcommon.BJ)
            B.now_bj = lambda: day
            prev = ["2026-12-02", "2026-12-03"]
            B.save_status(compiled={d: {"at": f"{d} 22:20", "lake_head": "x"} for d in prev}, since="2026-12-02")
            self.assertEqual(B.pick_dates(None, intraday=True), [])                 # 白天、没有新原料
            new_inputs["v"] = True
            self.assertEqual(B.pick_dates(None, intraday=True), ["2026-12-04"])     # 白天、有新原料
            self.assertEqual(B.pick_dates(None), [])                                # 不开 intraday：白天只看昨天，昨天已编完
            st = B.load_status()
            st["compiled"]["2026-12-04"] = {"at": "2026-12-04 10:25", "lake_head": "y"}
            B.save_status(compiled=st["compiled"])
            new_inputs["v"] = False
            self.assertEqual(B.pick_dates(None, intraday=True), [])                 # 白天编过、之后没新原料
            B.now_bj = lambda: B.datetime(2026, 12, 4, 22, 20, tzinfo=sbcommon.BJ)
            self.assertEqual(B.pick_dates(None, intraday=True), ["2026-12-04"])     # 21:45 以后必编（定稿）
            st["compiled"]["2026-12-04"] = {"at": "2026-12-04 22:21"}
            B.save_status(compiled=st["compiled"])
            self.assertEqual(B.pick_dates(None, intraday=True), [])                 # 定稿后当天不再编
            B.now_bj = lambda: B.datetime(2026, 12, 6, 9, 20, tzinfo=sbcommon.BJ)
            self.assertEqual(B.pick_dates(None, intraday=True), ["2026-12-05"])     # 前一天漏编先补；今天没新原料
        finally:
            B.now_bj, B._has_new_inputs = orig_now, orig_new

    def test_trigger_sync(self):
        bare, lake = make_remote("lake-sync", {"feishu/state.json": "{}\n"})
        r = L.trigger_sync(lake, wait=1, poll=0.3)                        # 从没同步过：推触发文件，等不到就超时
        self.assertEqual(r["status"], "timeout")
        self.assertIn(L.SYNC_TRIGGER, remote_files(bare))
        n_trig = sh("-C", str(bare), "log", "--oneline", "main", "--", L.SYNC_TRIGGER).count("\n")
        L.trigger_sync(lake, wait=1, poll=0.3)                            # 触发还没完成：不重复推
        self.assertEqual(sh("-C", str(bare), "log", "--oneline", "main", "--", L.SYNC_TRIGGER).count("\n"), n_trig)
        other = clone_of(bare, "lake-sync-actions")                       # 模拟 workflow 同步完提交
        (other / "feishu/state.json").write_text('{"im": {}}\n', encoding="utf-8")
        sh("-C", str(other), "commit", "-qam", "feishu-sync: 2026-12-04 10:50")
        sh("-C", str(other), "push", "-q", "origin", "main")
        r = L.trigger_sync(lake, wait=2, poll=0.3)
        self.assertEqual(r["status"], "fresh")                            # 刚同步过：不触发

    def test_checkout_follows_remote_on_cloud_branches(self):
        """云端检出的是 claude/ 分支或游离提交：同步完也要快进，不然编译晚一小时。"""
        bare, lake = make_remote("lake-ff", {"feishu/state.json": "{}\n"})
        other = clone_of(bare, "lake-ff-actions")
        for i, where in enumerate((("checkout", "-q", "-b", "claude/run-1"), ("checkout", "-q", "--detach"), ("checkout", "-q", "main"))):
            sh("-C", str(lake), *where)
            (other / "feishu/state.json").write_text(json.dumps({"n": i}), encoding="utf-8")
            sh("-C", str(other), "commit", "-qam", f"sync {i}")
            sh("-C", str(other), "push", "-q", "origin", "main")
            L.fetch(lake, "main")
            self.assertTrue(L.ff_checkout(lake, "main"), where)
            self.assertEqual(json.loads((lake / "feishu/state.json").read_text(encoding="utf-8")), {"n": i})
        sh("-C", str(lake), "checkout", "-q", "-b", "feature/x", "HEAD~1")   # 人在别的分支上干活：不动
        self.assertFalse(L.ff_checkout(lake, "main"))
        self.assertIn("没跟上", B.sync_note({"status": "synced", "waited": 1, "last_sync": "x", "checked_out": False}))
        self.assertNotIn("没跟上", B.sync_note({"status": "synced", "waited": 1, "last_sync": "x", "checked_out": True}))

    def test_emit_without_stdout(self):
        old = sys.stdout
        try:
            sys.stdout = None
            sbcommon.emit({"a": 1})
        finally:
            sys.stdout = old

    def test_feishu_stale(self):
        orig = B.now_bj
        B.now_bj = lambda: B.datetime(2026, 12, 4, 10, 40, tzinfo=sbcommon.BJ)
        try:
            st = {"available": True, "sources": {"im": {"last_ok": "2026-12-03 21:54"}, "mail": {"last_ok": None, "unavailable": "没开通"}}}
            self.assertIn("12 小时", B.feishu_stale(st, "2026-12-04"))
            st["sources"]["im"]["last_ok"] = "2026-12-04 10:05"
            self.assertIsNone(B.feishu_stale(st, "2026-12-04"))
            self.assertIsNone(B.feishu_stale(st, "2026-12-03"))           # 补编往日：最后一次同步晚于那天结束
            st["sources"]["im"]["last_ok"] = "2026-12-03 21:54"
            self.assertIn("可能不全", B.feishu_stale(st, "2026-12-03"))
        finally:
            B.now_bj = orig

    def test_changed_since_paths(self):
        repo = TMP / "changed-since"
        shutil.rmtree(repo, ignore_errors=True)
        repo.mkdir(parents=True)
        sh("-C", str(repo), "init", "-q")
        for rel, msg in (("feishu/items/im/a.jsonl", "c1"), ("state/second-brain.json", "c2")):
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(msg, encoding="utf-8")
            sh("-C", str(repo), "add", "-A")
            sh("-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
        first = subprocess.run(["git", "-C", str(repo), "rev-list", "--max-parents=0", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
        self.assertFalse(B._changed_since(repo, first, B.INTRADAY_INPUTS))   # 只动了 state/，不算新原料
        self.assertTrue(B._changed_since(repo, first, ("state",)))
        self.assertTrue(B._changed_since(repo, None, B.INTRADAY_INPUTS))     # 没有参照，当作有变化
        self.assertTrue(B._changed_since(repo, "0" * 40, B.INTRADAY_INPUTS))  # 参照提交不存在，当作有变化


import guards as G  # noqa: E402


class TestGuards(unittest.TestCase):
    def test_markers(self):
        bad = G.marker_problems("【判断·Agent】x【陈述】y【事实·Dean】【建议·Dean】【未知·待查】【推断】【决策·Dean】")
        self.assertEqual(len(bad), 7)
        self.assertEqual(G.marker_problems("【事实】a【陈述·张三 12-01】b【判断】c【建议·Agent】d【未知】e【未知·冲突】f【待 Dean 补】"), [])

    def test_levels(self):
        text = "## 已验证到哪一级\n| 级别 | 内容 |\n|---|---|\n| 已产出 | a |\n| 生产环境验证 | b |\n| 客户反馈（不计级） | c |\n## 风险\n| 生产 | x |\n"
        self.assertEqual([n for n, _ in G.level_problems(text, None)], [5])
        self.assertEqual(G.level_problems(text, {4}), [])               # 只查新增的行

    def test_numbers_and_dates(self):
        self.assertEqual((G.cn_to_int("两千"), G.cn_to_int("十一"), G.cn_to_int("一百二十")), (2000, 11, 120))
        self.assertEqual(G.normalize_numbers("排了三次，预算二十万，百分之八十，1,200 元"), "排了3次，预算20万，80%，1200 元")
        src = G.Source([("项目进度来讲的话，下个礼拜一正式启用，排了三次，托管率百分之八十", B.datetime(2026, 11, 27).date())])
        ok = "- 【陈述·张三 11-27】下周一（11-30）正式启用，排了 3 次，托管率 80% ← ev:feishu/im/om_x"
        self.assertEqual(G.anchor_problems(ok, [src]), ([], []))
        errs, _ = G.anchor_problems(ok.replace("11-30", "12-01").replace("80%", "85%"), [src])
        self.assertEqual(len(errs), 2)
        self.assertIn("12-01", errs[0])
        self.assertIn("85", errs[1])
        # 原文"9 月 17 日"带空格也认得
        self.assertEqual(G.anchor_problems("- 【陈述·张三】9-17 现场交流 ← ev:x", [G.Source([("周报：9 月 17 日 现场交流", None)])]), ([], []))
        # 时刻、序数、路径、提交号、列表编号不算锚点
        self.assertFalse(any(G.anchors("1. 20:22 上云第 1 步，见 skills/a/b.py 和 4d885ab").values()))
        # 两位以上的普通数字对不上只给警告
        self.assertEqual(G.anchor_problems("- 【事实】建了 11 个节点 ← ev:x", [src]), ([], ["数字 11"]))

    def test_line_diff(self):
        added, removed, n = G.line_diff("a\nb\nc\n", "a\nB\nc\nd\n")
        self.assertEqual((added, removed, n), ([(2, "B"), (4, "d")], 1, 3))
        self.assertEqual(G.line_diff(None, "x\ny")[0], [(1, "x"), (2, "y")])


class TestValidateGuards(Base):
    def setUp(self):
        self.repo = TMP / f"brain-guards-{self._testMethodName}"
        shutil.rmtree(self.repo, ignore_errors=True)
        make_brain(self.repo)
        card = self.repo / "projects/jy/card.md"
        card.parent.mkdir(parents=True)
        body = "\n".join(f"- 条目 {i}" for i in range(20))
        card.write_text("---\nid: proj-jy\ntype: project-card\nvisibility: private\nas_of: 2026-12-03T15:00+08:00\n---\n\n"
                        "## 现在在哪一步\n- 【事实】进行中\n\n## 未闭环\n- 【判断·Agent】旧内容里的错标记不拦\n" + body + "\n", encoding="utf-8")
        sh("-C", str(self.repo), "add", "-A")
        sh("-C", str(self.repo), "commit", "-q", "-m", "card")
        self.cfg = dict(self.cfg, brain_repo=str(self.repo))

    def log(self, *lines):
        f = self.repo / "log/2026-12.md"
        f.parent.mkdir(exist_ok=True)
        f.write_text(B.log_header("2026-12") + "\n## [2026-12-04 10:20] 增量 | 测试\n" + "".join(f"- {l}\n" for l in lines), encoding="utf-8")

    def errors(self):
        return "\n".join(B.validate(self.cfg)["errors"])

    def test_log_required_and_markers_on_new_lines_only(self):
        card = self.repo / "projects/jy/card.md"
        card.write_text(card.read_text(encoding="utf-8") + "- 【陈述】新加一条\n", encoding="utf-8")
        e = self.errors()
        self.assertIn("追加本轮日志", e)
        self.assertIn("【陈述】：要写清是谁说的", e)
        self.assertNotIn("判断·Agent", e)                                    # 旧行不拦
        card.write_text(card.read_text(encoding="utf-8").replace("【陈述】新加", "【陈述·张三】新加"), encoding="utf-8")
        self.log("改动：projects/jy/card.md")
        self.assertTrue(B.validate(self.cfg)["ok"], self.errors())

    def test_churn_and_delete_need_declaration(self):
        card = self.repo / "projects/jy/card.md"
        text = card.read_text(encoding="utf-8")
        card.write_text("\n".join(l for l in text.splitlines() if "条目 1" not in l and "条目 2" not in l) + "\n", encoding="utf-8")
        self.log("改动：projects/jy/card.md")
        self.assertIn("超过三成", self.errors())
        self.log("改动：projects/jy/card.md", "大改：projects/jy/card.md（合并重复条目）")
        self.assertTrue(B.validate(self.cfg)["ok"], self.errors())
        card.unlink()
        self.log("改动：无")
        self.assertIn("删除：projects/jy/card.md", self.errors())
        self.log("删除：projects/jy/card.md（并入别的卡）")
        self.assertTrue(B.validate(self.cfg)["ok"], self.errors())

    def test_card_state_change_needs_index(self):
        card = self.repo / "projects/jy/card.md"
        card.write_text(card.read_text(encoding="utf-8").replace("- 【事实】进行中", "- 【事实】驻场定在下周"), encoding="utf-8")
        self.log("改动：projects/jy/card.md")
        self.assertIn("index.md 没动", self.errors())
        (self.repo / "index.md").write_text("---\nid: index\ntype: index\nvisibility: team\nas_of: 2026-12-04T10:20+08:00\n---\n\n# index\n",
                                            encoding="utf-8")
        self.log("改动：projects/jy/card.md、index.md")
        self.assertNotIn("index.md 没动", self.errors())

    def test_card_change_outside_state_sections_ok(self):
        card = self.repo / "projects/jy/card.md"
        card.write_text(card.read_text(encoding="utf-8") + "\n## 风险\n- 【事实】新风险\n", encoding="utf-8")
        self.log("改动：projects/jy/card.md")
        self.assertNotIn("index.md 没动", self.errors())

    def test_now_size_limit(self):
        now = self.repo / "now.md"
        now.write_text(now.read_text(encoding="utf-8") + "字" * (G.NOW_MAX + 10) + "\n", encoding="utf-8")
        self.log("改动：now.md")
        self.assertIn("超过上限", self.errors())

    def test_ledgers_voice_and_lost_evidence(self):
        card = self.repo / "projects/jy/card.md"
        card.write_text(card.read_text(encoding="utf-8") + "- 【陈述·张三】已排三次 ← ev:claude/abcdefgh\n", encoding="utf-8")
        ref = {"ev": "ev:claude/abcdefgh", "source": "claude", "kind": "session", "note": "x", "visibility": "private"}
        (self.repo / "evidence/refs.jsonl").write_text(json.dumps(ref) + "\n", encoding="utf-8")
        sh("-C", str(self.repo), "add", "-A")
        sh("-C", str(self.repo), "commit", "-q", "-m", "seed")
        card.write_text(card.read_text(encoding="utf-8").replace("- 【陈述·张三】已排三次 ← ev:claude/abcdefgh\n", "- 【事实】客户要报告 ← ev:voice/2026-12-28/1432-abcd1234\n"), encoding="utf-8")
        (self.repo / "me").mkdir(exist_ok=True)
        (self.repo / K.COMMITMENTS).write_text(json.dumps({"id": "c-1", "owner": "Dean", "what": "x", "status": "open",
                                                           "evidence": ["ev:claude/zzzzzzzz"], "updated": "2026-12-28"}) + "\n", encoding="utf-8")
        self.log("改动：projects/jy/card.md、me/commitments.jsonl")
        e = self.errors()
        self.assertIn("依据只有录音", e)
        self.assertIn("删掉了引用 ev:claude/abcdefgh", e)
        self.assertIn("me/commitments.jsonl：引用没有登记", e)
        (self.repo / "projects/jy/timeline.md").write_text("---\nid: tl-jy\ntype: timeline\nvisibility: private\nas_of: 2026-12-28T10:00+08:00\n---\n\n"
                                                           "- 【陈述·张三】已排三次 ← ev:claude/abcdefgh（12-28 被取代）\n", encoding="utf-8")
        self.assertNotIn("删掉了引用", self.errors())
        voice = {"ev": "ev:voice/2026-12-28/1432-abcd1234", "source": "voice", "kind": "录音", "note": "x", "visibility": "private"}
        for ts, bad in (("1432-abcd1234 14:32", True), ("2026-12-28 14:32", False)):
            (self.repo / "evidence/refs.jsonl").write_text(json.dumps(ref) + "\n" + json.dumps({**voice, "ts": ts}) + "\n", encoding="utf-8")
            self.assertEqual("录音引用的 ts" in self.errors(), bad)

    def test_auto_parts_need_no_log(self):
        (self.repo / "me").mkdir(exist_ok=True)
        ref = {"ev": "ev:claude/abcdefgh", "source": "claude", "kind": "session", "note": "x", "visibility": "private"}
        (self.repo / "evidence/refs.jsonl").write_text(json.dumps(ref) + "\n", encoding="utf-8")
        (self.repo / K.COMMITMENTS).write_text(json.dumps({"id": "c-1", "owner": "Dean", "what": "发报告", "status": "open", "due": "2026-12-01",
                                                           "evidence": ["ev:claude/abcdefgh"], "updated": "2026-12-28"}, ensure_ascii=False) + "\n", encoding="utf-8")
        sh("-C", str(self.repo), "add", "-A")
        sh("-C", str(self.repo), "commit", "-q", "-m", "seed")
        self.assertEqual(B.refresh_auto(self.cfg), {"now": True, "today": True})
        self.assertTrue(B.validate(self.cfg)["ok"], self.errors())                                # 只有脚本生成的部分变了，不要日志

    def test_mechanical_journal_writes_log(self):
        B.prepare(self.cfg, "2026-12-03")
        B.mechanical_journal(self.cfg, "2026-12-03", "测试")
        self.assertTrue(list((self.repo / "log").glob("*.md")))
        self.assertTrue(B.validate(self.cfg)["ok"], self.errors())


class TestLedger(unittest.TestCase):
    TODAY = Date(2026, 12, 28)

    def rows(self, *rs):
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rs)

    def c(self, i="c-1", **kw):
        return {"id": i, "owner": "Dean", "to": "张三", "what": "发报告", "status": "open", "evidence": ["ev:claude/abcdefgh"],
                "updated": "2026-12-28", **kw}

    def test_commitments(self):
        self.assertEqual(K.commitment_problems(self.rows(self.c(due="2026-12-30"))), [])
        e = "\n".join(K.commitment_problems(self.rows(self.c(due="下周三"), self.c(), self.c("c-2", status="done")), self.rows(self.c("c-9"))))
        for w in ("due 写成", "重复", "closed_by", "少了 c-9"):
            self.assertIn(w, e)

    def test_state_one_current_value_and_history_kept(self):
        a = {"key": "jy/阶段", "value": "驻场", "valid_from": "2026-12-07", "evidence": ["ev:claude/abcdefgh"]}
        b = {**a, "value": "验收", "valid_from": "2026-12-20"}
        self.assertIn("两条现行值", "".join(K.state_problems(self.rows(a, b), self.rows(a), {"jy"})))
        closed = {**a, "valid_to": "2026-12-20", "superseded_by": "ev:claude/abcdefgh"}
        self.assertEqual(K.state_problems(self.rows(closed, b), self.rows(a), {"jy"}), [])
        self.assertIn("改写或删掉", "".join(K.state_problems(self.rows(b), self.rows(a), {"jy"})))
        self.assertIn("没有项目", "".join(K.state_problems(self.rows(a), None, {"other"})))

    def test_no_upgrade_without_new_evidence(self):
        old = "- 【陈述·张三 12-01】排产员已独立排产三次 ← ev:feishu/im/om_1\n"
        self.assertTrue(K.upgrade_problems(old, "- 【事实】排产员已独立排产三次 ← ev:feishu/im/om_1\n"))
        self.assertEqual(K.upgrade_problems(old, "- 【事实】排产员已独立排产三次 ← ev:feishu/im/om_2\n"), [])

    def test_past_plans(self):
        self.assertEqual(K.past_plans("- XX：确认账号并签合同（12-09 前）", self.TODAY), [Date(2026, 12, 9)])
        self.assertEqual(K.past_plans("- 找李四，复查：12-05。", self.TODAY), [Date(2026, 12, 5)])
        self.assertEqual(K.past_plans("- 【陈述·张三 12-01】客户满意", self.TODAY), [])        # 说话的日期不算
        self.assertEqual(K.past_plans("- 01-05 前交付", self.TODAY), [])                          # 跨年：明年 1 月还没到
        self.assertEqual(K.past_plans("- 件和计划 12-08 的数据版本", self.TODAY), [])              # "计划"后面没有"在 / 到"，说的不是期限
        self.assertTrue(K._reviewed_lately("- 12-09 前签合同（复核 12-27：没有新消息，找李四）", self.TODAY))
        self.assertFalse(K._reviewed_lately("- 12-09 前签合同（复核 12-15：没有新消息，找李四）", self.TODAY))

    def test_due_block_is_idempotent(self):
        repo = TMP / "ledger-now"
        (repo / "me").mkdir(parents=True, exist_ok=True)
        (repo / "now.md").write_text("---\nid: now\n---\n\n# now\n\n## 本周焦点\n- 甲\n", encoding="utf-8")
        self.assertFalse(K.refresh_now(repo, self.TODAY))                                          # 没台账不动
        (repo / K.COMMITMENTS).write_text(self.rows(self.c(due="2026-12-25"), self.c("c-2", due="2026-12-28"), self.c("c-3")), encoding="utf-8")
        self.assertTrue(K.refresh_now(repo, self.TODAY))
        text = (repo / "now.md").read_text(encoding="utf-8")
        self.assertIn("逾期 3 天", text)
        self.assertIn("今天到期", text)
        self.assertIn("1 条没说日期", text)
        self.assertLess(text.index("到期提醒"), text.index("本周焦点"))
        self.assertFalse(K.refresh_now(repo, self.TODAY))
        self.assertNotIn("到期提醒", K.strip_auto(text))


    def test_card_behind_journal(self):
        repo = TMP / "ledger-behind"
        for rel, text in (("projects/jy/card.md", "---\nid: p\nstatus: active\ncustomer: JY\nas_of: 2026-12-22T10:00+08:00\n---\n\n## 一句话\n甲\n"),
                          ("journal/2026/12/2026-12-25.md", "---\nid: j\n---\n- JY 排产暂停\n"),
                          ("journal/2026/12/2026-12-26.md", "---\nid: j2\n---\n- JYX 无关\n")):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text, encoding="utf-8")
        self.assertIn("12-25 的日回顾提到 JY，这张卡停在 12-22", "".join(x["why"] for x in K.stale(repo, self.TODAY)))

    def test_bookkeeping_dates_are_not_anchors(self):
        src = [G.Source([("12-07 上线", Date(2026, 12, 4))])]
        for line in ("【事实】12-07 上线（复核 12-28：没有新消息，找李四）", "【事实】12-07 上线（12-20 被取代：改期）"):
            self.assertEqual(G.anchor_problems(line, src)[0], [])
        self.assertTrue(G.anchor_problems("【事实】12-09 上线（复核 12-28：没有新消息）", src)[0])


class TestVoice(LakeBase):
    WHEN = datetime(2026, 12, 28, 14, 32, tzinfo=sbcommon.BJ)   # 周一

    def item(self, src, **kw):
        raw = {"kind": "承诺", "scope": "工作", "who": "本人", "to": "张三", "text": "把测试报告发给对方", "due": "", "due_text": "", **kw}
        return V.clean_item(raw, self.WHEN, V._bare(src), [("甲乙丙", "JY")])

    def record(self, root, day, convs, tail=""):
        """按饭耳的真实结构写一天的记录。convs: [(开始, 结束, [(时刻, 说话人, 是本人, 文字, 其他字段)])]"""
        y, m, d = day.split("-")
        at = lambda t: f"{day}T{t}:00.000+08:00"
        folder = root / y / m / d
        folder.mkdir(parents=True, exist_ok=True)
        cs = [{"id": f"{day}-{a}", "start": at(a), "end": at(b), "title": "一场对话",
               "sentences": [{"id": str(n), "start": at(t), "end": at(t), "speakerName": w, "isMe": me, "text": x, **kw}
                             for n, (t, w, me, x, kw) in enumerate(ss)]} for a, b, ss in convs]
        (folder / f"{int(m)}月{int(d)}日 饭耳记录{tail}.json").write_text(
            json.dumps({"schema_version": 2, "day": {"conversations": cs}}, ensure_ascii=False), encoding="utf-8")
        return folder

    def test_conversations_reads_only_the_record_file(self):
        root = TMP / "voice-read"
        f = self.record(root, "2026-12-28", [("14:32", "14:40", [
            ("14:32", "小王", True, "第一句", {}), ("14:32", "小王", True, "第二句", {}), ("14:33", "老李", False, "好", {"speakerInferred": True}),
            ("14:34", "老李", False, "嗯嗯嗯嗯", {"asrLoop": True})])])
        for n in ("12月28日 健康.json", "12月28日 微信消息.json", "12月28日 足迹.json"):
            (f / n).write_text("{坏的 JSON：打开了就会报错", encoding="utf-8")
        convs, bad = V.conversations(root)
        self.assertEqual(bad, [])
        self.assertEqual(convs[0]["lines"], ["[14:32] 本人：第一句 第二句", "[14:33] 老李（推测）：好"])
        self.assertEqual(V.conversations(root, "2026-12-29")[0], [])
        (f / "x 饭耳记录.json").write_text('{"schema_version": 3}', encoding="utf-8")
        self.assertIn("schema_version", V.conversations(root)[1][0])                              # 格式升级了要报出来，不能悄悄漏

    def test_jobs_and_chunks(self):
        c = lambda h, n, d=28: {"start": datetime(2026, 12, d, h, tzinfo=sbcommon.BJ), "chars": n}
        self.assertEqual([len(j) for j in V.jobs([c(9, 10), c(10, 10), c(11, 99), c(12, 10), c(9, 10, 29)], 50)], [2, 1, 1, 1])
        self.assertEqual("".join(V.chunks("字" * 70000)), "字" * 70000)

    def test_clean_item(self):
        src = "那我下周三把测试报告发给你 甲乙丙那边也要"
        self.assertEqual(self.item(src, due="2027-01-06", due_text="下周三")[0]["due"], "2027-01-06")
        bad = self.item(src, due="2026-12-31", due_text="下周三")[0]
        self.assertEqual((bad["due"], bad["due_text"]), ("", "下周三"))                              # 算错的日期不要，留说法
        self.assertEqual(self.item(src, due="2026-12-29", due_text="明天")[0]["due"], "")            # 转写里没说过"明天"
        self.assertEqual(self.item(src, text="甲乙丙的报告要补数据")[0]["text"], "JY的报告要补数据")
        self.assertEqual(self.item(src, scope="个人", kind="工作")[1], "私人")
        self.assertIn("没有上传", self.item(src, scope="个人", kind="安排", text="周五去医院复查")[0]["text"])
        long = "这是一段很长很长的原话逐字逐句地照抄下来完全没有改写过一个字"
        self.assertEqual(self.item(long, text=long)[1], "照抄")
        self.assertEqual(self.item(src, kind="闲聊")[1], "格式")

    def test_run_end_to_end(self):
        bare, clone = make_remote("lake-voice", {"config/aliases.yml": "customers:\n  JY: 甲乙丙\n"})
        src = TMP / "voice-src"
        secret = "这句私房话绝对不能离开这台电脑"
        say = lambda t: [(t, "小王", True, f"{secret} 甲乙丙周三要报告", {})]
        self.record(src, "2026-12-01", [("09:00", "09:10", say("09:00"))])
        big = [("14:32", "14:40", say("14:32")), ("16:00", "16:10", say("16:00"))]
        self.record(src, "2026-12-28", big)
        cfg = isolated_cfg("voice", voice_dir=str(src), voice_since="2026-12-28", brain_lake=str(clone))
        os.environ.pop("BRAIN_ALIASES", None)
        self.addCleanup(os.environ.pop, "BRAIN_ALIASES", None)
        shutil.rmtree(V.HOME, ignore_errors=True)
        old_now, old_chunk = V.now_bj, V.CHUNK
        self.addCleanup(setattr, V, "now_bj", old_now)
        self.addCleanup(setattr, V, "CHUNK", old_chunk)
        self.addCleanup(setattr, V.jobs, "__defaults__", V.jobs.__defaults__)
        V.jobs.__defaults__ = (40,)                                                                  # 每场单独问一次
        V.now_bj = lambda: datetime(2026, 12, 28, 16, 5, tzinfo=sbcommon.BJ)
        seen = []

        def ask(c, prompt):
            seen.append(prompt)
            if len(seen) == 2:
                raise RuntimeError("额度用完")
            return [{"at": "16:00" if "16:00" in prompt.split("<转写>")[1] else "14:32", "kind": "承诺", "scope": "工作", "who": "本人",
                     "to": "甲乙丙", "text": "交一份报告", "due": "2026-12-30", "due_text": "周三"}]
        r0 = V.run(cfg, ask=ask)
        self.assertEqual((r0["status"], r0["processed"], r0["waiting"]), ("ok", 1, 1))              # 16 点那场还没说完，先不处理
        V.now_bj = lambda: datetime(2026, 12, 28, 18, 0, tzinfo=sbcommon.BJ)
        r1 = V.run(cfg, ask=ask)
        self.assertEqual((r1["status"], r1["processed"], r1["waiting"]), ("error", 0, 1))
        r2 = V.run(cfg, ask=ask)                                                                    # 失败的那场下次补上，成功的不重跑
        self.assertEqual((r2["status"], r2["processed"], len(seen)), ("ok", 1, 3))
        self.assertEqual(V.run(cfg, ask=ask)["processed"], 0)
        self.assertEqual(list(remote_files(bare, "voice")), ["voice/days/2026-12-28.json"])       # 12-01 早于 since
        pushed = remote_text(bare, "voice/days/2026-12-28.json")
        self.assertNotIn(secret, pushed)
        self.assertNotIn("甲乙丙", pushed)
        self.assertNotIn(secret, json.dumps(r2, ensure_ascii=False) + V.LOG.read_text(encoding="utf-8"))
        day = V.load_day(clone, "2026-12-28")
        self.assertEqual((day["segments"], len(day["items"]), day["items"][0]["due"]), (2, 2, "2026-12-30"))
        # 云端那一半：编译输入只展开新的条目，每日上下文可重复生成
        first = day["items"][0]["id"]
        d = "\n".join(V.digest_section(clone, "2026-12-28", {first}))
        self.assertNotIn(first, d)
        self.assertIn(day["items"][1]["id"], d)
        self.assertIn("没有录音卡", "\n".join(V.digest_section(clone, "2026-12-27")))
        self.assertIn("还没有接入", V.digest_section(None, "2026-12-28")[0])
        repo = TMP / "voice-brain"
        repo.mkdir(exist_ok=True)
        self.assertTrue(V.render_today(repo, clone, self.WHEN))
        self.assertFalse(V.render_today(repo, clone, self.WHEN + timedelta(hours=1)))
        t = (repo / V.TODAY).read_text(encoding="utf-8")
        self.assertIn("交一份报告", t)
        self.assertIn("visibility: private", t)
        self.assertTrue(B.EV_FORMAT.match(V.ev_of("2026-12-28", day["items"][0])))
        self.assertEqual(V.find_item(clone, f"2026-12-28/{first}")[1]["id"], first)

        # App 里删掉一场：卡里跟着去掉，也不再问模型
        self.record(src, "2026-12-28", big[:1])
        n = len(seen)
        self.assertEqual((V.run(cfg, ask=ask)["days"], len(seen)), (["2026-12-28"], n))
        self.assertEqual(json.loads(remote_text(bare, "voice/days/2026-12-28.json"))["segments"], 1)

    def test_late_items_cap_and_seen(self):
        lake = TMP / "voice-late"
        (lake / V.DAYS_DIR).mkdir(parents=True)
        for d in ("2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29"):
            (lake / V.DAYS_DIR / f"{d}.json").write_text(voice_day(d, "0900-aaaa1111", "一", "1000-bbbb2222", "二"), encoding="utf-8")
        old = V.LATE_MAX
        self.addCleanup(setattr, V, "LATE_MAX", old)
        V.LATE_MAX = 2
        seen = {"2026-12-26": ["0900-aaaa1111"]}
        late = V.late_items(lake, "2026-12-28", seen)                       # 最早的先给，超过上限的留到下次
        self.assertEqual({d: [i["text"] for i in v] for d, v in late.items()}, {"2026-12-26": ["二"], "2026-12-27": ["一"]})
        seen = V.seen_after(lake, "2026-12-28", seen, late)
        self.assertEqual({d: len(v) for d, v in seen.items()}, {"2026-12-26": 2, "2026-12-27": 1, "2026-12-28": 2})
        late = V.late_items(lake, "2026-12-28", seen)
        self.assertEqual({d: [i["text"] for i in v] for d, v in late.items()}, {"2026-12-27": ["二"]})
        self.assertEqual(V.late_items(lake, "2026-12-28", V.seen_after(lake, "2026-12-28", seen, late)), {})
        self.assertEqual((V.late_items(None, "2026-12-28", {}), V.late_section({})), ({}, []))

    def test_refuses_without_alias_table(self):
        src = TMP / "voice-src2"
        src.mkdir(exist_ok=True)
        _, clone = make_remote("lake-voice2", {"README.md": "x\n"})
        old = os.environ.pop("BRAIN_ALIASES", None)
        self.addCleanup(lambda: old and os.environ.update(BRAIN_ALIASES=old))
        r = V.run(isolated_cfg("voice2", voice_dir=str(src), brain_lake=str(clone), brain_repo=""), ask=lambda c, p: [])
        self.assertIn("对照表", r["error"])


class TestPublish(unittest.TestCase):
    def make(self, root: Path, extra: dict | None = None) -> Path:
        brain = root / "brain"
        files = {
            ".brain/audiences.yml": ("audiences:\n  fde:\n    repo: brain-team\n    readers: []\n    include:\n"
                                     "      - { visibility: team }\n      - { visibility: \"project:*\", tag: fde }\n"),
            ".brain/redact.yml": "publish_rewrite:\n  drop_files: ['me/people.md', 'now.md']\n",
            "index.md": "---\nid: index\ntype: index\nvisibility: team\nas_of: 2026-12-04T10:00+08:00\n---\n\n# index\n",
            "now.md": "---\nid: now\ntype: now\nvisibility: private\nas_of: 2026-12-04T10:00+08:00\n---\n\n私密现状\n",
            "me/people.md": "---\nid: p\ntype: profile\nvisibility: team\nas_of: 2026-12-04T10:00+08:00\n---\n\n人物\n",
            "projects/x/card.md": ("---\nid: px\ntype: project-card\nvisibility: project:x\ntags: [fde]\n"
                                   "as_of: 2026-12-04T10:00+08:00\nsources:\n  - ev:feishu/im/om_1\n  - ev:granola/not_1\n"
                                   "reviewed: false\n---\n\n- 【事实】上线了 ← ev:feishu/im/om_1、ev:granola/not_1\n"
                                   "<!-- private -->\n## 商务\n预算 20 万\n<!-- /private -->\n- 结尾\n"),
            "projects/y/card.md": "---\nid: py\ntype: project-card\nvisibility: project:y\nas_of: 2026-12-04\n---\n\n非 FDE\n",
            "projects/z/card.md": ("---\nid: pz\ntype: project-card\nvisibility: project:z\ntags: [fde]\nshare: false\n"
                                   "as_of: 2026-12-04\n---\n\n不想对外\n"),
            "evidence/refs.jsonl": json.dumps({"ev": "ev:feishu/im/om_1", "url": "https://feishu.example/om_1"}) + "\n",
            **(extra or {}),
        }
        for rel, text in files.items():
            p = brain / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return brain

    def test_publish_prunes_links_to_unpublished(self):
        root = TMP / "pub-prune"
        idx = ("---\nid: index\ntype: index\nvisibility: team\nas_of: 2026-12-04T10:00+08:00\n---\n\n# index\n\n"
               "| ID | 卡片 |\n|---|---|\n| `x` | [card](projects/x/card.md) |\n| `y` | [card](projects/y/card.md) |\n\n"
               "- 现在在做什么：`now.md`\n- 某个项目：`projects/<id>/card.md`；决策 `decisions.md`\n"
               "- 人和术语：`me/people.md`（只在私库）、`me/glossary.md`\n- 每天发生了什么：`journal/`\n"
               "看 [现状](now.md) 和 `projects/x/card.md`。\n")
        brain = self.make(root, {"index.md": idx,
                                 "journal/2026/12/2026-12-04.md": "---\nid: j\ntype: journal\nvisibility: private\n---\n\n日记\n",
                                 "me/glossary.md": "---\nid: g\ntype: profile\nvisibility: team\nas_of: 2026-12-04\n---\n\n术语\n"})
        out = root / "team"
        res = P.publish(brain, out, "fde", None, "abc", check=False)
        self.assertEqual(res["status"], "ok", res)
        text = (out / "index.md").read_text(encoding="utf-8")
        self.assertNotIn("now.md`", text)
        self.assertNotIn("journal/", text)
        self.assertNotIn("projects/y/card.md", text)          # 没发布的项目，表格整行删掉
        self.assertIn("projects/x/card.md", text)
        self.assertIn("`projects/<id>/card.md`；决策 `decisions.md`", text)   # 占位符、相对写法不动
        self.assertIn("`me/people.md`（只在私库）、`me/glossary.md`", text)     # 已注明的不重复标
        self.assertIn("看 现状 和 `projects/x/card.md`。", text)               # 普通段落：链接改成纯文字
        self.assertIn("index.md", res["pruned"])

    def test_publish_filters_rewrites_and_is_idempotent(self):
        root = TMP / "pub1"
        brain = self.make(root)
        aliases = root / "aliases.yml"
        aliases.write_text("customers:\n  JY: 甲乙丙\nroles:\n  JY:\n    排产员: 小明同学\n", encoding="utf-8")
        out = root / "team"
        (out / ".github").mkdir(parents=True)
        (out / ".github" / "keep.yml").write_text("x", encoding="utf-8")
        res = P.publish(brain, out, "fde", aliases, "abc", check=False)
        self.assertEqual((res["status"], res["changed"]), ("ok", True))
        self.assertTrue((out / "index.md").exists())
        self.assertFalse((out / "now.md").exists())
        self.assertFalse((out / "me/people.md").exists())
        self.assertFalse((out / "projects/y/card.md").exists())   # 没有 fde 标签
        self.assertFalse((out / "projects/z/card.md").exists())   # share: false
        card = (out / "projects/x/card.md").read_text(encoding="utf-8")
        self.assertIn("[ev:feishu/im/om_1](https://feishu.example/om_1)", card)
        self.assertIn(P.INTERNAL_MARK, card)
        self.assertNotIn("ev:granola", card)
        self.assertNotIn("预算", card)
        self.assertNotIn("reviewed:", card)
        self.assertIn("published:", card)
        self.assertIn("| JY | 甲乙丙 |", (out / "entities/代号对照.md").read_text(encoding="utf-8"))
        self.assertTrue((out / "AGENTS.md").exists() and (out / "MANIFEST.json").exists())
        self.assertTrue((out / ".github" / "keep.yml").exists())   # 派生仓库自己的 workflow 不动
        res2 = P.publish(brain, out, "fde", aliases, "def", check=False)
        self.assertFalse(res2["changed"])
        # 只改一个文件再发布：其他文件原样保留（published 时间戳不刷新），changed_files 只列改了的
        idx_before = (out / "index.md").read_text(encoding="utf-8")
        src = brain / "projects/x/card.md"
        src.write_text(src.read_text(encoding="utf-8") + "\n- 【事实】新进展 ← ev:feishu/im/om_1\n", encoding="utf-8")
        orig_stamp = P.now_bj
        P.now_bj = lambda: orig_stamp() + B.timedelta(minutes=7)   # 换一个生成时间，确认没改的文件不跟着刷新
        try:
            res3 = P.publish(brain, out, "fde", aliases, "ghi", check=False)
        finally:
            P.now_bj = orig_stamp
        self.assertTrue(res3["changed"])
        self.assertEqual(res3["changed_files"], ["projects/x/card.md"])
        self.assertEqual((out / "index.md").read_text(encoding="utf-8"), idx_before)
        self.assertIn("新进展", (out / "projects/x/card.md").read_text(encoding="utf-8"))

    def test_publish_refuses_on_leak(self):
        root = TMP / "pub2"
        brain = self.make(root, {"playbooks/a.md": ("---\nid: a\ntype: playbook\nvisibility: team\nas_of: 2026-12-04\n---\n\n"
                                                    "token: abcdefghijklmnop\n")})
        out = root / "team"
        res = P.publish(brain, out, "fde", None, "abc", check=False)
        self.assertEqual(res["status"], "error")
        self.assertIn("playbooks/a.md", res["leaks"])
        self.assertFalse(out.exists())


import mirror as M  # noqa: E402


def g(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, encoding="utf-8")


class TestMirror(unittest.TestCase):
    """本机只读镜像：跟随远端、inbox 笔记停笔后推送、其他改动备份后覆盖、推送失败不丢笔记。"""

    @classmethod
    def setUpClass(cls):
        os.environ.update(GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.com")

    def setUp(self):
        root = Path(tempfile.mkdtemp(dir=TMP, prefix="mirror-"))
        self.origin = root / "origin.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(self.origin)], check=True, capture_output=True)
        self.work = root / "work"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)
        (self.work / "now.md").write_text("v1\n", encoding="utf-8")
        (self.work / "inbox" / "manual").mkdir(parents=True)
        (self.work / "inbox" / "manual" / ".gitkeep").write_text("", encoding="utf-8")
        g(self.work, "add", "-A")
        g(self.work, "commit", "-qm", "init")
        g(self.work, "push", "-q", "origin", "HEAD:main")
        self.mdir = root / "mirror"
        self.m = {"name": "t", "dir": str(self.mdir), "remote": str(self.origin), "branch": "main", "interval_min": 10,
                  "inbox": "inbox/manual", "proxy": ""}

    def upstream(self, text):
        g(self.work, "pull", "-q", "origin", "main")
        (self.work / "now.md").write_text(text, encoding="utf-8")
        g(self.work, "commit", "-qam", "up")
        g(self.work, "push", "-q", "origin", "HEAD:main")

    def test_follow_remote_and_back_up_local_edits(self):
        r = M.sync(self.m)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual((self.mdir / "now.md").read_text(encoding="utf-8"), "v1\n")
        self.assertIn(".obsidian/", (self.mdir / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
        self.assertTrue((self.mdir / M.STATUS_FILE).exists())
        self.upstream("v2\n")
        (self.mdir / "now.md").write_text("我在镜像里改的\n", encoding="utf-8")
        r = M.sync(self.m)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual((self.mdir / "now.md").read_text(encoding="utf-8"), "v2\n")
        self.assertEqual(r["backed_up"], ["now.md"])
        backups = list((M.SB_HOME / "mirror-overwritten").rglob("now.md"))
        self.assertTrue(any(b.read_text(encoding="utf-8") == "我在镜像里改的\n" for b in backups))
        self.assertEqual(g(self.mdir, "status", "--porcelain").stdout.strip(), "")   # 状态文件和 .obsidian 都被排除

    def test_inbox_note_pushed_after_settling(self):
        M.sync(self.m)
        inbox = self.mdir / "inbox" / "manual"
        old, fresh = inbox / "想法.md", inbox / "草稿.md"
        old.write_text("周五去果如前要带的东西\n", encoding="utf-8")
        t = time.time() - 600
        os.utime(old, (t, t))
        fresh.write_text("还没写完\n", encoding="utf-8")
        self.upstream("v2\n")   # 远端同时有新提交
        r = M.sync(self.m)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["pushed"], ["想法.md"])
        self.assertEqual(r["held"], ["草稿.md"])
        self.assertTrue(fresh.exists())
        self.assertEqual((self.mdir / "now.md").read_text(encoding="utf-8"), "v2\n")
        g(self.work, "pull", "-q", "origin", "main")
        self.assertEqual((self.work / "inbox" / "manual" / "想法.md").read_text(encoding="utf-8"), "周五去果如前要带的东西\n")
        self.assertFalse((self.work / "inbox" / "manual" / "草稿.md").exists())
        n = g(self.origin, "rev-list", "--count", "main").stdout.strip()
        r = M.sync(self.m)   # 再同步一次：已推过的不重复提交
        self.assertEqual(r["pushed"], [])
        self.assertEqual(g(self.origin, "rev-list", "--count", "main").stdout.strip(), n)

    def test_push_failure_keeps_note(self):
        M.sync(self.m)
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        note = self.mdir / "inbox" / "manual" / "笔记.md"
        note.write_text("要推的\n", encoding="utf-8")
        t = time.time() - 600
        os.utime(note, (t, t))
        r = M.sync(self.m)
        self.assertEqual(r["status"], "error")
        self.assertTrue(note.exists())
        self.assertEqual(g(self.mdir, "rev-parse", "HEAD").stdout, g(self.mdir, "rev-parse", "origin/main").stdout)
        hook.unlink()
        r = M.sync(self.m)
        self.assertEqual(r["pushed"], ["笔记.md"], r)

    def test_config_round_trip(self):
        M.save_mirror(self.m)
        self.assertEqual(M.find_mirror("t")["dir"], self.m["dir"])   # save_config 只留已知键，mirrors 必须在里面
        sbcommon.save_config(sbcommon.load_config())
        self.assertEqual(M.find_mirror("t")["remote"], self.m["remote"])

    def test_obsidian_setup(self):
        M.sync(self.m)
        cfgdir = Path(tempfile.mkdtemp(dir=TMP, prefix="obs-"))
        (cfgdir / "obsidian.json").write_text(json.dumps({"vaults": {"a": {"path": "C:/other", "ts": 1}}}), encoding="utf-8")
        orig = (M.obsidian_config_dir, M.obsidian_running)
        M.obsidian_config_dir, M.obsidian_running = (lambda: cfgdir), (lambda: False)
        try:
            self.assertIn("已登记", M.setup_obsidian(self.mdir, "inbox/manual"))
            self.assertIn("已经有", M.setup_obsidian(self.mdir, "inbox/manual"))
            M.obsidian_running = lambda: True
            (cfgdir / "obsidian.json").write_text(json.dumps({"vaults": {}}), encoding="utf-8")
            self.assertIn("正开着", M.setup_obsidian(self.mdir, "inbox/manual"))
        finally:
            M.obsidian_config_dir, M.obsidian_running = orig
        app = json.loads((self.mdir / ".obsidian" / "app.json").read_text(encoding="utf-8"))
        self.assertEqual(app["newFileFolderPath"], "inbox/manual")


if __name__ == "__main__":
    unittest.main()

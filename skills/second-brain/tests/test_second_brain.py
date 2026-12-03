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
import unittest
import zipfile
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
             "cards_since": "2026-12-01", "owner": "tester"}), encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main()

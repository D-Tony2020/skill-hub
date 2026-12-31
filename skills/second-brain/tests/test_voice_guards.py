import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import brain as B
import ledger as K
import voice as V

DAY = "2026-12-28"


class VoiceGuards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lake = self.root / "lake"
        self.repo = self.root / "brain"
        (self.repo / "me").mkdir(parents=True)
        (self.lake / V.DAYS_DIR).mkdir(parents=True)

    def card(self, iid, who="本人", day=DAY, **extra):
        item = dict(id=iid, who=who, time="12:00", kind="承诺", text="提交测试报告", due=DAY, **extra)
        path = self.lake / V.DAYS_DIR / (day + ".json")
        path.write_bytes(V.day_bytes(dict(format=V.DAY_FORMAT, date=day, items=[item], segments=1)))
        return V.ev_of(day, item)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                       cwd=self.lake, check=True, stdout=subprocess.PIPE)

    def test_history(self):
        self.assertIsNone(V.find_item(self.lake, DAY+"/a"))
        self.git("init", "-q")
        for iid in "abc":
            self.card(iid)
            self.git("add", ".")
            self.git("commit", "-m", iid)
        with patch.object(V.subprocess, "run", wraps=subprocess.run) as run:
            for iid in "ab":
                self.assertEqual(V.find_item(self.lake, DAY+"/"+iid)[1]["id"], iid)
            self.assertEqual(sum("log" in c.args[0] for c in run.call_args_list), 1)
            self.assertLessEqual(run.call_count, 4)
        out = self.root / "copy/voice/archive"
        for _ in range(2):
            self.assertEqual(V.main(["archive-backfill", "--lake", str(self.lake), "--out", str(out)]), 0)
        items = json.loads((out / (DAY+".json")).read_text())["items"]
        self.assertEqual([i["id"] for i in items], ["a", "b"])
        self.assertEqual(V.find_item(self.root/"copy", DAY+"/a")[1]["replaced_by"], ["b"])
        self.assertFalse((self.lake/"voice/archive").exists())

    def row(self, ev, iid="c-20261228-01"):
        return dict(id=iid, owner="小禾", what="交报告", due=DAY, evidence=[ev], updated=DAY, status="open")

    def test_owner(self):
        ev = self.card("aa", "不明")
        row = self.row(ev)
        path = self.repo / K.COMMITMENTS
        original = json.dumps(row)+"\n"
        path.write_text(original)
        (self.repo/"now.md").write_text("# 当前\n")
        now = V.datetime.fromisoformat(DAY+"T12:00:00+08:00")
        cfg = {"owner": "小禾"}
        with patch.object(B.L, "ACTIVE", self.lake), patch.object(B, "brain_repo", return_value=self.repo), \
                patch.object(B, "now_bj", return_value=now):
            B.refresh_auto(cfg)
            for rel in ("now.md", V.TODAY):
                self.assertNotIn("交报告", (self.repo/rel).read_text())
            self.assertNotIn("交报告", str(K.digest_section(self.repo, now.date(), "new", cfg=cfg)))
            self.assertFalse(K.probes(self.repo, now.date(), cfg=cfg))
            self.assertEqual(path.read_text(), original)
            mixed = self.row(ev, "mixed")
            mixed["evidence"].append("ev:feishu/abc")
            path.write_text(original+json.dumps(self.row(ev, "new"))+"\n"+json.dumps(mixed))
            with patch.object(B, "_head_text", return_value=original):
                self.assertEqual(B.fix_voice_owners(self.repo, cfg), 1)
            self.assertEqual([r["owner"] for r in K.load(self.repo, K.COMMITMENTS)], ["小禾", "不明", "小禾"])
            self.assertIn("交报告", str(K.probes(self.repo, now.date(), cfg=cfg)))

    def test_unclaimed(self):
        now = V.datetime.fromisoformat(DAY+"T12:00:00+08:00")
        ev = self.card("a", "不明", "2026-12-15")
        self.card("b", "不明", "2026-12-14")
        self.card("c", "小枝")
        def section(cfg):
            V.render_today(self.repo, self.lake, now, cfg=cfg)
            text = (self.repo/V.TODAY).read_text()
            return text.split("## 待认领的承诺")[-1].split("## ")[0]
        pending = section({})
        self.assertIn(ev, pending)
        self.assertEqual(pending.count("ev:"), 1)
        self.assertNotIn("12-28", pending)
        self.assertNotIn(ev, section({"voice_unclaimed": False}))
        self.card("a", "本人", "2026-12-15")
        self.assertNotIn(ev, section({}))
        self.assertFalse((self.repo/K.COMMITMENTS).exists())

    def test_finish(self):
        (self.repo/".brain").mkdir()
        B.git(self.repo, "init", "-q")
        cfg = dict(B.load_config(), brain_repo=str(self.repo), owner="小禾")
        runs = self.root/"runs"
        (runs/DAY).mkdir(parents=True)
        (runs/DAY/"manifest.json").write_text('{"mode":"new"}')
        self.card("old", day="2026-12-27")
        a = self.card("a")
        b = self.card("b", day="2026-12-29")
        c = self.card("c", day="2026-12-30", to="小枝")
        self.card("d", "不明", day="2026-12-31")
        path = self.repo/K.COMMITMENTS
        path.write_text(json.dumps(self.row("ev:granola/example")))
        refs = self.repo/"evidence/refs.jsonl"
        refs.parent.mkdir()
        refs.write_text(json.dumps(dict(ev="ev:granola/example", source="granola", kind="会议",
                                        note="", visibility="private")))
        with patch.object(B.L, "ACTIVE", self.lake), patch.object(B, "RUNS", runs):
            B.git(self.repo, "add", ".")
            B.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "init")
            result = B.cloud_finish(cfg, DAY, push=False)
            self.assertEqual(result["status"], "ok", result)
            rows = K.load(self.repo, K.COMMITMENTS)
            self.assertEqual(len(rows), 3)
            self.assertEqual(len({r["id"] for r in rows}), 3)
            self.assertEqual(rows[1]["evidence"], [a, b])
            self.assertEqual(rows[2]["evidence"], [c])
            self.assertEqual([r["ev"] for r in K.load(self.repo, "evidence/refs.jsonl")][1:], [a,b,c])
            again = B.cloud_finish(cfg, DAY, push=False)
            self.assertFalse(again["brain"]["committed"], again)

    def test_switches_and_failure(self):
        cfg = {"voice_fix_owner": False, "voice_fill": False}
        with patch.object(B, "brain_repo", return_value=self.repo), patch.object(B.L, "ACTIVE", self.lake):
            self.card("a")
            B.voice_guards(cfg, DAY)
            self.assertFalse((self.repo/K.COMMITMENTS).exists())
            with patch.object(V, "load_day", side_effect=RuntimeError):
                self.assertIn("voice_fill", B.voice_guards({"owner":"小禾"}, DAY)["warnings"])

    def test_write_failure_restores_files(self):
        cfg = {"owner": "小禾"}
        self.card("a")
        with patch.object(B, "brain_repo", return_value=self.repo), patch.object(B.L, "ACTIVE", self.lake), \
                patch.object(B, "append_log", side_effect=OSError):
            self.assertIn("warnings", B.voice_guards(cfg, DAY))
        self.assertFalse((self.repo/K.COMMITMENTS).exists())
        self.assertFalse((self.repo/"evidence/refs.jsonl").exists())

    def test_shallow_and_legacy(self):
        self.git("init", "-q")
        self.card("a")
        self.git("add", ".")
        self.git("commit", "-m", "a")
        self.card("b")
        self.git("commit", "-am", "b")
        shallow = self.root/"shallow"
        self.git("clone", "-q", "--depth=1", self.lake.as_uri(), str(shallow))
        self.assertIsNone(V.find_item(shallow, DAY+"/a"))
        self.assertIsNone(V.find_item(self.lake, DAY+"/a", {"voice_history": False}))
        path = shallow/V.DAYS_DIR/(DAY+".json")
        path.write_text(json.dumps({"items":[{"id":"a", "kind":"承诺", "text":"旧记录"}]}))
        self.assertEqual(V.find_item(shallow, DAY+"/a")[1]["text"], "旧记录")
        now = V.datetime.fromisoformat(DAY+"T12:00:00+08:00")
        V.render_today(self.repo, shallow, now)
        self.assertIn("旧记录", (self.repo/V.TODAY).read_text())

    def test_finish_corrects_before_validate(self):
        (self.repo/".brain").mkdir()
        B.git(self.repo, "init", "-q")
        cfg = dict(B.load_config(), brain_repo=str(self.repo), owner="小禾")
        runs = self.root/"runs"
        (runs/DAY).mkdir(parents=True)
        (runs/DAY/"manifest.json").write_text('{"mode":"new"}')
        ev = self.card("aa", "小枝")
        path = self.repo/K.COMMITMENTS
        path.write_text(json.dumps(self.row(ev)))
        refs = self.repo/"evidence/refs.jsonl"
        refs.parent.mkdir()
        refs.write_text(json.dumps(dict(ev=ev, ts=DAY+" 12:00", source="voice", kind="录音",
                                        note="", visibility="private")))
        with patch.object(B.L, "ACTIVE", self.lake), patch.object(B, "RUNS", runs):
            self.assertTrue(V.reminder_rows([self.row(ev)], self.lake, dict(cfg, voice_due=False)))
            with patch.object(B, "validate", wraps=B.validate) as validate:
                result = B.cloud_finish(cfg, DAY, push=False)
                self.assertTrue(validate.called)
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["voice"]["owners_fixed"], 1)
            self.assertEqual(K.load(self.repo, K.COMMITMENTS)[0]["owner"], "小枝")

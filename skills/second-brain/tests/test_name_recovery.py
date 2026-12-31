"""名单恢复使用本地录音替身，比较真正交给 outbox 的字节。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
DAY = "2026-12-29"
CARD = f"voice/days/{DAY}.json"
ARCHIVE = f"voice/archive/{DAY}.json"


class NameRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global V
        import voice as V

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.file = root / "unregistered.json"
        self.cfg = dict(voice_dir=str(root), voice_names="both")
        self.sent = {}
        self.flush = Mock(return_value={})
        self.write_record()
        for p in (patch.multiple(V, SB_HOME=root, HOME=root, STATE_FILE=root/"state.json",
                                 LOG=root/"log", aliases_file=lambda _:True, load_aliases=lambda _:[],
                                 now_bj=lambda: V._t("2026-12-31T12:00:00+08:00")),
                  patch.multiple(V.L, lake_clone=lambda _:root, flush=self.flush,
                                 outbox_put=lambda path,data:self.sent.update({path:data}))):
            p.start()
            self.addCleanup(p.stop)

    def write_record(self, empty=False):
        t = DAY+"T09:00:00+08:00"
        s = dict(id="s", start=t, text="明天安排发出样品", isMe=True, speakerInferred=False)
        c = dict(id="a", start=t, end=t, sentences=[s])
        data = dict(schema_version=2, day=dict(conversations=[] if empty else [c]))
        (self.root/"饭耳记录.json").write_bytes(V.day_bytes(data))

    def prime(self):
        raw = dict(kind="承诺", scope="工作", who="本人", actor="本人", mode="直接答应",
                   fragment="明天安排发出样品", at="09:00", text="给白帆岭寄样，客户青杉织坊，星芦色样品",
                   to="白帆岭", names=[dict(name="白帆岭",industry="电子"),dict(name="星芦",industry="印刷")])
        self.assertEqual(V.run(self.cfg,ask=lambda *_:[raw])["calls"],1)
        self.assertNotIn("白帆岭",self.sent[CARD].decode())
        self.assertIn("印刷（待登记代号）色",self.sent[CARD].decode())
        self.assertIn("青杉织坊",V.load_names()["pending"])
        return self.sent.pop(CARD)

    def replay(self):
        st = V.load_state()
        st["unpushed"] = [DAY]
        V.save_state(st)
        self.sent.clear()
        result = V.run(self.cfg,ask=self.fail)
        self.assertEqual((result["status"],result["calls"]),("ok",0))
        return self.sent[CARD]

    def test_missing_or_empty(self):
        expected = self.prime()
        for content in (None,b"",b"{}",b'{"pending":{},"ignored":[]}'):
            with self.subTest(content=content):
                if content is None:
                    self.file.unlink(missing_ok=True)
                else:
                    self.file.write_bytes(content)
                self.assertEqual(self.replay(),expected)
                self.assertEqual(V.load_names()["pending"],{"白帆岭":"电子","青杉织坊":"客户","星芦":"印刷"})

    def test_cached_industries(self):
        self.prime()
        cell = next(iter(V.load_state()["sentences"].values()))
        item = cell["entries"][0]["item"]
        self.assertEqual(dict(V.reported_names(item)),{"白帆岭":"电子","青杉织坊":"客户","星芦":"印刷"})

    def test_ignore_survives_immediate_loss(self):
        self.prime()
        with patch.object(V,"emit"):
            self.assertEqual(V.main(["names","--not-customer","白帆岭"]),0)
        self.file.unlink()
        self.assertIn("白帆岭", self.replay().decode())
        self.assertNotIn("白帆岭",V.load_names()["pending"])
        self.assertIn("白帆岭",V.load_names()["ignored"])

    def test_archive(self):
        self.prime()
        self.write_record(empty=True)
        self.replay()
        st = V.load_state()
        archived = next(iter(st["archive"][DAY].values()))
        archived["text"] = "给白帆岭寄样"
        V.save_state(st)
        self.file.unlink()
        self.replay()
        self.assertIn("电子（待登记代号）",self.sent[ARCHIVE].decode())
        self.assertNotIn("白帆岭", self.sent[ARCHIVE].decode())
        self.file.unlink(missing_ok=True)
        with patch.object(V,"_history",return_value={DAY:{"old":dict(id="old",text="给白帆岭寄样")}}):
            out = self.root/"archive"
            V.archive_backfill(self.root,out)
            self.assertIn("电子（待登记代号）",(out/(DAY+".json")).read_text())

    def test_corrupt_blocks_outbox(self):
        self.prime()
        self.flush.reset_mock()
        state = V.STATE_FILE.read_bytes()
        for bad in (b"{", b"\xff", b'{"pending":[]}', b'{"pending":{"abc":5},"ignored":[]}',b"null"):
            with self.subTest(bad=bad):
                self.file.write_bytes(bad)
                res = V.run(self.cfg,ask=self.fail)
                self.assertEqual(res["status"],"error")
                self.assertIn("unregistered.json",res["error"])
                self.flush.assert_not_called()
                self.assertFalse(self.sent)
                self.assertEqual(V.STATE_FILE.read_bytes(),state)
                self.assertEqual(self.file.read_bytes(),bad)

    def test_prior_version_lost_before_upgrade(self):
        expected = self.prime()
        state = V.load_state()
        # 0.8.2 仅记录模型点名的两字简称，行业和长名只在旧名单。
        for k in ("ignored","names_pending"):
            state.pop(k,None)
        entry = next(iter(state["sentences"].values()))["entries"][0]
        entry["item"]["names"] = ["星芦"]
        V.save_state(state)
        self.file.unlink()
        self.assertEqual(self.replay(),expected)
        self.assertEqual(self.replay(),expected)

    def test_item_cache_alone(self):
        expected = self.prime()
        state = V.load_state()
        state.pop("names_pending",None)
        V.save_state(state)
        self.file.unlink()
        self.assertEqual(self.replay(),expected)

    def test_read_error_then_retry(self):
        expected = self.prime()
        self.file.unlink()
        self.file.mkdir()
        self.flush.reset_mock()
        result = V.run(self.cfg, ask=self.fail)
        self.assertEqual(result["status"],"error")
        self.flush.assert_not_called()
        self.file.rmdir()
        self.assertEqual(self.replay(),expected)

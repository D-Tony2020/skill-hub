"""旧版录音承诺在今日页可识别，仍不触发自动补收。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


class LegacyToday(unittest.TestCase):
    def setUp(self):
        import voice as V
        import brain as B
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo, self.lake = root / "repo", root / "lake"
        self.repo.mkdir()
        (self.lake / V.DAYS_DIR).mkdir(parents=True)
        for p in (patch.object(B.L, "ACTIVE", self.lake),
                  patch.object(B, "_head_text", return_value=""),
                  patch.object(V, "load_aliases", return_value=[("穗澜", "代甲")]),
                  patch.object(V, "load_names", return_value=dict(pending={"栖汐": "物流"}, ignored=[]))):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = dict(owner="云杉", _voice_since="2026-12-30")
        self.now = V._t("2026-12-31T18:00:00+08:00")
        self.examples = []
        for day, label, action in [("2026-12-31", "今天", "寄样"), ("2026-12-30", "昨天", "交图")]:
            item = dict(id="1408-abcd1234", time="14:08", kind="承诺", scope="工作",
                        who="本人", text=f"请栖汐给穗澜{action}", to="穗澜")
            if label == "昨天":
                item.update(legacy=True, redacted=True)
            path = self.lake / V.DAYS_DIR / (day + ".json")
            path.write_bytes(V.day_bytes(dict(date=day, items=[item])))
            self.examples.append((label, f"请物流（待登记代号）给代甲{action}", V.ev_of(day, item)))
        V.render_today(self.repo, self.lake, self.now, self.cfg)
        self.body = (self.repo / V.TODAY).read_text(encoding="utf-8")

    def test_claim_text(self):
        section = self.body.split("## 待认领的承诺")[1].split("## ")[0]
        for _, text, ev in self.examples:
            self.assertIn(f"本人说的，还没进台账 · {text} ← {ev}", section)
            self.assertEqual(section.count(ev), 1)

    def test_both_recording_sections(self):
        for label, text, ev in self.examples:
            section = self.body.split(f"## {label}的录音")[1].split("## ")[0]
            self.assertIn(text, section)
            self.assertIn(ev, section)
        self.assertNotIn("穗澜", self.body)
        self.assertNotIn("栖汐", self.body)

    def test_still_not_auto_filled(self):
        import brain as B
        self.assertEqual(B.fill_voice(self.repo, self.cfg, "2026-12-31"), {"added": 0, "merged": 0})
        self.assertFalse((self.repo / B.K.COMMITMENTS).exists())

    def test_preserve_existing_placeholder(self):
        import voice as V
        target = "物流（待登记代号）"
        item = dict(id="1408-abcd1234", kind="承诺", who="本人", legacy=True, redacted=True,
                    time="14:08", to=target, text=f"给{target}送货")
        path = self.lake / V.DAYS_DIR / "2026-12-31.json"
        path.write_bytes(V.day_bytes(dict(date="2026-12-31", items=[item])))
        V.render_today(self.repo, self.lake, self.now, self.cfg)
        body = (self.repo / V.TODAY).read_text(encoding="utf-8")
        self.assertEqual(body.count(item["text"]), 2)

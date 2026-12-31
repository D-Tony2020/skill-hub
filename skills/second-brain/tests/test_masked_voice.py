"""日回顾移动退卡引用时，区分可定位的历史和可核验的原文。"""
import tempfile
from pathlib import Path
from unittest.mock import patch

import test_second_brain as T

B, V = T.B, T.V
DAY = "2026-12-18"
EV = f"ev:voice/{DAY}/0900-abcd1234"
CONTENT = "12-25 验收，进度 80%，预算 20 万"


class MaskedVoice(T.Base):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo, self.lake = root / "brain", root / "lake"
        T.make_brain(self.repo)
        T.sh("init", "-q", str(self.lake))
        self.cfg = dict(self.cfg, brain_repo=str(self.repo))
        for p in (patch.object(B.L, "ACTIVE", self.lake), patch.object(V, "HOME", root / "voice")):
            p.start()
            self.addCleanup(p.stop)
        self.card = self.lake / V.DAYS_DIR / (DAY + ".json")
        self.card.parent.mkdir(parents=True)
        self.item = dict(id=EV.split("/")[-1], time="09:00", kind="承诺", who="本人",
                         text="墨汀：" + CONTENT, to="", due_text="")
        self.card.write_bytes(V.day_bytes(dict(date=DAY, items=[self.item])))
        self.commit(self.lake)
        self.card.write_bytes(V.day_bytes(dict(date=DAY, items=[])))
        self.commit(self.lake)

        self.journal = self.repo / "journal/2026/12" / (DAY + ".md")
        self.journal.parent.mkdir(parents=True)
        header = ("---\nid: journal-2026-12-18\ntype: journal\nvisibility: private\n"
                  "as_of: 2026-12-18T21:00+08:00\n---\n\n# 当天记录\n")
        line = f"- 【陈述·本人】{CONTENT} ← {EV}\n"
        other = "## 讨论\n\n## 待办\n"
        self.journal.write_text(header + line + other, encoding="utf-8")
        self.commit(self.repo)
        self.moved = header + other + line
        self.journal.write_text(self.moved, encoding="utf-8")
        B.append_log(self.repo, "增量", "整理日回顾顺序")
        B._append_refs(self.repo, [dict(ev=EV, source="voice", kind="录音", ts=DAY+" 09:00",
                                        note="验收进度", visibility="private")])

    def commit(self, path):
        T.sh("add", "-A", cwd=path)
        T.sh("-c", "user.name=Test", "-c", "user.email=test@example.org",
             "commit", "-qm", "fixture", cwd=path)

    def test_move_before_backfill(self):
        report = B.validate(self.cfg)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["new_refs"], 1)
        self.assertIsNone(B._source_for(EV, None, None, self.cfg))

    def test_mask_survives_archive_merge(self):
        masked = V.find_item(self.lake, EV.split("/", 1)[1], self.cfg)[1]
        self.assertTrue(masked.get("summary_masked"))
        self.assertNotIn("墨汀", str(masked))
        archived = V.merge_archive([masked], [], dict(pending={}, ignored=[]), [])
        path = self.lake / "voice/archive" / self.card.name
        path.parent.mkdir()
        path.write_bytes(V.day_bytes(dict(date=DAY, items=archived)))
        self.assertIsNone(B._source_for(EV, None, None, self.cfg))

    def check_numbers(self):
        report = B.validate(self.cfg)
        self.assertTrue(report["ok"], report)
        self.journal.write_text(self.moved.replace("80%", "85%"), encoding="utf-8")
        bad = B.validate(self.cfg)
        self.assertFalse(bad["ok"])
        self.assertIn("85", str(bad["errors"]))

    def test_backfilled_source(self):
        V.save_names(dict(pending={"墨汀":"印刷"}, ignored=[]))
        result = V.archive_backfill(self.lake, self.lake / "voice/archive")
        self.assertEqual(result["items"], 1)
        self.check_numbers()

    def test_current_source_without_redaction_flag(self):
        self.card.write_bytes(V.day_bytes(dict(date=DAY, items=[self.item])))
        self.check_numbers()

    def test_mask_only_skips_its_own_line(self):
        current = dict(self.item, id="current", text="项目讨论")
        self.card.write_bytes(V.day_bytes(dict(date=DAY, items=[current])))
        ev = V.ev_of(DAY, current)
        B._append_refs(self.repo, [dict(ev=ev, source="voice", kind="录音", ts=DAY+" 09:00",
                                        note="进度", visibility="private")])
        mixed = self.moved.rstrip() + " " + ev + "\n"
        self.journal.write_text(mixed + f"- 【陈述·本人】完成 91% ← {ev}\n", encoding="utf-8")
        result = B.validate(self.cfg)
        self.assertEqual(len(result["errors"]), 1, result)
        self.assertIn("91", result["errors"][0])

    def test_no_history_text_in_today_or_ledger(self):
        summary = V.find_item(self.lake, EV.split("/", 1)[1], self.cfg)[1]["text"]
        now = B.datetime.fromisoformat(DAY+"T16:00:00+08:00")
        self.assertTrue(V.render_today(self.repo, self.lake, now, self.cfg))
        self.assertEqual(B.fill_voice(self.repo, self.cfg, DAY), {"added": 0, "merged": 0})
        for rel in (V.TODAY, B.K.COMMITMENTS, "evidence/refs.jsonl"):
            path = self.repo / rel
            if path.exists():
                self.assertNotIn(summary, path.read_text(encoding="utf-8"))

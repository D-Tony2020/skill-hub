"""经过实际收尾护栏，核验退卡引用的承担人与接收人。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
DAY = "2026-12-28"
SINCE = "2026-12-29"
EV = f"ev:voice/{DAY}/a"


def item(iid, who, to="本人", **extra):
    return dict(id=iid, time="09:00", kind="承诺", text="整理样件", who=who, to=to, **extra)


class RetiredGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global B, V
        import brain as B
        import voice as V

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lake = Path(tmp.name) / "lake"
        self.repo = Path(tmp.name) / "repo"
        self.path = self.repo / B.K.COMMITMENTS
        self.path.parent.mkdir(parents=True)
        self.cfg = dict(owner="小棠", voice_fill=False, voice_match_replacement=True)
        self.row = dict(id="c-20261229-01", updated=SINCE, status="open", what="整理样件",
                        owner="小棠", to="小槐", evidence=[EV])
        for p in (patch.object(B.L, "ACTIVE", self.lake),
                  patch.object(B, "brain_repo", return_value=self.repo),
                  patch.object(B, "append_log"),
                  patch.object(B, "_head_text", side_effect=lambda *_: self.head.decode())):
            p.start()
            self.addCleanup(p.stop)
        B.save_status(voice_guard_since=SINCE)

    def card(self, folder, *items):
        path = self.lake / "voice" / folder / (DAY + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(V.day_bytes(dict(date=DAY, items=items)))

    def archive(self, who, *targets, **extra):
        self.card("archive", item("a", who, redacted=True, replaced_by=list(targets), **extra))

    def check(self, expected_writes, *rows):
        self.head = b"".join((json.dumps(r, ensure_ascii=False)+"\r\n").encode() for r in rows or [self.row])
        self.path.write_bytes(self.head)
        result = B.voice_guards(self.cfg, "2026-12-31")
        self.assertNotIn("warnings", result)
        self.assertEqual(result["owners_written"], expected_writes)
        if not expected_writes:
            self.assertEqual(self.path.read_bytes(), self.head)
        return B.K.load(self.repo, B.K.COMMITMENTS)[-1]

    def test_retired_without_replacement(self):
        self.archive("小槐")
        row = self.check(1)
        self.assertEqual((row["owner"], row["to"]), ("小槐", "小棠"))
        self.assertTrue(V.verified(row, self.lake, self.cfg))

    def test_unique_current_replacement(self):
        self.archive("本人", "b")
        self.card("days", item("b", "小槐", "小溪"))
        row = self.check(1)
        self.assertEqual((row["owner"], row["to"]), ("小槐", "小溪"))
        self.assertEqual(row["evidence"], [EV])

    def test_conflicting_replacements(self):
        targets = [item(f"b{i}", "小槐" if i else "本人", due=SINCE) for i in range(8)]
        self.archive("本人", *(i["id"] for i in targets), due=DAY)
        self.card("days", *targets)
        self.assertEqual(V.reminder_rows([self.row], self.lake, self.cfg), [self.row])
        self.row["due"] = DAY
        self.check(0)
        self.assertEqual(V.reminder_item(self.lake, EV, self.cfg)["due"], DAY)

    def test_agreeing_replacements(self):
        self.archive("小槐", "b", "c", to="小溪", due=DAY)
        self.card("days", item("b", "本人", due=SINCE), item("c", "本人", due=SINCE))
        row = self.check(1)
        self.assertEqual((row["owner"], row["to"], row["due"]), ("小槐", "小溪", DAY))

    def test_unique_arrangement_changes_owner_recipient_and_due(self):
        self.card("archive", dict(item("a", "本人", redacted=True, replaced_by=["b"], due=DAY), kind="安排"))
        self.card("days", dict(item("b", "小槐", "小溪", due=SINCE), kind="安排"))
        self.assertFalse(V.verified(self.row, self.lake, self.cfg))
        row = self.check(1)
        self.assertEqual((row["owner"], row["to"], row["due"]), ("小槐", "小溪", SINCE))
        self.assertTrue(V.verified(row, self.lake, self.cfg))

    def test_ineligible_or_missing_replacement(self):
        self.archive("小槐", "b", to="小溪", due=DAY)
        for iid, kind in [("b", "工作"), ("b", "决定"), ("c", "承诺")]:
            with self.subTest(iid=iid, kind=kind):
                self.card("days", dict(item(iid, "本人", due=SINCE), kind=kind))
                row = self.check(1)
                self.assertEqual((row["owner"], row["to"], row["due"]), ("小槐", "小溪", DAY))

    def test_uncertain_retired_owner(self):
        for who in ("", None, "小槐（推测）", "不明"):
            with self.subTest(who=who):
                self.archive(who)
                self.assertFalse(V.reminder_rows([self.row], self.lake, self.cfg))
                self.assertEqual(self.check(1)["owner"], "不明")

    def test_old_line_untouched(self):
        self.archive("小槐")
        old = dict(self.row, id="c-20261228-01", updated=DAY)
        self.check(1, old, self.row)
        self.assertEqual(self.path.read_bytes().splitlines(True)[0], self.head.splitlines(True)[0])

    def test_missing_archive(self):
        self.card("days", item("b", "小槐"))
        self.check(0)

    def test_current_over_archive(self):
        self.archive("小槐", "b")
        self.card("days", item("a", "本人"), item("b", "小槐"))
        self.check(0)

    def test_hidden_or_disabled_history(self):
        self.card("archive", item("a", "小槐"))
        self.check(0)
        self.archive("小槐")
        self.cfg["voice_history"] = False
        self.check(0)

    def test_git_fallback(self):
        with patch.object(V, "_history", return_value={DAY: {"a": item("a", "小槐", redacted=True)}}):
            row = self.check(1)
            self.assertEqual((row["owner"], row["to"]), ("小槐", "小棠"))

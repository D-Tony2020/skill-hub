import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
DAY = "2026-12-30"
EV = "ev:voice/" + DAY + "/a"


class Revision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global B, V
        import brain as B
        import voice as V

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / B.K.COMMITMENTS
        self.path.parent.mkdir(exist_ok=True)
        self.cfg = dict(owner="小禾", voice_fill=False)
        self.head = ""
        for p in (patch.object(B.L, "ACTIVE", self.root),
                  patch.object(B, "brain_repo", return_value=self.root),
                  patch.object(B, "append_log"),
                  patch.object(B, "_head_text", side_effect=lambda *_: self.head)):
            p.start()
            self.addCleanup(p.stop)

    def row(self, **kw):
        return dict(dict(id="c-20261230-01", owner="小禾", updated=DAY, evidence=[EV],
                         what="交图", status="open"), **kw)

    def card(self, folder="days", **kw):
        item = dict(dict(id="a", kind="承诺", who="小枝", text="交图"), **kw)
        path = self.root/"voice"/folder/(DAY+".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(V.day_bytes(dict(date=DAY, items=[item])))

    def write(self, *rows):
        self.head = "".join(json.dumps(r)+"\r\n" for r in rows)
        self.path.write_bytes(self.head.encode())

    def test_undated(self):
        self.card()
        row = self.row(id="undated")
        del row["updated"]
        self.write(row)
        for _ in range(2):
            self.assertEqual(B.voice_guards(self.cfg, DAY)["owners_fixed"], 0)
            self.assertEqual(self.path.read_bytes(), self.head.encode())

    def test_undated_failure_never_writes(self):
        row = self.row(id="undated")
        del row["updated"]
        self.write(row)
        with patch.object(V, "corrected_owner", side_effect=RuntimeError):
            B.voice_guards(self.cfg, DAY)
        self.card(who="不明")
        B.voice_guards(self.cfg, DAY)
        self.assertEqual(self.path.read_bytes(), self.head.encode())

    def test_since(self):
        self.card()
        old = self.row(id="c-20261229-01", updated="2026-12-29")
        self.write(old, self.row(updated="2026-12-28"), self.row(id="c-20261227-01"))
        first = self.head.splitlines(True)[0].encode()
        self.assertEqual(B.voice_guards(self.cfg, DAY)["owners_fixed"], 2)
        self.assertTrue(self.path.read_bytes().startswith(first))
        B.voice_guards(self.cfg, "2026-12-31")
        self.assertEqual(B.load_status()["voice_guard_since"], DAY)
        self.assertFalse(V.reminder_rows([old], self.root, self.cfg))
        self.assertIn(EV, str(V.unclaimed(self.root, B.K._day(DAY), self.cfg, [old])))

    def test_state_failure(self):
        self.card()
        for op in ("load_status", "save_status"):
            self.write(self.row(), self.row(id="c-20261230-02"))
            self.head = self.head.splitlines(True)[0]
            with patch.object(B, op, side_effect=OSError):
                self.assertEqual(B.voice_guards(self.cfg, DAY)["owners_fixed"], 1)
            self.assertEqual([r["owner"] for r in B.K.load(self.root, B.K.COMMITMENTS)], ["小禾","小枝"])

    def test_fill_preserves_old(self):
        self.card(who="本人")
        self.write(self.row(id="c-20261229-01", updated="2026-12-29", evidence=["ev:other/a"], to="", due=""))
        B.voice_guards(dict(self.cfg, voice_fill=True), DAY)
        self.assertTrue(self.path.read_bytes().startswith(self.head.encode()))

    def test_arrangement(self):
        for kind, who, expected in [("安排","本人",True), ("安排","小枝",False),
                                    ("承诺","本人",True), ("决定","本人",False)]:
            self.card(kind=kind, who=who)
            self.assertEqual(V.verified(self.row(), self.root, self.cfg), expected)

    def test_retired(self):
        self.cfg["voice_match_replacement"] = True
        self.card("archive", who="本人", redacted=True, replaced_by=[])
        self.assertTrue(V.verified(self.row(), self.root, self.cfg))
        self.assertFalse(V.verified(self.row(), self.root, dict(self.cfg, voice_history=False)))
        self.card(id="b", who="小枝", time="09:01")
        self.card("archive", who="本人", replaced_by=["b"], time="09:00")
        self.assertFalse(V.verified(self.row(), self.root, self.cfg))
        self.card("archive", who="本人", replaced_by=["b","c"])
        self.assertTrue(V.verified(self.row(), self.root, self.cfg))
        self.card("archive", who="本人", replaced_by=["b"], replacement="替代未确定")
        self.assertTrue(V.verified(self.row(), self.root, self.cfg))
        self.card("archive", who="本人", replaced_by=["missing"])
        self.assertTrue(V.verified(self.row(), self.root, self.cfg))
        self.card(who="小枝")
        self.assertFalse(V.verified(self.row(), self.root, self.cfg))

    def test_git_owner(self):
        self.cfg["voice_match_replacement"] = True
        history = {DAY: {"a": dict(id="a", who="本人", kind="安排", replaced_by=[])}}
        with patch.object(V, "_history", return_value=history):
            self.assertTrue(V.verified(self.row(), self.root, self.cfg))
            history[DAY]["a"].pop("who")
            self.assertFalse(V.verified(self.row(), self.root, self.cfg))
            history[DAY]["a"]["replaced_by"] = ["b"]
            self.card(id="b", who="本人")
            self.assertFalse(V.verified(self.row(), self.root, self.cfg))

    def test_history_fields(self):
        for who in ("本人", "不明", "小枝"):
            item = dict(id="a", who=who, kind="安排", time="08:30", due=DAY,
                        text="给小枝寄样", to="小枝", due_text="给小枝寄样之前")
            clean = V.historical(item)
            self.assertEqual(clean.get("who"), None if who == "小枝" else who)
            for k in ("kind", "time", "due"):
                self.assertEqual(clean[k], item[k])
            self.assertNotIn("小枝", str(clean))
            self.assertEqual(V.historical(dict(item,redacted=True))["text"], item["text"])

    def test_legacy_downgrade(self):
        from test_anchor import row
        a, b = row("a"), row("b")
        start = V._t(DAY+"T09:00:00+08:00")
        c = dict(id="a", rows=[a,b], start=start, end=start, chars=10, sha="unchanged")
        items = [dict(id=key, time="09:00", who=who) for key,who in
                 [("1","本人"), ("2","小枝"), ("3","不明")]]
        st = dict(convs={"a":dict(date=c["start"].date().isoformat(), sha=c["sha"], items=items)})
        def check(who):
            self.assertEqual(V.update(st, [c], {}, [], self.fail, 12)["calls"], 0)
            self.assertEqual([i["who"] for i in st["convs"]["a"]["items"]], [who, "小枝", "不明"])
        check("本人")
        a["isMe"] = False
        check("本人")
        b["speakerInferred"] = True
        check("不明")
        b["speakerInferred"] = False
        check("不明")

    def test_recipient(self):
        for to, original, expected in [("本人","小枝","小禾"), ("","小枝",""),
                                       ("小枝","小枝",""), ("小舟","小枝","小舟"),
                                       ("本人","小舟","小舟")]:
            self.card(to=to)
            self.write(self.row(to=original))
            self.assertEqual(B.voice_guards(self.cfg, DAY)["owners_fixed"], 1)
            r = B.K.load(self.root, B.K.COMMITMENTS)[0]
            self.assertEqual((r["owner"], r["to"]), ("小枝", expected))

    def test_fragment_contract(self):
        from test_anchor import row
        s = row("one", "我明天负责交图")
        c = dict(id="a", rows=[s], start=V._t(DAY+"T09:00:00+08:00"), title="",
                 lines=["[09:00] 本人：我明天负责交图"])
        seen = []
        raw = dict(at="09:00", kind="工作", scope="工作", text="明日交付图纸",
                   fragment="我明天负责交图", actor="说话人", mode="不确定", who="本人")
        result = V.filter_job({}, [c], [], lambda _, p: seen.append(p) or [raw])
        self.assertNotIn("refs", seen[0])
        self.assertNotIn("|", seen[0])
        self.assertNotIn("fragment", str(result))
        self.assertEqual(result["a"]["items"][0]["who"], "本人")
        for kind in ("决定","安排","工作"):
            self.assertEqual(V.speaker(s, dict(raw,kind=kind)), "本人")
        for change in (dict(who="不明"), dict(actor="别人"), dict(mode="转述"), dict(kind="承诺")):
            self.assertEqual(V.speaker(s, dict(raw, **change)), "不明")

    def test_inferred(self):
        from test_anchor import row
        s = dict(row("1"), isMe=False, speakerInferred=True, speakerName="小枝")
        who = V.speaker(s, dict(kind="承诺", mode="直接答应", actor="说话人", who="本人"))
        self.assertEqual(who, "小枝（推测）")
        self.card(who=who)
        self.assertFalse(V.verified(self.row(owner=who), self.root, self.cfg))
        self.assertEqual(V.corrected_owner(self.row(), self.root, self.cfg), "不明")
        self.assertIn(who, str(V.unclaimed(self.root, B.K._day(DAY), self.cfg)))

    def test_batch_fragment(self):
        from test_anchor import row
        rows = [row("1","今天准备一下"),row("2","明早提交项目图纸","09:02")]
        raw = dict(at="09:00", fragment="明早提交项目图纸")
        self.assertEqual(V.anchor(rows, raw), (rows[1],True))
        rows[1]["context"] = True
        self.assertEqual(V.anchor(rows, raw), (rows[0],False))

    def test_item_names(self):
        item = dict(text="提交星芦试制件", to="小枝", who="本人",
                    names=[dict(name="星芦",industry="印刷"),dict(name="远杉",industry="电子")])
        cleaned, pending = V.redact_names("星云这个客户，远杉这个客户", [item], [], [])
        self.assertEqual(pending, [dict(name="星芦",industry="印刷")])
        self.assertNotIn("星芦", str(cleaned))
        self.assertNotIn("names", cleaned[0])
        self.assertNotIn("orgs", V.PROMPT)
        self.assertIn("names", V.PROMPT)

    def test_item_rules(self):
        items = [dict(text="拜访客户星芦，核实进度", to="甲方：云柯", who="客户远杉"),
                 dict(text="客户数据，客户现在，客户一个，客户我们，客户正在，客户明天，客户三家，客户123")]
        _, pending = V.redact_names("拜访客户北杉，客户星芽。", items, [], [], "rules")
        self.assertEqual(sorted(i["name"] for i in pending), ["云柯","星芦"])

    def test_short_word(self):
        reg = dict(pending={"星河":"印刷"}, ignored=[])
        items, _ = V.redact_names("", [dict(text="客户星河，星河系的观测数据")], [], [], registry=reg)
        self.assertEqual(items[0]["text"], "客户印刷（待登记代号），星河系的观测数据")

    def test_conversation_noise(self):
        from test_anchor import row
        speech = ("然后就是这个，对吧，我们这边，那个客户现在说，然后这个客户，"
                  "客户数据，现在这个客户，我们这边就是一个客户，星河这个客户。") * 200
        items = [dict(text="客户同步，客户材料，客户进展，客户沟通，客户渠道，客户数据，客户对接",
                      to="客户那边", names=[]), dict(text="然后这个客户，现在就是一个客户，对吧", names=[])]
        reg = {"pending": {}, "ignored":[]}
        self.assertEqual(V.redact_names(speech, items, [], [], mode="both")[1], [])
        c = dict(id="x", start=V._t(DAY+"T09:00:00+08:00"), title="", rows=[row("x",speech)])
        V.filter_job({"_names":reg,"voice_names":"both"}, [c], [], lambda *_: [dict(i,at="09:00",kind="工作",scope="工作",
                     who="不明",actor="别人",fragment="我们这边就是一个客户") for i in items])
        self.assertEqual(reg["pending"], {})

    def test_punctuation(self):
        from test_anchor import row
        s = row("2","明天，交付 试制图纸。")
        self.assertEqual(V.anchor([row("1"),s],dict(at="09:00",fragment="明天交付试制图纸")), (s,True))

    def test_typo(self):
        from test_anchor import row
        s = row("2","明天我会提交样品图纸","09:01")
        raw = dict(at="09:00",fragment="明天我会提交样品图只")
        self.assertEqual(V.anchor([row("1"),s],raw), (s,True))
        self.assertFalse(V.anchor([row("1"),dict(s,minute="09:02")],raw)[1])

    def test_duplicate(self):
        from test_anchor import row
        a = row("1","明天提交试制报告")
        b = dict(a,id="2")
        raw = dict(at="09:00",fragment=a["text"])
        self.assertEqual(V.anchor([a,b],raw), (a,False))
        self.assertEqual(V.anchor([dict(a,minute="09:03"),b],raw), (b,True))

    def test_across(self):
        from test_anchor import row
        a, b = row("1","我明天提交"), row("2","试制报告","09:01")
        raw = dict(at="09:01",fragment="明天提交试制报告")
        self.assertEqual(V.anchor([a,b],raw), (a,True))
        self.assertEqual(V.anchor([dict(a,context=True),b],raw), (b,False))

    def test_prompt_budget(self):
        from test_anchor import row
        rows = [row(str(i), "字"*45, f"09:{i//10:02}") for i in range(600)]
        start = V._t(DAY+"T09:00:00+08:00")
        lines = [f"[09:{m:02}] 本人："+" ".join(["字"*45]*10) for m in range(60)]
        c = dict(id="a", start=start, end=start, rows=rows, title="", sha="x", lines=lines,
                 chars=sum(map(len,lines)))
        result = V.simulate([c],include_chars=True)[DAY]
        self.assertEqual((result["calls"], result["baseline"], result["waiting"]), (1,1,0))
        self.assertLessEqual(result["prompt_chars"], result["baseline_chars"])

    def test_private_fields_stay_local(self):
        from test_anchor import row
        s = row("x", "明天我送出试制件")
        start = V._t(DAY+"T09:00:00+08:00")
        c = dict(id="a", start=start, end=start, rows=[s], title="", sha="x",
                 chars=20, lines=["[09:00] 本人："+s["text"]])
        raw = dict(fragment=s["text"], kind="承诺", scope="工作", mode="直接答应",
                   actor="说话人", who="本人", to="星芦", text="给星芦寄样", at="09:00",
                   names=[dict(name="星芦", industry="印刷")])
        state = {"convs":{}}
        reg = dict(pending={}, ignored=[])
        cfg = dict(_names=reg)
        self.assertEqual(V.update(state, [c], cfg, [], lambda *_:[raw], 12)["calls"], 1)
        day = V.build_day(state, DAY)
        self.assertEqual(day["items"][0]["who"], "本人")
        self.assertEqual(day["items"][0]["to"], "印刷（待登记代号）")
        self.assertEqual(V.update(state, [], cfg, [], self.fail, 12)["calls"], 0)
        for output in (day, state["archive"]):
            for forbidden in ("fragment", "names", "星芦", s["text"]):
                self.assertNotIn(forbidden, str(output))

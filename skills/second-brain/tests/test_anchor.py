import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))


def row(key, text="我明天寄样", minute="09:00"):
    return dict(id=key, text=text, chunkID="A", start=minute, minute=minute,
                isMe=True, speakerName="", speakerInferred=False)


def answer(n=1, text="明天交图", **kw):
    return dict(dict(at="09:00", refs=[n], mode="直接答应", actor="说话人",
                     kind="承诺", scope="工作", text=text, fragment=text[-2:]), **kw)


DAY = "2026-12-29"


def conv(rows, key="a"):
    start = V._t(DAY+"T09:00:00+08:00")
    return dict(id=key, start=start, end=start, rows=rows, title="", chars=300,
                sha=str([s["text"] for s in rows]), lines=["[09:00] 本人：测试"])


class Anchor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global V
        import voice as V

    def test_3_slots(self):
        st = {}
        def extract(text, replies):
            c = conv([row("8", text)])
            V.bind(st, [c])
            return V.filter_job({}, [c], [], lambda *_: replies)["a"]["items"]
        a, b = extract("我来寄样，也负责交图。", [answer(text="明天寄样"), answer()])
        self.assertTrue(a["id"].startswith("v2-"))
        self.assertEqual(extract("我负责交图。", [answer()])[0]["id"], b["id"])
        self.assertNotEqual(extract("我来寄样", [answer(text="明天寄样")])[0]["id"], a["id"])

    def test_4_ambiguous(self):
        st = {}
        a, b, c = map(row, "abc")
        V.bind(st, [conv([a, b])])
        V.bind(st, [conv([c])])
        self.assertNotIn(c["key"], [a["key"], b["key"]])
        self.assertTrue(c["ambiguous"])
        d = row("d")
        V.bind(st, [conv([d])])
        self.assertEqual(d["key"], c["key"])

    def test_6_compact(self):
        rows = [row(str(i), "字"*45, f"09:{i//10:02}") for i in range(600)]
        c = conv(rows)
        V.bind({}, [c])
        seen = []
        V.filter_job({}, [c], [], lambda _, p: seen.append(p) or [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].count("字"*45), 600)
        self.assertLess(len(seen[0].split("<转写>")[1]), 30000)

    def test_identity(self):
        s = row("a")
        self.assertEqual(V.speaker(s, answer()), "本人")
        self.assertEqual(V.speaker(s, answer(mode="转述")), "不明")
        self.assertEqual(V.speaker(dict(s, speakerInferred=True), answer()), "不明")
        self.assertEqual(V.speaker(dict(s, isMe=False, speakerName="小禾"), answer()), "小禾")
        self.assertEqual(V.anchor([s,s], answer(3))[1], False)
        self.assertEqual(V.anchor([s], answer(at="09:02"))[1], False)

    def test_1_quote(self):
        st = {"convs": {}}
        def apply(intro, ask):
            rows = [row("1", intro), row("2", "明天我来交图")]
            V.update(st, [conv(rows)], {}, [], ask, 12)
            return st["convs"]["a"]["items"][0]["who"]
        self.assertEqual(apply("我答应了", lambda *_: [answer(2)]), "本人")
        def fail(_, p):
            self.assertIn("明天我来交图", p)
            raise RuntimeError()
        self.assertEqual(apply("以下照念", fail), "不明")
        self.assertEqual(apply("以下照念", lambda *_: [answer(2, mode="转述")]), "不明")

    def test_regroup_and_archive(self):
        st = {"convs": {}}
        a, b = row("1"), row("2")
        V.update(st, [conv([a,b])], {}, [], lambda *_:[answer()], 12)
        iid = st["convs"]["a"]["items"][0]["id"]
        a.update(isMe=False, speakerName="小禾")
        V.update(st, [conv([a],"b"), conv([b],"c")], {}, [], self.fail, 12)
        self.assertEqual(st["convs"]["b"]["items"][0]["who"], "小禾")
        V.update(st, [conv([b],"c")], {}, [], self.fail, 12)
        self.assertIn(iid, st["archive"][DAY])

    def test_migrate(self):
        c = conv([row("3")])
        item = dict(id="old", time="09:00", who="本人")
        st = {"convs":{"a":dict(sha=c["sha"], items=[item], date=DAY)}}
        V.update(st, [c], {}, [], self.fail, 12)
        self.assertEqual(st["convs"]["a"]["items"], [item])

    def test_2_guard_exception(self):
        from unittest.mock import patch
        import tempfile
        import json
        import brain as B
        row = dict(id="c1", owner="主人", status="open", evidence=["ev:voice/"+DAY+"/aa"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/V.DAYS_DIR).mkdir(parents=True)
            path = root/V.K.COMMITMENTS
            path.parent.mkdir(exist_ok=True)
            text = json.dumps(row)+"\n"
            path.write_text(text)
            cfg = dict(owner="主人", voice_fill=False)
            with patch.object(B.L,"ACTIVE",root), patch.object(B,"brain_repo",return_value=root), \
                    patch.object(B,"_head_text",return_value=text), patch.object(B,"append_log"), \
                    patch.object(B,"LOCAL_STATUS",root/"status.json"):
                with patch.object(V,"corrected_owner",side_effect=RuntimeError):
                    self.assertFalse(V.reminder_rows([row], root, cfg))
                    self.assertIn("warnings", B.voice_guards(cfg, DAY))
                (root/V.DAYS_DIR/(DAY+".json")).write_bytes(V.day_bytes(dict(date=DAY, items=[
                    dict(id="aa", who="不明", kind="承诺", text="明天交图")])))
                self.assertEqual(B.voice_guards(cfg, DAY)["owners_fixed"], 1)
                self.assertFalse(V.reminder_rows([row], root, cfg))

    def test_5_history(self):
        from unittest.mock import patch
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.object(V, "HOME", Path(tmp)):
            root = Path(tmp)
            item = dict(id="a", text="提交星芦的图纸", who="星芦", time="09:00")
            with patch.object(V, "_history", return_value={DAY:{"a":item}}):
                self.assertNotIn("星芦", str(V.find_item(root, DAY+"/a", {})))
                V.save_names(dict(pending={"星芦":"印刷"}, ignored=[]))
                V.archive_backfill(root, root/"voice/archive")
                history = V.find_item(root, DAY+"/a", {})[1]
                self.assertNotIn("星芦", str(history))
                self.assertIn("印刷（待登记代号）", history["text"])

    def test_names(self):
        item = dict.fromkeys(("text","who","to","due_text"),"星芦和玉禾")
        orgs = [dict(name="玉禾",industry="印刷"),dict(name="飞书"),dict(name="黑湖"),
                dict(name="小禾"),dict(name="XY")]
        for mode, expected in [("rules",["星芦"]),("model",["玉禾"]),("both",["星芦","玉禾"])]:
            items, pending = V.redact_names("星芦这个客户，同事小禾在飞书跟黑湖谈玉禾和XY",
                                            [item], orgs, [("远杉","XY")], mode)
            self.assertEqual(sorted(x["name"] for x in pending), expected)
            for k in item:
                for name in expected:
                    self.assertNotIn(name, items[0][k])
        self.assertIn("客户（待登记代号）", items[0]["text"])

    def test_unblock_and_archive_union(self):
        st = {"convs":{}}
        reg = dict(pending={}, ignored=[])
        c = conv([row("1","星芦这个客户要交图")])
        cfg = dict(_names=reg, voice_names="both")
        V.update(st, [c], cfg, [], lambda *_:[answer(text="提交星芦图纸")], 12)
        items = st["convs"]["a"]["items"]
        self.assertNotIn("星芦", V.safe_items(items, reg, [])[0]["text"])
        reg.update(pending={}, ignored=["星芦"])
        V.update(st, [c], cfg, [], self.fail, 12)
        items = st["convs"]["a"]["items"]
        self.assertIn("星芦", V.safe_items(items, reg, [])[0]["text"])
        merged = V.merge_archive([dict(id="old",text="旧",redacted=True)], items, reg, [])
        self.assertEqual(len(merged), 2)

    def test_long_and_empty(self):
        c = conv([row("a","字"*70000)])
        c["lines"] = ["[09:00] 本人："+"字"*70000]
        parts = V.planned([c])
        self.assertEqual(len(parts),3)
        self.assertEqual(sum(p.count("字") for _,p in parts),70000)
        self.assertTrue(all(len(p)<=30000 for _,p in parts))
        self.assertEqual(V.simulate([c])[DAY], dict(baseline=4,calls=3,waiting=0))

    def test_run_private(self):
        import json
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root/"饭耳记录.json"
            start = DAY+"T09:00:00+08:00"
            s = dict(row("x","安排交图"), start=start)
            cfg = dict(voice_dir=tmp)
            sent = {}
            def run(rows, ask):
                file.write_text(json.dumps(dict(schema_version=2, day=dict(conversations=[
                    dict(id="1", start=start, end=start, sentences=rows)] if rows else []))))
                return V.run(cfg, ask=ask)
            def reply(*_):
                return dict(items=[answer(text="给星芦交图", to="甲"*19+"星芦")],
                            orgs=[dict(name="星芦",industry="电子")])
            with patch.multiple(V, HOME=root, STATE_FILE=root/"state.json", LOG=root/"log",
                                aliases_file=lambda _:True, load_aliases=lambda _:[],
                                now_bj=lambda:V._t("2026-12-31T12:00:00+08:00")), \
                    patch.multiple(V.L, lake_clone=lambda _:root, flush=lambda _: {},
                                   outbox_put=lambda path,data:sent.update({path:json.loads(data)})):
                self.assertEqual(run([s], reply)["calls"], 1)
                self.assertNotIn("星芦", str(sent))
                self.assertNotIn("星", str(sent))
                self.assertIn("星芦", V.load_names()["pending"])
                s.update(isMe=False, speakerName="星芦")
                self.assertEqual(run([s], self.fail)["calls"], 0)
                self.assertEqual(sent[V.DAYS_DIR+"/"+DAY+".json"]["items"][0]["who"], "电子（待登记代号）")
                self.assertEqual(run([], self.fail)["calls"], 0)
                self.assertEqual(len(sent["voice/archive/"+DAY+".json"]["items"]),1)
                self.assertNotIn("星芦",str(sent))

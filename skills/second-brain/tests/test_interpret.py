"""录音响应解读，全部使用虚构转写与本地替身。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))


def sentence(**changes):
    return dict(dict(id="s", chunkID="a", start="09:00", minute="09:00", text="明早我去送图纸",
                     isMe=True, speakerInferred=False, speakerName=""), **changes)


def reply(**changes):
    return dict(dict(at="09:00", kind="承诺", scope="工作", mode="直接答应", actor="说话人",
                     who="本人", fragment="明早我去送图纸", text="明日送交图纸", names=[]), **changes)


class Interpret(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global V
        import voice as V

    def test_actor(self):
        for name, actor in [("本人"," 本 人 "), ("小 枝","小枝（推测）"),
                            ("小枝（推测）","小 枝 (推测)"), ("声音 2","声音2"),
                            ("说话人 2","说话人 2(推测)")]:
            with self.subTest(actor=actor):
                s = sentence(isMe=name=="本人", speakerName=name)
                self.assertEqual(V.normalize_actor(s, actor), "说话人")
                self.assertEqual(V.normalize_actor(s, "小舟"), "别人")
                self.assertEqual(V.normalize_actor(s, "别人"), "别人")
        self.assertEqual(V.normalize_actor(sentence(isMe=False), ""), "别人")

    def test_actor_assignment(self):
        self.assertEqual(V.speaker(sentence(), reply(actor="本人")), "本人")
        other = sentence(isMe=False, speakerName="小枝", speakerInferred=True)
        self.assertEqual(V.speaker(other, reply(actor="小 枝(推测)")), "小枝（推测）")
        self.assertEqual(V.speaker(other, reply(actor="小舟")), "不明")

    def extract(self, s, raw):
        start = V._t("2026-12-29T09:00:00+08:00")
        c = dict(id="one", start=start, end=start, rows=[s], title="", chars=24,
                 sha="same", lines=["[09:00] 本人："+s["text"]])
        st = {"convs":{}}
        self.assertEqual(V.update(st, [c], {}, [], lambda *_:[raw], 12)["calls"], 1)
        return st, c

    def test_self(self):
        for changes, expected in [
            (dict(who=""), "本人"), (dict(who=None), "本人"), (dict(who="不明"), "本人"),
            (dict(who="小枝"), "不明"), (dict(who="小枝", actor="本人"), "本人"),
            (dict(who="本人", actor="小枝"), "不明"), (dict(actor="本人", mode="转述"), "不明"),
            (dict(kind="工作", mode="不确定", who="不明"), "本人"),
            (dict(fragment="完全没有这句话", actor="本人"), "不明")]:
            with self.subTest(changes=changes):
                st, _ = self.extract(sentence(speakerName="小禾"), reply(**changes))
                self.assertEqual(st["convs"]["one"]["items"][0]["who"], expected)

    def test_local_only(self):
        raw = reply(who="小舟", actor=" 本 人 ")
        st, c = self.extract(sentence(), raw)
        entry = next(iter(st["sentences"].values()))["entries"][0]
        self.assertEqual((entry["raw_who"], entry["raw_actor"]), ("小舟", " 本 人 "))
        for me, expected in [(False,"不明"), (True,"本人")]:
            c["rows"][0].update(isMe=me, speakerName="小禾")
            st = json.loads(json.dumps(st))
            self.assertEqual(V.update(st,[c],{},[],self.fail,12)["calls"], 0)
            day = V.build_day(st, "2026-12-29")
            self.assertEqual(day["items"][0]["who"], expected)
            self.assertNotIn("小舟", str(day))
            self.assertNotIn("actor", str(day))
        V.update(st,[],{},[],self.fail,12)
        self.assertNotIn("小舟",str(st["archive"]))

    def test_other_speaker(self):
        s = sentence(isMe=False, speakerName="小 枝 (推测)", speakerInferred=True)
        self.assertEqual(V.speaker(s,reply(actor="小枝")), "小枝（推测）")
        self.assertEqual(V.speaker(dict(s, speakerName="小 枝", speakerInferred=False),
                                   reply(actor="小枝（推测）")), "小枝")
        self.assertEqual(V.speaker(sentence(speakerInferred=True),reply(actor="本人")), "不明")

    def test_short_default(self):
        reg = dict(pending={"星芦":"印刷"}, ignored=[])
        item = dict(text="催星芦尽快备货，星芦色、星芦2、星芦数字",to="星芦X",who="星芦组",due_text="星芦放假前")
        clean = V.safe_items([item], reg, [])[0]
        self.assertIn("催印刷（待登记代号）尽快备货", clean["text"])
        self.assertIn("星芦色、星芦2、星芦数字", clean["text"])
        for field in ("to","who","due_text"):
            self.assertNotIn("星芦",clean[field])

    def test_force_per_item(self):
        first = dict(text="星芦色原料，星芦2", to="星芦色", who="星芦3", due_text="星芦色",
                     names=[dict(name="星芦", industry="印刷")])
        second = dict(text="保留星芦色，催星芦尽快备货", names=[])
        result, _ = V.redact_names("", [first,second], [], [])
        self.assertNotIn("星芦",str(result[0]))
        self.assertEqual(result[1]["text"],"保留星芦色，催印刷（待登记代号）尽快备货")
        self.assertNotIn("星芦", str(V.safe_items([second],dict(pending={},ignored=[]),[("星芦","XL")])))

    def test_force_persists(self):
        raw = reply(text="催星芦2尽快备货",to="星芦色", names=[dict(name="星芦",industry="印刷")])
        st, c = self.extract(sentence(), raw)
        registry = dict(pending={"星芦":"印刷"}, ignored=[])
        for _ in range(2):
            day = V.build_day(st, "2026-12-29")
            self.assertNotIn("星芦",str(day))
            self.assertNotIn("names",str(day))
            self.assertEqual(V.update(st,[c],dict(_names=registry),[],self.fail,12)["calls"],0)
        V.update(st,[],dict(_names=registry),[],self.fail,12)
        self.assertNotIn("星芦",str(st["archive"]))

    def test_action_phrases(self):
        negatives = ("否则退回","某行业盘点","筛选","统计","分类","梳理","汇总","分配","重新指派","退还",
                     "退回","转交","批量导入","导出","查找","查询","识别","新增","维护","通知","邀约","触达",
                     "流失","重点跟进","唤醒","沉睡","续约","签约","高价值","目标行业","潜在","未成交","待回访",
                     "清理","过滤","排查","锁定","转化","分析","评估","归档","标记","分层","排除","覆盖")
        for term in negatives:
            with self.subTest(term=term):
                item = dict(text=term+"客户", to="客户"+term, names=[])
                self.assertEqual(V.redact_names("", [item], [], [], "rules")[1], [])

    def test_rule_keeps_names(self):
        items = [dict(text="星芦客户，跟进客户云柯", names=[]), dict(text="否则退回客户，客户青杉", names=[])]
        _, pending = V.redact_names("", items, [], [], "rules")
        self.assertEqual({x["name"] for x in pending},{"星芦","云柯","青杉"})

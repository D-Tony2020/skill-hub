"""身份词、跨字段简称和相邻机构名，全部为虚构条目。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


class OrgIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global V
        import voice as V

    def clean(self, full, text, industry="", **fields):
        item = dict(text=text, names=[dict(name=full, industry=industry)], **fields)
        result, pending = V.redact_names("", [item], [], [])
        return result[0], {r["name"] for r in pending}

    def test_reordered_role(self):
        for role, name in [("检测站","琉湾"), ("工作室","鸣霁"), ("运输队","叶汀"),
                           ("服务商","枫垣"), ("供应商","紫葵")]:
            for text in (name, name+role):
                with self.subTest(role=role, text=text):
                    clean, pending = self.clean(role+name, "请"+text+"送样")
                    self.assertNotIn(name, clean["text"])
                    self.assertEqual(pending, {name, role+name})

    def test_both_edges(self):
        for full, name in [("物流服务商墨岚运输队","墨岚"), ("检测站青峤电子有限公司","青峤"),
                           ("印刷蓝屿工作室","蓝屿"), ("广州运输队墨峪","墨峪"),
                           ("新坊映穗","映穗")]:
            with self.subTest(full=full):
                clean, pending = self.clean(full, "明天联系"+name)
                self.assertEqual(pending, {name,full})
                self.assertNotIn(name,clean["text"])

    def test_generic_is_not_a_name(self):
        for generic in ("检测站","工作室","运输队","服务商","物流服务商","印刷工作室","检测站有限公司"):
            with self.subTest(generic=generic):
                text = "联系"+generic+"，客户"+generic
                for mode in ("model","rules","both"):
                    result, pending = V.redact_names("", [dict(text=text,names=[generic])], [], [],mode)
                    self.assertEqual(pending, [])
                    self.assertEqual(result[0]["text"], text)
                self.assertFalse(self.clean("检测站琉湾", "联系检测站")[1])

    def test_old_generic_pending(self):
        registry = dict(pending={"运输队":"物流"}, ignored=[])
        V.restore_names(dict(names_pending={"工作室":"印刷"}),registry)
        item = dict(text="运输队去工作室")
        self.assertEqual(V.safe_items([item],registry,[])[0]["text"],item["text"])
        self.assertFalse(registry["pending"])

    def test_fields_are_independent(self):
        full = "运输队清荻楠"
        for key in ("to","who"):
            with self.subTest(key=key):
                clean, pending = self.clean(full, "约清荻楠运输队到场", "物流", **{key:full})
                self.assertEqual(pending, {full,"清荻楠"})
                self.assertNotIn("清荻楠", str(clean))
                self.assertEqual(clean[key], "物流（待登记代号）")

    def test_different_aliases_per_field(self):
        full = "检测站茗涧珀云"
        result, pending = self.clean(full, "联系茗涧", who=full, to="珀云", due_text="茗涧珀云到货前")
        self.assertEqual(pending, {full,"茗涧","珀云","茗涧珀云"})
        self.assertNotIn("茗涧", str(result))
        self.assertNotIn("珀云", str(result))

    def test_full_and_short_in_same_field(self):
        full = "岚栖电子有限公司"
        result, pending = self.clean(full, "去岚栖电子有限公司，向岚栖确认")
        self.assertEqual(pending, {full,"岚栖"})
        self.assertNotIn("岚栖",str(result))

    def test_adjacent_aliases(self):
        full = "工作室鹿亭栖云"
        value = full+"鹿亭鹿亭"
        clean, _ = self.clean(full, value, to=value, who=value, due_text=value)
        for field in ("text","to","who","due_text"):
            self.assertEqual(clean[field],"客户（待登记代号）")

    def test_industry_echo(self):
        for sector in ("印刷","电子","客户"):
            clean, _ = self.clean("沐笛", "联系沐笛"+sector+"确认",sector)
            self.assertEqual(clean["text"],"联系"+sector+"（待登记代号）确认")

    def test_separate_orgs_and_mentions(self):
        raw = dict(text="昙溪木岚，昙溪和昙溪", names=[
            dict(name=n,industry="电子") for n in ("昙溪","木岚")])
        result, _ = V.redact_names("",[raw],[],[])
        marker = "电子（待登记代号）"
        self.assertEqual(result[0]["text"],marker+marker+"，"+marker+"和"+marker)

    def test_cache_and_archive_dedup(self):
        from test_interpret import sentence, reply
        start = V._t("2026-12-29T09:00:00+08:00")
        c = dict(id="a",start=start,end=start,rows=[sentence()],title="",chars=12,
                 sha="same",lines=["[09:00] 本人：明早我去送图纸"])
        full = "运输队白丘野望"
        raw = reply(text="通知"+full+"白丘",to=full,names=[dict(name=full,industry="物流")])
        state = {"convs":{}}
        V.update(state,[c],{},[],lambda *_:[raw],12)
        for _ in range(2):
            item = state["convs"]["a"]["items"][0]
            self.assertEqual(item["text"], "通知物流（待登记代号）")
            self.assertEqual(item["to"], "物流（待登记代号）")
            self.assertNotIn("白丘",str(item))
            self.assertEqual(V.update(state,[c],{},[],self.fail,12)["calls"],0)
        V.update(state,[],{},[],self.fail,12)
        self.assertEqual(next(iter(state["archive"]["2026-12-29"].values()))["text"],item["text"])

    def test_old_registry_adjacent_short_and_full(self):
        registry = dict(pending={"雾汀设计公司": "客户", "雾汀": "客户"}, ignored=[])
        item = dict(text="联系雾汀设计公司雾汀")
        clean = V.safe_items([item], registry, [])[0]
        self.assertEqual(clean["text"], "联系客户（待登记代号）")

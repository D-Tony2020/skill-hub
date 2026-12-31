"""条目识别与名单复用，用自编机构和本地历史替身。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))


class OrgMatching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global V
        import voice as V

    def test_default_model(self):
        import sbcommon
        item = dict(text="拜访客户禾隅，随后找杏澜", names=["杏澜"])
        self.assertEqual([r["name"] for r in V.redact_names("", [item], [], [])[1]], ["杏澜"])
        self.assertEqual(sbcommon.DEFAULTS["voice_names"], "model")
        self.assertEqual(len(V.redact_names("", [item], [], [], "both")[1]), 2)
        self.assertEqual([r["name"] for r in V.redact_names("", [item], [], [], "rules")[1]], ["禾隅"])

    def test_protected_fields(self):
        item = dict(text="漫谈客户（待登记代号），客户岑萤", to="客户桐屿", names=["岑萤"])
        for mode in ("model","rules","both"):
            with self.subTest(mode=mode):
                _, rows = V.redact_names("", [item], [], [], mode)
                self.assertEqual([r["name"] for r in rows], [] if mode=="model" else ["桐屿"])
        legacy = dict(text="提交枫梭图纸（待登记代号）", to="枫梭和客户（待登记代号）", refs=[1])
        self.assertEqual(V.redact_names("", [legacy], [], [], "both")[1], [])

    def test_history_and_rebuild_mode(self):
        day = "2026-12-29"
        item = dict(id="r", text="客户铃浦", time="09:00")
        for mode in ("model", "rules", "both"):
            cfg = dict(voice_names=mode)
            with tempfile.TemporaryDirectory() as tmp, patch.object(V,"HOME",Path(tmp)), \
                    patch.object(V,"load_config",return_value=cfg), patch.object(V,"load_state",return_value={"convs":{}}), \
                    patch.object(V,"load_aliases",return_value=[]), patch.object(V,"_history",return_value={day:{"r":item}}):
                V.archive_backfill(Path(tmp),Path(tmp)/"out")
                self.assertEqual("铃浦" in V.load_names()["pending"],mode!="model")
                st = {"convs":{"c":dict(items=[item],date=day)}}
                V.update(st,[],cfg,[],self.fail,12)
                self.assertEqual("铃浦" in st["names_pending"],mode!="model")

    def test_no_implicit_rules(self):
        st = {"convs":{"c":dict(items=[dict(id="a",text="客户禾隅",time="09:00")],date="2026-12-29")}}
        with patch.object(V,"rule_names",side_effect=AssertionError("默认不得启动规则")):
            V.update(st, [], {}, [], self.fail, 12)

    def check_alias(self, full, short, **kw):
        raw = dict(text="请"+short+"尽快复核", names=[dict(name=full,industry="印刷")])
        clean, pending = V.redact_names("", [dict(raw,**kw)], [], [])
        self.assertEqual({r["name"] for r in pending}, {short,full})
        self.assertTrue(all(r["industry"]=="印刷" for r in pending))
        self.assertNotIn(short,str(clean))
        self.assertIn("印刷（待登记代号）",str(clean))

    def test_full_short(self):
        self.check_alias("杭州市雾笛澜智能装备有限公司","雾笛澜")
        self.check_alias("苏州筠帆电子科技股份有限公司","筠帆",text="筠帆色样")
        self.check_alias("南京芦森信禾精密机械有限公司","芦森信")
        self.check_alias("Myrilo Robotics Ltd.","myrilo")
        self.check_alias("西安妙柯实业有限公司","妙柯",text="待寄样",who="妙柯")
        self.check_alias("浙江省宁波市弦栗新材料有限责任公司","弦栗",text="待寄样",to="弦栗")

    def test_longest_prefix(self):
        self.check_alias("澄屿拓棱精工厂","澄屿拓", text="澄屿拓寄样")
        self.check_alias("槐叶灯科技有限公司","槐叶灯", text="槐叶灯科技需要复核")

    def test_no_guess(self):
        for full, text in [("上海漫灯设备有限公司","明日到上海"),
                           ("杭州市漫灯设备有限公司","杭州市内"),
                           ("北京雁绒包装公司","北京客户"),
                           ("数据云梭有限公司","确认数据"),
                           ("客户雁绒有限公司","跟客户确认"),
                           ("电子轻叶有限公司","电子版图纸"),
                           ("蓼云科贸有限公司","蓼的进度"),
                           ("桥苇包装有限公司","未曾提及")]:
            with self.subTest(full=full):
                items, pending = V.redact_names("",[dict(text=text,names=[full])],[],[])
                self.assertEqual(pending,[])
                self.assertEqual(items[0]["text"],text)

    def test_cached_pair(self):
        from test_interpret import sentence, reply
        start = V._t("2026-12-29T09:00:00+08:00")
        c = dict(id="a",start=start,end=start,rows=[sentence()],title="",chars=12,
                 sha="same",lines=["[09:00] 本人：明早我去送图纸"])
        full = "广州白汀自动化有限公司"
        raw = reply(text="白汀色样明日交付",names=[dict(name=full,industry="印刷")])
        st = {"convs":{}}
        V.update(st,[c],{},[],lambda *_:[raw],12)
        self.assertNotIn("白汀",str(st["convs"]))
        st.pop("names_pending",None)
        self.assertEqual(V.update(st,[c],{},[],self.fail,12)["calls"],0)
        self.assertEqual(st["names_pending"],{full:"印刷","白汀":"印刷"})
        self.assertNotIn("白汀",str(st["convs"]))

    def test_mixed_case(self):
        raw = dict(text="vekora通知VEKORA，Vekora寄样",to="vEkOrA",who="VEKORA",
                   due_text="VeKoRa回执后", names=[dict(name="Vekora",industry="电子")])
        result, pending = V.redact_names("",[raw],[],[])
        self.assertNotIn("vekora",str(result).lower())
        self.assertEqual(result[0]["text"].count("电子（待登记代号）"),3)
        self.assertEqual(len(pending),1)

    def test_future_case_variants(self):
        registry = dict(pending={"Wulo":"电子","Wulo Labs":"印刷"},ignored=[])
        later = dict(text="给WULO LABS和wUlo交付，ZEFRIN确认",to="ZEfrin")
        clean = V.safe_items([later], registry, [("Zefrin","ZF")])[0]
        self.assertEqual(clean["text"],"给印刷（待登记代号）和电子（待登记代号）交付，ZF确认")
        self.assertEqual(clean["to"],"ZF")

    def test_ignore_and_restore_case(self):
        st = dict(ignored=["mUliN"], names_pending={"Mulin":"印刷","ZEtRA":"电子"})
        reg = dict(pending={"mulin":"印刷"},ignored=[])
        V.restore_names(st,reg,[("Zetra","ZT")])
        self.assertFalse(reg["pending"])
        item = dict(text="MULIN 和 zetra",names=["Mulin","ZETRA"])
        result, pending = V.redact_names("",[item],[],[("Zetra","ZT")],registry=reg)
        self.assertFalse(pending)
        self.assertEqual(result[0]["text"],"MULIN 和 ZT")

    def test_two_letter_match(self):
        raw = dict(text="mx色样品，MX2等确认",names=["MX"])
        items, _ = V.redact_names("",[raw],[],[])
        self.assertNotIn("mx",str(items).lower())

    def test_compile_inferred_instruction(self):
        prompt = (Path(__file__).resolve().parents[1]/"references/compile-prompt.md").read_text(encoding="utf-8")
        section = prompt.split("### 录音\n", 1)[1].split("\n### ", 1)[0]
        instruction = "- 说话人名字带「（推测）」的，一律按说话人不明处理，句子里可以写「疑似某某」，不能写成那个人说的。"
        self.assertEqual(section.count(instruction+"\n- 说话人不明的承诺不写进台账"),1)

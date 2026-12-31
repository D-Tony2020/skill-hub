"""录音机构提示、相对日期与台账补齐。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


class VoiceFollowup(unittest.TestCase):
    def test_names_instruction(self):
        import voice as V
        self.assertEqual([s for s in V.PROMPT.splitlines() if s.startswith("每条 names")],
                         ["每条 names 列出这件事涉及的所有外部机构（公司、店、队、社、工作室等）的名字原形和行业。只抄名字，不带身份词，如「检测站晴川」写「晴川」。没有后缀、只有两个字、本身是日常词的名字最容易漏，逐条查一遍。泛称如检测站、客户、供应商不是名字，不写。没有填空列表。排除黑湖自身、同事、通用工具和软件厂商。text 提到机构时用名字原形，不用泛称代替。"])

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lake = Path(tmp.name)
        self.day = "2026-12-31"

    def card(self, items, archive=False):
        import voice as V
        path = self.lake / ("voice/archive" if archive else V.DAYS_DIR) / (self.day + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(V.day_bytes(dict(date=self.day, items=items)))
        return path

    def test_spoken_deadlines(self):
        import voice as V
        when = V.datetime.fromisoformat(self.day+"T23:30:00+08:00")
        for expected, phrases in [
                (self.day, "今天 今日 今早 今晚 上午 中午 下午 傍晚 晚上 等下 今天下午三点前"),
                ("2027-01-01", "明天 明早 明晚 明天下午 明天晚上之前"),
                ("2027-01-02", "后天 后天上午"),
                ("", "每天上午 下周下午 周三晚上 星期二下午 周几下午 五月下午 3号下午 今天以后 改天晚上 今天或明天 今晚明早 明天后天 大后天上午 昨天下午")]:
            for phrase in phrases.split():
                with self.subTest(phrase=phrase):
                    raw = dict(text="确认送样清单", kind="承诺", due="", due_text=phrase)
                    item, _ = V.clean_item(raw, when, V._bare(phrase), [])
                    self.assertEqual(item["due"], expected)
                    self.assertEqual(item["due_text"], phrase)

    def test_old_cards_read_only(self):
        import voice as V
        for archive in (True, False):
            path = self.card([dict(id="a", due_text="明晚"), dict(id="b", due="2027-04-06", due_text="下午")], archive)
            before = path.read_bytes()
            for iid, expected in [("a","2027-01-01"), ("b","2027-04-06")]:
                self.assertEqual(V.find_item(self.lake, self.day+"/"+iid)[1]["due"], expected)
            self.assertEqual(path.read_bytes(), before)

    def test_due_guard(self):
        import json
        from unittest.mock import patch
        import brain as B
        import ledger as K
        self.card([dict(id=i, due_text=p) for i,p in zip("abc", ("今晚","明天","下午"))])
        self.card([dict(id="old", due_text="后天")], archive=True)
        repo = self.lake / "repo"
        path = repo / K.COMMITMENTS
        path.parent.mkdir(parents=True)
        def row(n, ids, due="", day="20261231", **kw):
            return dict(id=f"c-{day}-{n:02}", due=due, status="open", owner="松遥", what="提交样稿",
                        evidence=["ev:voice/"+self.day+"/"+i for i in ids], **kw)
        rows = [row(1,"a"), row(2,"ac"), row(3,"ab"), row(4,"a","2027-03-16"),
                row(5,"b",day="20261230"), row(6,"a"), row(7,[]), row(8,"aX"),
                row(9,["old"]), row(10,"b",day="20261230",updated=self.day)]
        rows[5]["evidence"].append("ev:feishu/test")
        lines = [json.dumps(r)+"\r\n" for r in rows]
        original = "".join(lines).encode()
        path.write_bytes(original)
        cfg = dict(voice_fill=False, voice_fix_owner=False)
        with patch.object(B.L,"ACTIVE",self.lake), patch.object(B,"brain_repo",return_value=repo), \
                patch.object(B,"voice_guard_scope",return_value=self.day), patch.object(B,"append_log"), \
                patch.object(B,"_head_text",return_value=original.decode()):
            B.voice_guards(dict(cfg, voice_fill_due=False), self.day)
            self.assertEqual(path.read_bytes(),original)
            result = B.voice_guards(cfg, self.day)
            self.assertEqual(result.get("due_filled"),4)
            self.assertEqual([r["due"] for r in K.load(repo,K.COMMITMENTS)],
                             [self.day,self.day,"","2027-03-16","","","","","2027-01-02","2027-01-01"])
            for idx in range(2,8):
                self.assertEqual(path.read_bytes().splitlines(True)[idx],lines[idx].encode())
            self.assertEqual(B.voice_guards(cfg, self.day)["due_filled"],0)

    def test_unclaimed_ledger_details(self):
        import json
        import voice as V
        import ledger as K
        from unittest.mock import patch
        repo = self.lake / "repo"
        path = repo / K.COMMITMENTS
        path.parent.mkdir(parents=True)
        ev = "ev:voice/"+self.day+"/a"
        missing = "ev:voice/2026-12-01/old"
        self.card([dict(id="a",who="不明",kind="承诺",time="12:00",text="联系样品员")])
        rows = [dict(id=str(i), owner="榆洵", what=what, status="open", evidence=[ref])
                for i,(ref,what) in enumerate([(ev,"不应重复展示"), (missing,"把栎谣和幽潭清单交给青禾"),
                                               (missing,"重复的事项")])]
        path.write_text("".join(json.dumps(r)+"\n" for r in rows))
        now = V.datetime.fromisoformat(self.day+"T11:00:00+08:00")
        with patch.object(V,"load_aliases",return_value=[("栎谣","代号甲")]), \
                patch.object(V,"load_names",return_value=dict(pending={"幽潭":"物流"}, ignored=[])):
            V.render_today(repo,self.lake,now,dict(owner="榆洵"))
        section = (repo/V.TODAY).read_text().split("## 待认领的承诺")[1].split("## ")[0]
        self.assertEqual(section.count(ev),1)
        self.assertEqual(section.count(missing),1)
        self.assertIn("联系样品员",section)
        self.assertIn("归属待核",section)
        self.assertIn("把代号甲和物流（待登记代号）清单交给青禾",section)
        self.assertNotIn("重复",section)

    def test_compile_instructions(self):
        prompt = (Path(__file__).resolve().parents[1] / "references/compile-prompt.md").read_text()
        section = prompt.split("### 录音\n")[1].split("\n### ")[0]
        self.assertIn("""- 录音里说的「今天、今晚、上午、下午、晚上」按录音当天算到期日，「明天」按次日算，填进 `due`，原话留在 `due_text`。
- 本人给自己定的工作安排（类别是「安排」、说话人是本人）有后续要做的，也记进台账，owner 写 {{OWNER}}；只是出席、旁听的行程不记。
- 录音没说是哪个客户，就写「客户未标明」，不按用语猜，也不写进某个项目的卡片。录音条目从现在的卡里退下，只说明重新整理过，不说明那件事不成立：日回顾里已有的内容不因此删掉，除非有新依据推翻。""", section)

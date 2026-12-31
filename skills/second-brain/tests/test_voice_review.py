"""混版录音和编译护栏的离线回归。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from test_interpret import sentence, reply

DAY = "2026-12-11"
EV = "ev:voice/"+DAY+"/v2-a"


class Review(unittest.TestCase):
    def setUp(self):
        global V, B, K
        import voice as V
        import brain as B
        import ledger as K
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lake = self.root/"lake"
        self.repo = self.root/"repo"
        self.path = self.repo/K.COMMITMENTS
        self.path.parent.mkdir(parents=True)
        self.cfg = dict(owner="青柯", _voice_since=DAY)
        self.now = V._t(DAY+"T12:00:00+08:00")
        self.head = ""
        self.append_log = B.append_log
        for p in (patch.object(B.L,"ACTIVE",self.lake), patch.object(V,"HOME",self.root/"local"),
                  patch.object(B,"brain_repo",return_value=self.repo), patch.object(B,"append_log"),
                  patch.object(B,"_head_text",side_effect=lambda *_:self.head)):
            p.start()
            self.addCleanup(p.stop)

    def card(self, folder="days", **kw):
        item = dict(dict(id="v2-a", time="09:00", kind="承诺", who="本人",
                         text="明日送交图纸", due=DAY, redacted=True), **kw)
        path = self.lake/"voice"/folder/(DAY+".json")
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(V.day_bytes(dict(date=DAY,items=[item])))
        return item

    def row(self, **kw):
        return dict(dict(id="c-20261211-01",owner="青柯",updated=DAY,what="明日送交图纸",
                         status="open",due=DAY,evidence=[EV]),**kw)

    def conv(self, *rows):
        text = "".join(s["text"] for s in rows)
        return dict(id="one", start=self.now, end=self.now, rows=list(rows), title="", chars=len(text),
                    sha=V.digest(text), lines=["[09:00] 本人："+text])

    def test_output_names(self):
        name = "晴琅"
        with patch.object(V,"load_aliases",return_value=[("星沚","代乙")]), \
                patch.object(B,"load_aliases",return_value=[("星沚","代乙")]), \
                patch.object(V,"load_names",return_value=dict(pending={name:"印刷"},ignored=[])):
            self.card(text="联系晴琅和星沚", to=name, due_text=name)
            B.fill_voice(self.repo,self.cfg,DAY)
            self.card(text="联系晴琅和星沚",who="不明",redacted=False)
            V.render_today(self.repo,self.lake,self.now,self.cfg)
            for rel in (V.TODAY,K.COMMITMENTS,"evidence/refs.jsonl"):
                body = (self.repo/rel).read_text()
                self.assertNotIn(name,body)
                self.assertNotIn("星沚",body)
            self.assertIn("代乙",(self.repo/V.TODAY).read_text())
            self.card(who=name,to="星沚")
            self.path.write_text(json.dumps(self.row(to=name),ensure_ascii=False)+"\n")
            B.fix_voice_owners(self.repo,self.cfg)
            self.assertNotIn(name,self.path.read_text())
            self.assertNotIn("星沚",self.path.read_text())

    def test_replacement_similarity(self):
        self.cfg["voice_match_replacement"] = True
        self.card("archive", replaced_by=["new"])
        for time, text, expected in [("09:03","重新盘点仓库","本人"), ("09:02","重新盘点仓库","本人"),
                                     ("11:00","明日送交图纸","本人"), ("09:02","明日送交图纸给仓库","云泉")]:
            self.card(id="new",time=time,text=text,who="云泉")
            self.assertEqual(V.reminder_item(self.lake,EV,self.cfg)["who"],expected)
        self.card(id="new",time="15:00",text="重新盘点仓库",who="云泉")
        self.assertEqual(V.reminder_item(self.lake,EV,dict(self.cfg,voice_match_replacement=False))["who"],"本人")

    def test_restore_owner(self):
        self.card(who="荷方",to="本人")
        self.path.write_text(json.dumps(self.row(to="荷方"))+"\n")
        self.assertEqual(B.fix_voice_owners(self.repo,self.cfg),1)
        auto = self.path.read_text()
        self.card(who="本人",to="云溪")
        self.assertEqual(B.fix_voice_owners(self.repo,dict(self.cfg,voice_restore_owner=False)),0)
        self.assertEqual(B.fix_voice_owners(self.repo,self.cfg),1)
        row = K.load(self.repo,K.COMMITMENTS)[0]
        self.assertEqual((row["owner"],row["to"]),("青柯","云溪"))
        for change in [dict(owner="人工指定"),dict(to="另一个人"),
                       dict(evidence=[EV,"ev:granola/a"])]:
            self.path.write_text(json.dumps(dict(json.loads(auto),**change))+"\n")
            self.assertEqual(B.fix_voice_owners(self.repo,self.cfg),0)

    def test_speaker_after_reassignment(self):
        for enabled,expected in [(True,"本人"), (False,"不明")]:
            state = dict(convs={})
            cfg = dict(voice_current_speaker=enabled)
            first = sentence(isMe=False,speakerName="荷方")
            V.update(state,[self.conv(first)],cfg,[],lambda *_:[reply(who="荷方")],10)
            for _ in range(2):
                V.update(state,[self.conv(sentence())],cfg,[],self.fail,10)
                self.assertEqual(V.build_day(state,DAY)["items"][0]["who"],expected)

    def test_numbered_speakers(self):
        for name in ("说话人1","说话人 2","声音 3"):
            self.card(who=name)
            self.assertFalse(V.verified(self.row(owner=name),self.lake,self.cfg))
            self.assertEqual(V.corrected_owner(self.row(),self.lake,self.cfg),"不明")
            self.assertIn(EV,str(V.unclaimed(self.lake,self.now.date(),self.cfg)))
            self.assertEqual(B.fill_voice(self.repo,self.cfg,DAY)["added"],0)
            self.assertTrue(V.verified(self.row(owner=name),self.lake,dict(self.cfg,voice_numbered_unknown=False)))

    def test_rescan_since(self):
        self.cfg["voice_rescan"] = True
        self.card(who="不明")
        B.save_status(voice_guard_since=DAY)
        self.assertEqual(B.voice_guards(self.cfg,DAY)["added"],0)
        self.card()
        later="2026-12-14"
        self.assertEqual(B.voice_guards(dict(self.cfg,voice_rescan=False),later)["added"],0)
        self.assertEqual(B.voice_guards(self.cfg,later)["added"],1)
        self.assertEqual(B.voice_guards(self.cfg,later)["added"],0)
        self.assertEqual(K.load(self.repo,K.COMMITMENTS)[0]["updated"],later)

    def test_old_new_state(self):
        for enabled in (True, False):
            state = dict(convs={})
            cfg = dict(voice_merge_legacy=enabled)
            c = self.conv(sentence())
            V.update(state,[c],cfg,[],lambda *_:[reply()],10)
            prev = state["convs"]["one"]
            new = prev["items"][0]["id"]
            prev.pop("keys")
            prev["items"] = [dict(prev["items"][0],id="0900-abc12345",text="明日，送交图纸。")]
            V.update(state,[self.conv(sentence())],cfg,[],self.fail,10)
            items = V.build_day(state,DAY)["items"]
            self.assertEqual(len(items),1 if enabled else 2)
            if enabled:
                self.assertEqual(items[0]["id"],new)
                self.assertEqual(state["archive"][DAY]["0900-abc12345"]["replaced_by"],[new])
                V.update(state,[self.conv(sentence(isMe=False,speakerName="紫亭"))],cfg,[],self.fail,10)
                self.assertEqual([i["who"] for i in V.build_day(state,DAY)["items"]],["紫亭"])

    def test_colleague_collision(self):
        raw = reply(text="请同事葵苑联系客户葵苑", names=[dict(name="葵苑",industry="印刷")])
        registry = dict(pending={},ignored=[])
        result, pending = V.redact_names("",[raw],[],[],registry=registry)
        self.assertEqual(result[0]["text"],"请同事葵苑联系客户印刷（待登记代号）")
        self.assertEqual(len(pending),1)
        self.assertEqual(V.safe_items([raw],registry,[])[0]["text"],result[0]["text"])
        self.assertFalse(V.redact_names("",[dict(raw,text="请同事葵苑确认")],[],[])[1])
        st = dict(convs={})
        V.update(st,[self.conv(sentence())],dict(voice_local_colleague=False),[],lambda *_:[raw],10)
        self.assertEqual(V.build_day(st,DAY)["items"][0]["text"],raw["text"])

    def test_shallow_history(self):
        import subprocess
        def git(*args):
            subprocess.run(["git","-c","user.name=Test","-c","user.email=test@example.org",*args],
                           cwd=self.lake,check=True,capture_output=True)
        self.lake.mkdir()
        git("init","-q")
        for iid in ("absent","v2-a","next"):
            self.card(id=iid)
            git("add",".")
            git("commit","-qm",iid)
        clone = self.root/"clone"
        git("clone","--depth=2",self.lake.as_uri(),str(clone))
        self.assertTrue(V.find_item(clone,DAY+"/v2-a",self.cfg))
        self.assertIsNone(V.find_item(clone,DAY+"/absent",self.cfg))
        self.assertIsNone(V.find_item(clone,DAY+"/v2-a",dict(self.cfg,voice_shallow_history=False)))

    def test_resegment(self):
        for raw in [reply(fragment="明早我去送图纸"),reply(fragment="不存在的片段"),None]:
            st = dict(convs={})
            V.update(st,[self.conv(sentence(text="好啊明早我去送图纸"))],{},[],lambda *_:[raw] if raw else [],10)
            before = V.build_day(st,DAY)["items"]
            for _ in range(2):
                rows = [sentence(id="s",text="好啊"),sentence(id="t",isMe=False,speakerName="秋穗")]
                result = V.update(st,[self.conv(*rows)],{},[],self.fail,10)
                self.assertEqual(result["calls"],0)
                expected = [dict(before[0],who="秋穗")] if raw and raw["fragment"].startswith("明早") else before
                self.assertEqual(V.build_day(st,DAY)["items"],expected)
        st = dict(convs={})
        V.update(st,[self.conv(sentence())],{},[],lambda *_:[reply()],10)
        split = self.conv(sentence(text="明早"),sentence(id="t",text="我去送图纸"))
        self.assertEqual(V.update(st,[split],dict(voice_resegment=False),[],lambda *_:[],10)["calls"],1)

    def test_legacy_card_claim_only(self):
        legacy = dict(id="0900-a12b3456",time="09:00",kind="承诺",scope="工作",
                      text="给晨栎印务寄样",to="晨栎印务",who="本人")
        path = self.lake/V.DAYS_DIR/(DAY+".json")
        path.parent.mkdir(parents=True)
        for item in [legacy,dict(legacy,legacy=True,redacted=True)]:
            path.write_bytes(V.day_bytes(dict(date=DAY,items=[item])))
            self.assertEqual(B.fill_voice(self.repo,self.cfg,DAY)["added"],0)
            V.render_today(self.repo,self.lake,self.now,self.cfg)
            text = (self.repo/V.TODAY).read_text()
            self.assertIn("本人说的，还没进台账",text)
            self.assertIn(legacy["id"],text)
            self.assertNotIn("晨栎",text)
        self.assertEqual(B.fill_voice(self.repo,dict(self.cfg,voice_hold_legacy=False),DAY)["added"],1)
        V.render_today(self.repo,self.lake,self.now,self.cfg)
        self.assertNotIn("本人说的，还没进台账",(self.repo/V.TODAY).read_text())

    def test_legacy_sentence_owner(self):
        for other, first, enabled, expected in [
                ("我今天寄出绿色样品","午饭还没吃",True,"不明"),
                ("我今天寄出绿色样品","午饭还没吃",False,"本人"),
                ("我今天寄出绿色样品","寄出绿色样品",True,"本人"),
                ("已下单","午饭还没吃",True,"本人")]:
            rows = [sentence(text=first),sentence(id="b",text=other,isMe=False,speakerName="稻禾")]
            c = self.conv(*rows)
            item = dict(id="0900-bafefed0",time="09:00",kind="承诺",who="本人",text="寄出绿色样品")
            st = dict(convs=dict(one=dict(items=[item],date=DAY,sha=c["sha"])))
            for _ in range(2):
                V.update(st,[self.conv(*rows)],dict(voice_legacy_anchor=enabled),[],self.fail,10)
                self.assertEqual(V.build_day(st,DAY)["items"][0]["who"],expected)

    def test_migrated_output_recipient(self):
        src = dict(id="0900-abc12345",time="09:00",kind="承诺",scope="工作",
                   who="本人",text="给秋野印务寄样",to="秋野印务",due_text="秋野印务答复前")
        c = self.conv(sentence(text="我今天给秋野印务寄样"))
        st = dict(convs=dict(one=dict(date=DAY,items=[src],sha=c["sha"])))
        V.update(st,[c],self.cfg,[],self.fail,10)
        card = V.build_day(st,DAY)["items"][0]
        self.assertNotIn("秋野印务",str(card))
        self.assertTrue(card["legacy"])
        self.assertIn("秋野印务",str(st["sentences"]))
        V.update(st,[self.conv(*c["rows"])],self.cfg,[("秋野印务","代甲")],self.fail,10)
        self.assertIn("代甲",V.build_day(st,DAY)["items"][0]["text"])

    def test_disjoint_legacy_git(self):
        self.cfg["voice_match_replacement"] = True
        old_id = "0900-1a2b3c4d"
        new_id = "0900-abcdef12"
        old = dict(id=old_id, time="09:00", kind="承诺", who="本人", text="寄出蓝色样品",
                   replaced_by=[new_id],location="old-blob")
        with patch.object(V,"_history",return_value={DAY:{old_id:old}}):
            ev = "ev:voice/"+DAY+"/"+old_id
            self.card(id=new_id,redacted=False,who="紫禾",text="核对红色清单")
            self.assertEqual(V.reminder_item(self.lake,ev,self.cfg)["who"],"本人")
            self.card(id=new_id,redacted=False,who="紫禾",text="明早寄出蓝色样品")
            self.assertEqual(V.reminder_item(self.lake,ev,self.cfg)["who"],"紫禾")

    def test_due_write_protects_card_text(self):
        self.card()
        self.path.write_text(json.dumps(self.row(what="提交杏湾样品",due=""))+"\n")
        with patch.object(V,"load_aliases",return_value=[("杏湾","代乙")]):
            self.assertEqual(B.fill_voice_due(self.repo,self.cfg),1)
        self.assertIn("代乙",self.path.read_text())

    def test_manual_change_from_head(self):
        self.card(who="紫禾")
        self.head=json.dumps(self.row(to="秋眠"))+"\n"
        self.path.write_text(json.dumps(self.row(to="巷语"))+"\n")
        self.assertEqual(B.fix_voice_owners(self.repo,self.cfg),0)

    def test_old_cache_resegment(self):
        st = dict(convs={})
        V.update(st,[self.conv(sentence(text="好的明早我去送图纸"))],{},[],lambda *_:[reply()],10)
        entry = next(iter(st["sentences"].values()))["entries"][0]
        entry.pop("local_fragment",None)
        split = self.conv(sentence(text="好的"),sentence(id="other",isMe=False,speakerName="香池"))
        V.update(st,[split],{},[],self.fail,10)
        self.assertEqual(V.build_day(st,DAY)["items"][0]["who"],"香池")

    def test_claim_legacy_since_even_before_today_window(self):
        self.card(id="0900-1a2b3c4d",redacted=False)
        self.assertIn("本人说的，还没进台账",str(V.unclaimed(
            self.lake,K._day("2026-12-31"),self.cfg)))

    def test_resegment_without_model_fragment_in_card(self):
        state = dict(convs={})
        V.update(state,[self.conv(sentence())],{},[],lambda *_:[reply()],10)
        split = self.conv(sentence(text="明早"),sentence(id="t",text="我去送图纸"))
        V.update(state,[split],{},[],self.fail,10)
        self.assertEqual(V.build_day(state,DAY)["items"][0]["who"],"不明")
        self.assertNotIn("明早我去送图纸",str(V.build_day(state,DAY)))

    def test_manual_switches(self):
        self.card(who="荷方")
        self.assertEqual(V.corrected_owner(self.row(manual=True),self.lake,self.cfg),None)
        self.assertEqual(V.corrected_owner(self.row(evidence=[EV,"ev:granola/a"]),self.lake,self.cfg),None)
        with patch.object(V,"load_aliases",return_value=[("杏湾","代乙")]):
            self.assertEqual(V.output_filter(self.repo,dict(self.cfg,voice_output_names=False))("杏湾"),"杏湾")

    def test_numbered_not_in_mixed_reminders_or_recipients(self):
        mixed = self.row(owner="声音 3",evidence=[EV,"ev:granola/a"])
        self.assertFalse(V.reminder_rows([mixed],self.lake,self.cfg))
        self.card(to="说话人 2")
        self.assertEqual(B.fill_voice(self.repo,self.cfg,DAY)["added"],1)
        self.assertEqual(K.load(self.repo,K.COMMITMENTS)[0]["to"],"不明")
        self.assertEqual(V.corrected_recipient(self.row(),"青柯",self.lake,self.cfg),"不明")

    def test_colleague_switch_on_archive(self):
        with patch.object(V,"load_config",return_value=dict(voice_local_colleague=False)), \
                patch.object(V,"_history",return_value={DAY:{"a":dict(id="a",text="同事杏湾来访",redacted=True)}}), \
                patch.object(V,"load_state",return_value={"convs":{}}):
            V.save_names(dict(pending={"杏湾":"印刷"},ignored=[]))
            V.archive_backfill(self.lake,self.root/"out")
            self.assertNotIn("杏湾",(self.root/"out"/(DAY+".json")).read_text())

    def test_v2_alphabet(self):
        st = {"convs": {}}
        with patch.object(V, "digest", return_value="0123456789abcdef01234567"):
            s = dict(key="k", cell=dict(entries=[], slots={}, origin=DAY), ambiguous=False, sha="s")
            entry = dict(item=dict(kind="承诺"), fragment="phrase")
            V.allocate(s, [entry])
        self.assertEqual(entry["item"]["id"], "v2-abcdefghijklmnopabcdefgh")
        V.update(st,[self.conv(sentence())],{},[],lambda *_:[reply()],10)
        self.assertRegex(V.build_day(st,DAY)["items"][0]["id"], r"^v2-[a-p]{24}$")

    def test_auto_tracks_only_people(self):
        self.card(who="荷方",to="本人")
        self.path.write_text(json.dumps(self.row(to="荷方"))+"\n")
        B.fix_voice_owners(self.repo,self.cfg)
        row = json.loads(self.path.read_text())
        self.assertEqual(row["voice_auto"], {"owner":"荷方","to":"青柯"})
        self.card(who="本人",to="云溪")
        self.head = self.path.read_text()
        row.update(due="2026-12-20",what="人工补充细节")
        self.path.write_text(json.dumps(row)+"\n")
        self.assertEqual(B.fix_voice_owners(self.repo,self.cfg),1)
        current = json.loads(self.path.read_text())
        self.assertEqual(current["voice_auto"],{"owner":"青柯","to":"云溪"})
        self.assertEqual(current["due"],"2026-12-20")

    def test_only_original_restores_self(self):
        self.cfg["voice_match_replacement"] = True
        row = self.row(owner="荷方",to="青柯",voice_auto=dict(owner="荷方",to="青柯"))
        for targets in ([], ["new"]):
            self.card("archive",replaced_by=targets)
            self.card(id="new")
            self.assertIsNone(V.corrected_owner(row,self.lake,self.cfg))
            self.assertFalse(V.verified(row,self.lake,self.cfg))
        self.card()
        self.assertEqual(V.corrected_owner(row,self.lake,self.cfg),"青柯")

    def test_strict_replacement(self):
        self.cfg["voice_match_replacement"] = True
        old = self.card("archive",replaced_by=["b"])
        for change in [dict(time=""),dict(kind="安排"),dict(time="09:03"),
                       dict(text="明日送交图纸的电子文档备份"),dict(text="整理样品清单")]:
            self.card(id="b",who="荷方",**change)
            self.assertEqual(V.reminder_item(self.lake,EV,self.cfg)["id"],old["id"])
        self.assertEqual(V.text_overlap("今天交图纸","今天交图纸然后去开会"),.5)

    def test_exact_one_to_one(self):
        for legacy, modern, count in [(["发甲箱图纸"],["发乙箱图纸"],2),
                                      (["明早发送甲箱图纸","明早发送乙箱图纸"],["明早发送甲箱图纸"],2),
                                      (["寄样","寄样"],["寄样"],3),(["寄样"],["寄样","寄样"],3)]:
            entries = [dict(item=dict(id=f"{prefix}{n}",time="09:00",kind="承诺",text=text),legacy=old)
                       for old,prefix,group in [(True,"old",legacy),(False,"v2-",modern)]
                       for n,text in enumerate(group)]
            row = dict(minute="09:00",cell=dict(entries=entries))
            V.merge_legacy([row])
            self.assertEqual(len(row["cell"]["entries"]),count)

    def test_mixed_archive_privacy(self):
        self.cfg["voice_merge_legacy"] = True
        st = dict(convs={})
        text = "给莹湾印务寄样"
        V.update(st,[self.conv(sentence())],self.cfg,[],lambda *_:[reply(text=text)],10)
        prev = st["convs"]["one"]
        prev.pop("keys")
        prev["items"] = [dict(id="0900-abc12345",kind="承诺",scope="工作",time="09:00",
                              text=text,who="本人",to="莹湾印务")]
        V.update(st,[self.conv(sentence())],self.cfg,[],self.fail,10)
        archived = V.merge_archive([],st["archive"][DAY].values(),dict(pending={},ignored=[]),[])
        self.assertNotIn("莹湾",str(archived))
        self.assertFalse(archived[0].get("redacted"))
        self.assertTrue(archived[0]["replaced_by"])

    def test_replacement_respects_manual_rows_both_directions(self):
        self.cfg["voice_match_replacement"] = True
        for reverse in (False,True):
            self.card("archive",replaced_by=["v2-b"])
            self.card(id="v2-a" if reverse else "v2-b",text="明日送交图纸给仓库")
            if reverse:
                self.card("archive",id="v2-b",replaced_by=[])
                archive=self.lake/"voice/archive"/(DAY+".json")
                items=json.loads(archive.read_text())["items"]
                items.append(dict(items[0],id="v2-a",replaced_by=["v2-b"]))
                archive.write_bytes(V.day_bytes(dict(date=DAY,items=items)))
            row=self.row(owner="荷方",owner_manual=True,evidence=[EV[:-1]+"b" if reverse else EV])
            self.path.write_text(json.dumps(row)+"\n")
            self.assertEqual(B.fill_voice(self.repo,self.cfg,DAY),dict(added=0,merged=0))
            self.assertEqual(self.path.read_text(),json.dumps(row)+"\n")

    def test_reuse_fragment_must_be_unique_in_one_sentence(self):
        phrase = "今天寄出蓝色样品"
        for texts in [["今天寄出","蓝色样品"],["今天","寄出蓝","色样品"],[phrase,phrase]]:
            st=dict(convs={})
            V.update(st,[self.conv(sentence(text="".join(texts)))],{},[],lambda *_:[reply(fragment=phrase)],10)
            prev=V.build_day(st,DAY)["items"][0]
            self.assertEqual(prev["who"],"本人")
            for _ in range(2):
                rows=[sentence(id=str(i),text=t) for i,t in enumerate(texts)]
                self.assertEqual(V.update(st,[self.conv(*rows)],{},[],self.fail,10)["calls"],0)
                self.assertEqual(V.build_day(st,DAY)["items"],[dict(prev,who="不明")])

    def test_legacy_unknown_private_recipient(self):
        for who in ["不明","说话人 1","云方（推测）"]:
            self.card(id="0900-1122aabb",who=who,text="去霁谷印务校样",to="霁谷印务",redacted=False)
            for offset in (0,1):
                V.render_today(self.repo,self.lake,self.now+V.timedelta(days=offset),self.cfg)
                doc=(self.repo/V.TODAY).read_text()
                self.assertNotIn("霁谷",doc)
                self.assertGreaterEqual(doc.count("去收件人待核校样"),2)

    def deny(self,*words):
        path = self.repo/".brain/redact.yml"
        path.parent.mkdir(exist_ok=True)
        path.write_text("deny_patterns: "+json.dumps(words,ensure_ascii=False)+"\n")

    def test_blocked_ledger_and_today(self):
        self.deny("松栗试制")
        self.card(text="提交松栗试制报告")
        (self.repo/"evidence").mkdir()
        out = self.finish()
        self.assertEqual(out["status"],"ok",out)
        self.assertFalse(self.path.exists())
        self.assertGreaterEqual(out["voice"]["output_blocked"],2)
        doc = (self.repo/V.TODAY).read_text()
        self.assertNotIn("松栗试制",doc)
        section = doc.split("## 待认领的承诺")[1].split("## ")[0]
        self.assertIn("（内容已遮挡，见录音卡） ← "+EV,section)
        self.assertGreaterEqual(doc.count(EV),2)

    def finish(self):
        B.git(self.repo,"init","-q")
        if (self.repo/".brain").is_dir():
            B.git(self.repo,"add",".brain")
            B.git(self.repo,"-c","user.name=Test","-c","user.email=test@example.org","commit","-qm","rules")
        runs = self.root/"runs"
        (runs/DAY).mkdir(parents=True,exist_ok=True)
        (runs/DAY/"manifest.json").write_text('{"mode":"new"}')
        cfg = dict(B.load_config(), **self.cfg)
        with patch.object(B,"append_log",self.append_log), patch.object(B,"now_bj",return_value=self.now), patch.object(B,"RUNS",runs), \
                patch.object(B,"commit",return_value={"status":"ok"}):
            return B.cloud_finish(cfg,DAY,push=False)

    def test_blocked_reference_keeps_id(self):
        self.deny("本人承诺")
        self.card()
        out=self.finish()
        self.assertEqual(out["status"],"ok",out)
        ref=K.load(self.repo,"evidence/refs.jsonl")[0]
        self.assertEqual((ref["ev"],ref["note"]),(EV,"（内容已遮挡，见录音卡）"))
        self.assertEqual(out["voice"]["output_blocked"],1)

    def test_model_content_still_fails(self):
        self.deny("松栗试制")
        self.card()
        (self.repo/"README.md").write_text("松栗试制")
        out=self.finish()
        self.assertEqual(out["step"],"validate")
        self.assertIn("README.md",str(out["errors"]))

    def test_blocked_owner_and_due_writes(self):
        self.deny("紫柚","2027-01-05")
        self.card(who="紫柚",due="2027-01-05")
        original=json.dumps(self.row(due=""))+"\n"
        self.path.write_text(original)
        result=B.voice_guards(self.cfg,DAY)
        self.assertEqual(self.path.read_text(),original)
        self.assertEqual(result["output_blocked"],2)

    def test_phone_and_identity(self):
        for text in ("寄送至"+"138"+"0"*8,"核对"+"3"*18,"密"+"码为"+"示例占位文字"):
            self.card(text=text)
            out=self.finish()
            self.assertEqual(out["status"],"ok",out)
            self.assertFalse(self.path.exists())
            self.assertIn("（内容已遮挡，见录音卡）",(self.repo/V.TODAY).read_text())

    def test_retired_label_cannot_become_owner(self):
        row = self.row(owner="荷方",to="青柯",voice_auto=dict(owner="荷方",to="青柯"))
        for who in ("青柯","主人"):
            self.card("archive",who=who)
            self.assertIsNone(V.corrected_owner(row,self.lake,self.cfg))

    def test_mask_embedded_arrow(self):
        self.deny("青枳试制")
        self.card(text="出样 ← 青枳试制")
        result=self.finish()
        self.assertEqual(result["status"],"ok",result)
        doc=(self.repo/V.TODAY).read_text()
        self.assertNotIn("青枳试制",doc)
        self.assertIn("（内容已遮挡，见录音卡） ← "+EV,doc)

    def test_alias_guard_on_unconverted_text(self):
        self.deny("绝不命中")
        (self.repo/".brain/local").mkdir()
        (self.repo/".brain/local/aliases.yml").write_text("customers:\n  代乙: 昼澜纸业\n")
        self.cfg.update(voice_output_names=False)
        self.card(text="给昼澜纸业交样")
        result=self.finish()
        self.assertEqual(result["status"],"ok",result)
        self.assertFalse(self.path.exists())
        self.assertNotIn("昼澜纸业",(self.repo/V.TODAY).read_text())

    def test_conflicting_today_metadata(self):
        self.deny("me-today")
        self.card(text="寄出纸样")
        result = self.finish()
        self.assertEqual(result["status"], "ok", result)
        self.assertGreater(result["voice"]["output_blocked"], 0)
        self.assertFalse((self.repo/V.TODAY).exists())

    def test_conflicting_reference_keeps_previous_page(self):
        self.deny("ev:voice/")
        self.card(text="寄出纸样")
        result = self.finish()
        self.assertEqual(result["status"], "ok", result)
        self.assertGreater(result["voice"]["output_blocked"], 0)
        self.assertFalse((self.repo/V.TODAY).exists())

    def defaults(self):
        from sbcommon import DEFAULTS
        return dict(DEFAULTS, **self.cfg)

    def test_default_retired_owner(self):
        cfg = self.defaults()
        self.card("archive", who="荷方", replaced_by=["v2-b"])
        self.card(id="v2-b")
        self.assertEqual(V.corrected_owner(self.row(), self.lake, cfg), "荷方")
        self.assertTrue(cfg["voice_restore_owner"])

    def test_default_fill_from_compile_date(self):
        cfg = self.defaults()
        item = self.card()
        for day in ("2026-12-12", "2026-12-13"):
            copy = dict(item, id="v2-"+day, text="寄样"+day, due=day)
            (self.lake/V.DAYS_DIR/(day+".json")).write_bytes(V.day_bytes(dict(date=day, items=[copy])))
        B.fill_voice(self.repo, cfg, "2026-12-12")
        rows = K.load(self.repo, K.COMMITMENTS)
        self.assertCountEqual([r["due"] for r in rows], ["2026-12-12", "2026-12-13"])

    def check_changed_id(self, old, new, automatic):
        cfg = self.defaults()
        self.card("archive", who="荷方", text=old, replaced_by=["v2-b"])
        self.card(id="v2-b", text=new)
        row = self.row(owner="荷方", what=old)
        if automatic:
            row["voice_auto"] = V.owner_stamp(row)
        self.path.write_text(json.dumps(row)+"\n")
        B.fix_voice_owners(self.repo, cfg)
        B.fill_voice(self.repo, cfg, DAY)
        rows = K.load(self.repo, K.COMMITMENTS)
        reminders = V.reminder_rows(rows, self.lake, cfg)
        self.assertCountEqual([(r["owner"], r["what"], r["evidence"]) for r in reminders],
                              [("荷方", old, [EV]), ("青柯", new, [EV[:-1]+"b"])])

    def test_default_r3_different_boxes(self):
        self.check_changed_id("寄出蓝色样品甲箱", "寄出蓝色样品乙箱", False)

    def test_default_r7_reassigned_and_renumbered(self):
        self.check_changed_id("寄出蓝色样品", "寄出蓝色样品到仓库", True)

    def test_default_r6_same_summary_different_recipient(self):
        cfg = self.defaults()
        state = dict(convs={})
        first = sentence(text="我今天给石舟寄蓝色样品")
        second = sentence(id="t", text="我今天给米帆寄蓝色样品", isMe=False, speakerName="荷方")
        answer = reply(fragment=first["text"], text="寄出蓝色样品", to="石舟")
        V.update(state, [self.conv(first)], cfg, [], lambda *_: [answer], 10)
        prev = state["convs"]["one"]
        prev.pop("keys")
        modern = prev["items"][0]
        legacy = dict(modern, id="0900-abc12345", who="荷方", to="米帆")
        prev["items"] = [dict(modern, id="0900-def12345", text="给石舟寄出蓝色样品"), legacy]
        mixed = self.conv(first, second)
        prev["sha"] = mixed["sha"]
        V.update(state, [mixed], cfg, [], self.fail, 10)
        day = V.build_day(state, DAY)
        items = V._items(day)
        for item in (modern, legacy):
            self.assertEqual(items.get(item["id"], {}).get("to"), item["to"])
            self.assertEqual(items[item["id"]]["who"], item["who"])
        path = self.lake/V.DAYS_DIR/(DAY+".json")
        path.parent.mkdir(parents=True)
        path.write_bytes(V.day_bytes(day))
        row = self.row(owner="荷方", to="米帆", what=legacy["text"], evidence=[V.ev_of(DAY, legacy)])
        self.assertEqual(V.reminder_rows([row], self.lake, cfg), [row])

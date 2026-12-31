"""固定种子，在同一个临时知识仓逐日执行收尾、校验和本地提交。"""
import os
import random
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


class VoiceSeason(unittest.TestCase):
    def test_daily_finishes(self):
        import brain as B
        import voice as V
        import sbcommon as S

        rng = random.Random(430052)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, lake, runs = root/"repo", root/"lake", root/"runs"
            (repo/".brain").mkdir(parents=True)
            (lake/V.DAYS_DIR).mkdir(parents=True)
            aliases = lake/"aliases.yml"
            aliases.write_text("customers:\n  代丙: 秋城纸业\n", encoding="utf-8")
            (repo/".brain/redact.yml").write_text('deny_patterns: ["桃杏试制", "机密批次"]\n', encoding="utf-8")
            B.git(repo,"init","-q")
            B.git(repo,"add",".")
            B.git(repo,"-c","user.name=Test","-c","user.email=test@example.org","commit","-qm","rules")
            cfg = dict(S.DEFAULTS, owner="穗宁",brain_repo=str(repo),lake_home=str(root/"db"),
                       feishu_kb_home=str(root/"kb"))
            start = V._t("2026-01-01T18:00:00+08:00")
            words = ["桃杏试制","机密批次","秋城纸业","临溪","核对图纸","安排寄样","确认工期"]
            days = max(30, int(os.environ.get("SECOND_BRAIN_SEASON_DAYS", "30")))
            first_month = []
            denied_days = 0
            with patch.object(B.L,"ACTIVE",lake), patch.object(B,"RUNS",runs), \
                    patch.object(V,"HOME",root/"voice"), patch.dict(os.environ,BRAIN_ALIASES=str(aliases)):
                V.save_names(dict(pending={"临溪":"物流"},ignored=[]))
                for n in range(days):
                    now = start + timedelta(days=n)
                    day = now.date().isoformat()
                    items = []
                    for i in range(2):
                        old = (n+i)%2
                        word = rng.choice(words)
                        item = dict(kind=rng.choice(["承诺","承诺","安排"]),scope="工作",time="09:00",
                                    who=rng.choice(["本人","本人","不明","香榆"]),text=f"{word}第{n+1}次",
                                    to=rng.choice(["","秋城纸业","临溪"]),due=day)
                        if old:
                            item["id"] = f"0900-{rng.getrandbits(32):08x}"
                        else:
                            item.update(id="v2-"+"".join(rng.choices("abcdefghijklmnop",k=24)),redacted=True)
                        items.append(item)
                    (lake/V.DAYS_DIR/(day+".json")).write_bytes(V.day_bytes(dict(date=day,items=items)))
                    (runs/day).mkdir(parents=True)
                    (runs/day/"manifest.json").write_text('{"mode":"new"}')
                    with patch.object(B,"now_bj",return_value=now):
                        result = B.cloud_finish(cfg,day,push=False)
                    self.assertEqual(result["status"],"ok",(day,result))
                    self.assertTrue(result["brain"]["committed"],day)
                    if n < 30:
                        first_month.append((repo/V.TODAY).read_text(encoding="utf-8"))
                        if any(item["text"].startswith(("桃杏试制", "机密批次")) for item in items):
                            denied_days += 1
                            self.assertGreater(result["voice"]["output_blocked"], 0, day)
                self.assertGreater(denied_days, 0)
                pages = "\n".join(first_month)
                for marker in ("/0900-", "/v2-", "代丙", "物流（待登记代号）", "（内容已遮挡，见录音卡）"):
                    self.assertIn(marker, pages, marker)
                self.assertTrue(B.K.load(repo,B.K.COMMITMENTS))

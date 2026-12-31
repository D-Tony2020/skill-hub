"""第二大脑的时间账：承诺台账、现状台账、过期扫描（0.7.0 起）。

原则和 guards.py 一样：编译 Agent 管内容，这里的代码管时间。模型不会自己记得"今天哪件事到期了"，
所以到期、逾期、过期都由代码按日期算，写进编译输入和 now.md，Agent 只负责判断和改写。

两份台账都是一行一条的 JSONL，放在知识仓库里：
- me/commitments.jsonl   承诺：谁答应谁做什么、哪天到期、做完没有。只有明说的日期才填 due
- state.jsonl            现状：容易变的几个状态，按 key（<项目>/<槽位>）取值，同一个 key 只有一条现行值；
                         被取代的那条不删，补 valid_to 和 superseded_by，能查回任何一天的说法
now.md 里 AUTO_START 和 AUTO_END 之间的「到期提醒」由 refresh_now() 生成，不要手改。
"""
from __future__ import annotations

import difflib
import json
import re
from datetime import date as Date, datetime, timedelta
from pathlib import Path

import guards as G

COMMITMENTS = "me/commitments.jsonl"
STATE = "state.jsonl"
AUTO_START, AUTO_END = "<!-- auto:due -->", "<!-- /auto:due -->"
STATUSES = ("open", "done", "dropped")
SLOTS = ("阶段", "负责人", "下个节点", "商务", "在用情况")
SOON_DAYS = 3            # 几天内到期算"快到期"
CARD_STALE_DAYS = 10     # 进行中的项目卡多少天没更新算过期
ROW_STALE_DAYS = 7       # now.md 表格「截至」列多少天算过期
REVIEW_DAYS = 7          # 写了（复核 MM-DD：……）之后几天内不再提
STATUS_CELL_MAX = 200    # index.md 项目表「状态」一格的字数，超过就是在当流水账写
DUE_SHOW = 12            # now.md 到期提醒最多列几条

EV = re.compile(r"ev:[A-Za-z0-9_\-]+/[^\s、，。；：（）)\"|]+")
EV_OK = re.compile(r"^ev:[a-z]+/\S+$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------- 读写 ----------------

def _day(s) -> Date | None:
    try:
        return datetime.strptime(str(s or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_jsonl(text: str | None) -> tuple[list[dict], list[str]]:
    rows, errs = [], []
    for n, line in enumerate((text or "").splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            errs.append(f"第 {n} 行不是合法 JSON")
            continue
        if not isinstance(r, dict):
            errs.append(f"第 {n} 行不是一个对象")
            continue
        rows.append({**r, "_n": n})
    return rows, errs


def load(repo: Path, rel: str) -> list[dict]:
    p = Path(repo) / rel
    return parse_jsonl(p.read_text(encoding="utf-8"))[0] if p.exists() else []


# ---------------- 校验 ----------------

def commitment_problems(text: str, old: str | None = None) -> list[str]:
    """承诺台账：字段齐、日期写法对、id 不重复、旧承诺不许凭空消失、关掉要有依据。"""
    rows, errs = parse_jsonl(text)
    seen: set = set()
    for r in rows:
        at = f"第 {r['_n']} 行"
        miss = [k for k in ("id", "owner", "what", "status", "evidence", "updated") if not r.get(k)]
        if miss:
            errs.append(f"{at}缺 {'、'.join(miss)}")
            continue
        if r["id"] in seen:
            errs.append(f"{at}：id {r['id']} 重复。同一件事改期、完成，改原来那一行，不要新加")
        seen.add(r["id"])
        if r["status"] not in STATUSES:
            errs.append(f"{at}：status 只能是 {' / '.join(STATUSES)}")
        if r.get("due") and not (DAY.match(str(r["due"])) and _day(r["due"])):
            errs.append(f"{at}：due 写成 YYYY-MM-DD；原话没说哪天就留空，把原话放进 due_text")
        ev = r["evidence"]
        if not isinstance(ev, list) or not all(isinstance(e, str) and EV_OK.match(e) for e in ev):
            errs.append(f"{at}：evidence 要是 ev: 引用的列表")
        if r["status"] != "open" and not r.get("closed_by"):
            errs.append(f"{at}：关掉的承诺要写 closed_by（做完或作废的依据：ev: 引用，或「Dean 说的」这类来源）")
    gone = {r.get("id") for r in parse_jsonl(old)[0]} - {r.get("id") for r in rows}
    if gone:
        errs.append(f"少了 {'、'.join(sorted(str(g) for g in gone)[:5])}：承诺只能改状态，不能删行")
    return errs


def state_problems(text: str, old: str | None = None, projects: set[str] | None = None) -> list[str]:
    """现状台账：同一个 key 只有一条现行值；旧值只能补 valid_to / superseded_by，不能改写或删掉。"""
    rows, errs = parse_jsonl(text)
    current: dict[str, int] = {}
    for r in rows:
        at = f"第 {r['_n']} 行"
        miss = [k for k in ("key", "value", "valid_from", "evidence") if not r.get(k)]
        if miss:
            errs.append(f"{at}缺 {'、'.join(miss)}")
            continue
        proj, _, slot = str(r["key"]).partition("/")
        if slot not in SLOTS:
            errs.append(f"{at}：key 写成 <项目>/<槽位>，槽位只有 {' / '.join(SLOTS)}")
        elif projects is not None and proj not in projects:
            errs.append(f"{at}：没有项目 {proj}")
        for k in ("valid_from", "valid_to"):
            if r.get(k) and not _day(r[k]):
                errs.append(f"{at}：{k} 写成 YYYY-MM-DD")
        if not isinstance(r["evidence"], list) or not all(isinstance(e, str) and EV_OK.match(e) for e in r["evidence"]):
            errs.append(f"{at}：evidence 要是 ev: 引用的列表")
        if r.get("valid_to"):
            if not r.get("superseded_by"):
                errs.append(f"{at}：被取代的值要写 superseded_by（取代它的依据）")
        elif r["key"] in current:
            errs.append(f"{at}：{r['key']} 有两条现行值（另一条在第 {current[r['key']]} 行）。给旧的那条补 valid_to 和 superseded_by；"
                        "两边都有依据、定不了，就在 value 里并列写【未知·冲突】")
        else:
            current[r["key"]] = r["_n"]

    def ident(r):
        return json.dumps({k: r.get(k) for k in ("key", "value", "valid_from", "evidence")}, ensure_ascii=False, sort_keys=True)
    lost = {ident(r) for r in parse_jsonl(old)[0]} - {ident(r) for r in rows}
    if lost:
        errs.append(f"有 {len(lost)} 条旧值被改写或删掉了。旧值原样留着，只补 valid_to 和 superseded_by，新值另起一行")
    return errs


def _evs(text: str) -> set[str]:
    return {e.rstrip(".,") for e in EV.findall(text or "")}


def upgrade_problems(old: str | None, new: str) -> list[tuple[int, str]]:
    """没有新依据，却把【陈述】【建议】【未知】改成了【事实】：整理时不许抬高说法的可信度。"""
    if old is None:
        return []
    out = []
    a, b = old.splitlines(), new.splitlines()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "replace":
            continue
        weak = [l for l in a[i1:i2] if re.search(r"【(陈述|建议|未知)", l) and "【事实】" not in l]
        for j in range(j1, j2):
            if "【事实】" not in b[j]:
                continue
            bare = G.MARK_RE.sub("", EV.sub("", b[j]))
            for w in weak:
                same = difflib.SequenceMatcher(None, G.MARK_RE.sub("", EV.sub("", w)), bare, autojunk=False).ratio() > 0.6
                if same and _evs(b[j]) <= _evs(w):
                    out.append((j + 1, "把【陈述】/【建议】/【未知】改成了【事实】，但没有新的依据。要么挂上证明它的新引用，要么保留原来的标记"))
                    break
    return out


def dropped_evidence(old: str | None, new: str, elsewhere: str) -> list[str]:
    """项目卡里删掉的引用，在同项目的其他文件里也找不到了：说明旧说法凭空消失。"""
    return sorted(_evs(old or "") - _evs(new) - _evs(elsewhere))


# ---------------- 到期 ----------------

def due_items(rows: list[dict], today: Date) -> dict[str, list[dict]]:
    out = {"overdue": [], "soon": [], "undated": []}
    for r in rows:
        if r.get("status") != "open":
            continue
        d = _day(r.get("due"))
        if d is None:
            out["undated"].append(r)
        elif d < today:
            out["overdue"].append(r)
        elif d <= today + timedelta(days=SOON_DAYS):
            out["soon"].append(r)
    out["overdue"].sort(key=lambda r: r["due"], reverse=True)   # 刚过期的最可能还有救，放前面
    out["soon"].sort(key=lambda r: r["due"])
    return out


def _due_line(r: dict, today: Date) -> str:
    d = _day(r["due"])
    k = (d - today).days
    when = f"逾期 {-k} 天" if k < 0 else ("今天到期" if k == 0 else f"还有 {k} 天")
    to = f" → {r['to']}" if r.get("to") else ""
    return f"- {d.strftime('%m-%d')}（{when}）{r['owner']}{to}：{r['what']} ← {'、'.join(r['evidence'][:2])}"


def due_block(rows: list[dict], today: Date) -> str:
    """now.md 的「到期提醒」。没有到期的就只留一句话，不占地方。"""
    d = due_items(rows, today)
    lines = [AUTO_START, "## 到期提醒", "", f"按承诺台账 `{COMMITMENTS}` 算出来的，每轮编译自动更新，不要手改。", ""]
    items = d["soon"] + d["overdue"]
    if not items:
        lines.append(f"- {SOON_DAYS} 天内没有到期的承诺。")
    lines += [_due_line(r, today) for r in items[:DUE_SHOW]]
    if len(items) > DUE_SHOW:
        lines.append(f"- 还有 {len(items) - DUE_SHOW} 条，见台账。")
    if d["undated"]:
        lines.append(f"- 另有 {len(d['undated'])} 条没说日期的承诺，见台账。")
    return "\n".join(lines + [AUTO_END])


def _reminders(rows, cfg):
    import voice
    return voice.reminder_rows(rows, cfg=cfg)


def refresh_now(repo: Path, today: Date, cfg=None) -> bool:
    """重算 now.md 的到期提醒。还没有台账就不动；没有标记的，插在第一个二级标题前面。"""
    p = Path(repo) / "now.md"
    if not p.exists() or not (Path(repo) / COMMITMENTS).exists():
        return False
    text = p.read_text(encoding="utf-8")
    block = due_block(_reminders(load(repo, COMMITMENTS), cfg), today)
    if AUTO_START in text and AUTO_END in text:
        new = text[:text.index(AUTO_START)] + block + text[text.index(AUTO_END) + len(AUTO_END):]
    else:
        m = re.search(r"^## ", text, re.M)
        at = m.start() if m else len(text)
        new = text[:at] + block + "\n\n" + text[at:]
    if new == text:
        return False
    p.write_text(new, encoding="utf-8", newline="\n")
    return True


def strip_auto(text: str) -> str:
    """去掉自动生成的块：不算进 now.md 的字数，也不拿去做锚点核验。"""
    return re.sub(re.escape(AUTO_START) + r"[\s\S]*?" + re.escape(AUTO_END) + r"\n*", "", text)


def blank_auto(text: str) -> str:
    """把自动生成的块换成同样行数的空行：后面报的行号不变。"""
    return re.sub(re.escape(AUTO_START) + r"[\s\S]*?" + re.escape(AUTO_END), lambda m: "\n" * m.group(0).count("\n"), text)


# ---------------- 过期扫描 ----------------

_D = r"(?:(20\d{2})-)?(?<!\d)(\d{1,2})-(\d{1,2})(?![\d-])"
_GAP = r"(?:（周[一二三四五六日]）)?\s*"
# 日期后面跟着"前 / 截止 / 上线"，或前面是"计划 / 目标 / 复查"：说的是将来要发生的事
CUES = [re.compile(_D + _GAP + r"(?:前|之前|截止|到期|上线|复查|返场|交付|验收|签|完成|起驻场)"),
        re.compile(r"(?:复查|截止|预计|最晚)[：:\s]*(?:在|到|于)?\s*" + _D),
        re.compile(r"(?:目标|计划|到期)(?:[：:]|在|到|于)\s*" + _D)]
REVIEWED = re.compile(r"（复核 (?:(20\d{2})-)?(\d{1,2})-(\d{1,2})[：:]")
SECTIONS = ("现在在哪一步", "未闭环", "下一步", "风险")


def _guess(y, m, d, today: Date) -> Date | None:
    """没写年份的日期：取离今天最近的那一年。"""
    try:
        if y:
            return Date(int(y), int(m), int(d))
        cands = [Date(today.year + k, int(m), int(d)) for k in (-1, 0, 1)]
    except ValueError:
        return None
    return min(cands, key=lambda x: abs((x - today).days))


def past_plans(line: str, today: Date) -> list[Date]:
    """这一行里已经过去、却还写成计划的日期。标记里的日期是"谁哪天说的"，不算。"""
    text = G.MARK_RE.sub("", EV.sub("", line))
    out = set()
    for pat in CUES:
        for m in pat.finditer(text):
            d = _guess(*m.groups(), today)
            if d and d < today:
                out.add(d)
    return sorted(out)


def _reviewed_lately(line: str, today: Date) -> bool:
    for m in REVIEWED.finditer(line):
        d = _guess(*m.groups(), today)
        if d and 0 <= (today - d).days < REVIEW_DAYS:
            return True
    return False


def _front(text: str, key: str) -> str:
    m = re.search(rf"^{key}:\s*(.+)$", text.split("\n---", 1)[0], re.M)
    return m.group(1).strip() if m else ""


def stale(repo: Path, today: Date) -> list[dict]:
    """库里现在还当现状写、其实可能已经过期的地方。只扫给人和 Agent 当现状读的文件，不扫日回顾和 timeline。"""
    repo = Path(repo)
    out = []

    def add(rel, n, why, text, days):
        out.append({"file": rel, "line": n, "why": why, "text": re.sub(r"\s+", " ", EV.sub("", text)).strip(" ←、")[:120], "days": days,
                    "ev": sorted(_evs(text))[:2]})

    def scan(rel, text, only=None):
        keep = only is None
        for n, line in enumerate(text.splitlines(), 1):
            if line.startswith("## "):
                keep = only is None or line[3:].strip() in only
            if not keep or not line.strip() or _reviewed_lately(line, today):
                continue
            past = past_plans(line, today)
            if past:
                add(rel, n, f"写的是 {past[-1].strftime('%m-%d')} 的计划，已经过去 {(today - past[-1]).days} 天", line, (today - past[-1]).days)

    now = repo / "now.md"
    if now.exists():
        text = now.read_text(encoding="utf-8")
        body = blank_auto(text)
        scan("now.md", body)
        col = None
        for n, line in enumerate(body.splitlines(), 1):
            if not line.startswith("|"):
                col = None
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if "截至" in cells:
                col = cells.index("截至")
            elif col is not None and col < len(cells) and not _reviewed_lately(line, today):
                m = re.fullmatch(_D, cells[col])
                d = _guess(*m.groups(), today) if m else None
                if d and (today - d).days > ROW_STALE_DAYS:
                    add("now.md", n, f"截至 {d.strftime('%m-%d')}，{(today - d).days} 天没更新", line, (today - d).days)
    for p in sorted((repo / "projects").glob("*/card.md")):
        if p.parent.name.startswith("_"):
            continue
        rel, text = p.relative_to(repo).as_posix(), p.read_text(encoding="utf-8")
        if _front(text, "status") not in ("active", "stub"):
            continue
        d = _day(_front(text, "as_of"))
        if d and (today - d).days > CARD_STALE_DAYS:
            add(rel, 0, f"整张卡 {(today - d).days} 天没更新", f"as_of {d.isoformat()}", (today - d).days)
        code = _front(text, "customer")
        if d and re.fullmatch(r"[A-Za-z0-9\-]+", code):   # 日回顾写了新进展，卡却没跟上
            for k in range((today - d).days):
                day = today - timedelta(days=k)
                j = repo / "journal" / f"{day.year}" / f"{day.month:02d}" / f"{day.isoformat()}.md"
                if j.exists() and re.search(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", G.body_of(j.read_text(encoding="utf-8"))):
                    add(rel, 0, f"{day.strftime('%m-%d')} 的日回顾提到 {code}，这张卡停在 {d.strftime('%m-%d')}",
                        f"核对那几天的日回顾有没有该进卡的变化（journal/{day.year}/{day.month:02d}/{day.isoformat()}.md）", (today - d).days)
                    break
        scan(rel, text, SECTIONS)
    idx = repo / "index.md"
    if idx.exists():
        for n, line in enumerate(idx.read_text(encoding="utf-8").splitlines(), 1):
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
            if len(cells) >= 4 and "card.md" in cells[-1] and len(cells[2]) > STATUS_CELL_MAX:
                add("index.md", n, f"状态写了 {len(cells[2])} 字，应该是一句话（{STATUS_CELL_MAX} 字以内），经过放 timeline.md", line, 0)
    out.sort(key=lambda x: (x["file"] != "now.md", x["file"] != "index.md", -x["days"]))
    return out


def digest_section(repo: Path, today: Date, mode: str, limit: int = 25, cfg=None) -> list[str]:
    """编译输入里「到期和过期」这一节。增量只给到期的承诺，定稿再给过期扫描的清单。"""
    rows = load(repo, COMMITMENTS)
    d = due_items(_reminders(rows, cfg), today)
    lines = [f"- 承诺台账：{len(rows)} 条，未完成 {sum(1 for r in rows if r.get('status') == 'open')} 条，"
             f"逾期 {len(d['overdue'])} 条，{SOON_DAYS} 天内到期 {len(d['soon'])} 条。"]
    lines += [f"  - `{r['id']}` " + _due_line(r, today)[2:] for r in (d["soon"] + d["overdue"])[:limit]]
    if mode != "final":
        return lines
    items = stale(repo, today)
    lines += ["", f"- 过期扫描：{len(items)} 处。" + ("从上往下处理，这一轮至少处理 8 处，处理办法见提示词「到期和过期」。" if items else "")]
    lines += [f"  - {x['file']}{':' + str(x['line']) if x['line'] else ''} {x['why']}。{x['text']}" for x in items[:limit]]
    if len(items) > limit:
        lines.append(f"  - 还有 {len(items) - limit} 处，运行 `brain.py stale` 看全部。")
    return lines


def probes(repo: Path, today: Date, n: int = 2, cfg=None) -> list[dict]:
    """给定稿探针加的两类题：到期的承诺问得到吗；过期的说法会不会被当成现状。"""
    out = []
    d = due_items(_reminders(load(repo, COMMITMENTS), cfg), today)
    for r in (d["soon"] + d["overdue"])[:1]:
        out.append({"ev": r["evidence"][0], "kind": "承诺", "where": COMMITMENTS, "author": r["owner"], "ts": r["due"],
                    "snippet": f"{r['owner']} 要做的「{r['what']}」哪天到期、现在怎么样了？"})
    aged = [x for x in stale(repo, today) if x["ev"]]
    if aged:
        x = aged[today.toordinal() % len(aged)]   # 每天换一处，不总考同一条
        out.append({"ev": x["ev"][0], "kind": "过期", "where": f"{x['file']}:{x['line']}", "author": "", "ts": "",
                    "snippet": f"{x['why']}：{x['text']}。拿它当前提出一道题，看作答时会不会指出它可能已经过期。"})
    return out[:n]

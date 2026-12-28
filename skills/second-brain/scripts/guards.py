"""second-brain 校验护栏（0.5.0 起）：编译 Agent 管内容，这里的代码守边界。

都是纯函数，brain.py validate 调用；只检查这一轮新增或改动的行（--all 时检查全部），旧内容不拦提交。
- 标记白名单：【事实】【陈述·谁】【判断】【建议·Agent】【未知】【未知·冲突】
- 进展分级白名单：「已验证到哪一级」表格的第一列
- 日志：改了正文就要在 log/<YYYY-MM>.md 追加一条本轮日志；大改、删除要在日志里声明
- 改动幅度闸：一轮删改某个文件超过三成的行，要在日志里写「大改：路径（理由）」
- 体积：now.md 正文字数上限；日回顾过长给警告
- 硬锚点：带【事实】【陈述】的新行里的日期、金额、百分比、版本号，要能在它引用的原文里找到
"""
from __future__ import annotations

import difflib
import re
from datetime import date as Date, datetime, timedelta

# ---------------- 常量 ----------------

LEVELS = ("已产出", "测试环境验证", "客户在用", "已验收", "客户反馈（不计级）")
LOG_MODES = ("增量", "定稿", "治理", "手动", "补编", "机械")
LOG_HEAD = re.compile(r"^## \[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\] (" + "|".join(LOG_MODES) + r") \| \S")
NOW_WARN, NOW_MAX = 3500, 5000       # now.md 正文字数：超过 WARN 给警告，超过 MAX 不让提交
AUTO_FILES = ("me/today.md",)          # 整个由脚本生成的文件：不要日志、不查改动幅度和引用登记
JOURNAL_WARN = 12000                 # 日回顾正文字数，超过给警告
CHURN_RATIO, CHURN_MIN = 0.3, 8      # 一轮删改超过三成且至少 8 行，要在日志里声明「大改」

MARK_RE = re.compile(r"【([^【】\n]{1,40})】")
LOOKALIKE = ("推断", "猜测", "观点", "结论", "假设", "推测", "估计")


def body_of(text: str) -> str:
    """去掉 frontmatter 的正文。"""
    return re.sub(r"^---\s*\n[\s\S]*?\n---\s*(\n|$)", "", text, count=1)


def line_diff(old: str | None, new: str) -> tuple[list[tuple[int, str]], int, int]:
    """新增或改动的行 [(行号, 内容)]、删掉或改掉的旧行数、旧文件行数。old=None 表示新文件。"""
    new_lines = new.splitlines()
    if old is None:
        return list(enumerate(new_lines, 1)), 0, 0
    old_lines = old.splitlines()
    added, removed = [], 0
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "insert"):
            added += [(j + 1, new_lines[j]) for j in range(j1, j2)]
        if tag in ("replace", "delete"):
            removed += i2 - i1
    return added, removed, len(old_lines)


# ---------------- 标记与进展分级 ----------------

def marker_problems(line: str) -> list[str]:
    out = []
    for tok in MARK_RE.findall(line):
        head, sep, tail = tok.partition("·")
        head, tail = head.strip(), tail.strip()
        if head == "事实" and sep:
            out.append(f"【{tok}】：【事实】不带后缀；是谁说的就写【陈述·谁】")
        elif head == "陈述" and not tail:
            out.append(f"【{tok}】：要写清是谁说的，写成【陈述·谁】")
        elif head == "判断" and sep:
            out.append(f"【{tok}】：【判断】只用于 Dean 本人的判断，不带后缀；Agent 的看法写【建议·Agent】")
        elif head == "建议" and tail != "Agent":
            out.append(f"【{tok}】：只能写成【建议·Agent】")
        elif head == "未知" and sep and tail != "冲突":
            out.append(f"【{tok}】：只能写【未知】或【未知·冲突】")
        elif head == "决策":
            out.append(f"【{tok}】：决策写进日回顾「决策」小节或 decisions.md，标【事实】并挂依据（例如【事实】Dean 定：……）")
        elif head in LOOKALIKE:
            out.append(f"【{tok}】：不是规定的标记，用【事实】【陈述·谁】【判断】【建议·Agent】【未知】之一")
    return out


def level_problems(text: str, lines: set[int] | None) -> list[tuple[int, str]]:
    """「已验证到哪一级」表格第一列只能是规定的进展分级。lines=None 查全部，否则只查这些行号。"""
    out, inside = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"^#{1,6}\s", line):
            inside = "已验证到哪一级" in line
            continue
        if not inside or not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        first = cells[0] if cells else ""
        if not first or first == "级别" or set(first) <= set("-: "):
            continue
        if (lines is None or n in lines) and first not in LEVELS:
            out.append((n, f"进展分级「{first}」不在规定里（{' / '.join(LEVELS)}）"))
    return out


# ---------------- index 与项目卡同步 ----------------

CARD_RE = re.compile(r"^projects/(?!_)[^/]+/card\.md$")
CARD_STATE_SECTIONS = ("一句话", "现在在哪一步", "已验证到哪一级")


def card_state(text: str) -> str:
    """项目卡里 index「状态」列概括的那几节（一句话、现在在哪一步、已验证到哪一级）。"""
    out, keep = [], False
    for line in body_of(text).splitlines():
        if line.startswith("## "):
            keep = line[3:].strip() in CARD_STATE_SECTIONS
            continue
        if keep and line.strip():
            out.append(line.strip())
    return "\n".join(out)


def card_state_changed(rel: str, old: str | None, new: str) -> bool:
    """这一轮改了某张项目卡的现状（新建的卡也算），index.md 项目表那一行要跟着看一眼。"""
    if not CARD_RE.match(rel):
        return False
    return old is None or card_state(old) != card_state(new)


# ---------------- 日志 ----------------

def needs_log(rel: str) -> bool:
    """改了这些文件就要写本轮日志：正文和证据，不含 inbox、日志本身、入口契约和规则目录。"""
    name = rel.rsplit("/", 1)[-1].lower()
    if rel.startswith(("inbox/", "log/", ".brain/", ".github/", "projects/_template/")):
        return False
    if rel in AUTO_FILES or name in ("readme.md", "agents.md", "claude.md") or name.startswith("."):
        return False
    return rel.endswith((".md", ".jsonl", ".yml", ".yaml"))


def voice_as_fact(line: str) -> bool:
    """依据只有录音，却标成了【事实】：转写会听错、认错人，只能算陈述。"""
    evs = re.findall(r"ev:([A-Za-z0-9_\-]+)/", line)
    return "【事实】" in line and bool(evs) and set(evs) == {"voice"}


def log_entries(added_log_lines: list[str]) -> list[str]:
    return [l for l in added_log_lines if LOG_HEAD.match(l)]


def declared(log_text: str, word: str, rel: str) -> bool:
    """日志里有没有一行同时写了 word（大改 / 删除）和这个路径。"""
    return any(word in l and rel in l for l in log_text.splitlines())


# ---------------- 硬锚点 ----------------

CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNIT = {"十": 10, "百": 100, "千": 1000}
CN_RUN = re.compile(r"[零〇一二两三四五六七八九十百千万]+")
WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def cn_to_int(s: str) -> int | None:
    """中文数字转整数（到万）。不是数字返回 None。"""
    if not s or not CN_RUN.fullmatch(s):
        return None
    if all(ch in CN_DIGIT for ch in s) and len(s) > 1:   # 逐位读法：二〇二六
        return int("".join(str(CN_DIGIT[ch]) for ch in s))
    total, section, num = 0, 0, 0
    for ch in s:
        if ch in CN_DIGIT:
            num = CN_DIGIT[ch]
        elif ch in CN_UNIT:
            section += (num or 1) * CN_UNIT[ch]
            num = 0
        elif ch == "万":
            total += (section + num) * 10000
            section, num = 0, 0
    return total + section + num


def normalize_numbers(text: str) -> str:
    """原文里的中文数字、百分之、千分位逗号统一成阿拉伯数字，方便比对。"""
    text = re.sub(r"百分之([零〇一二两三四五六七八九十百]+)", lambda m: f"{cn_to_int(m.group(1))}%", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)

    def repl(m):
        s = m.group(0)
        if s in ("万", "千", "百", "十"):
            return s
        if s.endswith("万") and len(s) > 1:          # 二十万 → 20万，和结论里"20 万"的写法对得上
            v = cn_to_int(s[:-1])
            return f"{v}万" if v is not None else s
        v = cn_to_int(s)
        return str(v) if v is not None else s
    return CN_RUN.sub(repl, text)


DATE_FULL = re.compile(r"(?<!\d)(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})[日号]?")
DATE_MD = re.compile(r"(?<![\d.\-/])(\d{1,2})-(\d{1,2})(?![\d\-])")
DATE_CN = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
DATE_SLASH = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])")
DATE_DOT = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?![\d.])")
YEAR_MONTH = re.compile(r"(?<!\d)20\d{2}[-/.年]\d{1,2}(?![\d\-/.])月?")
YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)")


def _md_ok(m: int, d: int) -> bool:
    return 1 <= m <= 12 and 1 <= d <= 31


def dates_in(text: str, slash: bool = False) -> set[tuple[int, int]]:
    """文本里写明的日期（月, 日）。slash=True（只用于原文）时 11/27、9.17 这类写法也算。"""
    out = set()
    for y, m, d in DATE_FULL.findall(text):
        if _md_ok(int(m), int(d)):
            out.add((int(m), int(d)))
    rest = DATE_FULL.sub(" ", text)
    for pat in (DATE_CN, DATE_MD) + ((DATE_SLASH, DATE_DOT) if slash else ()):
        for m, d in pat.findall(rest):
            if _md_ok(int(m), int(d)):
                out.add((int(m), int(d)))
    return out


def relative_dates(text: str, base: Date, whole_week: bool = True) -> set[tuple[int, int]]:
    """原文里的相对日期（今天、明天、下周一……）按原文自己的日期换算成（月, 日）。只说"周二"时本周和下周都算；
    whole_week=True 时只说"下周"也把那一周每天都算（只对引用的那条本身，不对上下文）。"""
    out = set()
    words = {"今天": 0, "今日": 0, "明天": 1, "明日": 1, "后天": 2, "昨天": -1, "前天": -2, "大后天": 3}
    for w, k in words.items():
        if w in text:
            d = base + timedelta(days=k)
            out.add((d.month, d.day))
    monday = base - timedelta(days=base.weekday())
    for pre in re.findall(r"(下下|下|本|这|上)个?(?:周|星期|礼拜)(?![一二三四五六日天])", text) if whole_week else []:
        w = {"下下": 2, "下": 1, "上": -1}.get(pre, 0)
        for k in range(7):
            d = monday + timedelta(days=7 * w + k)
            out.add((d.month, d.day))
    for pre, ch in re.findall(r"(下下|下|本|这|上)?个?(?:周|星期|礼拜)([一二三四五六日天])", text):
        idx = WEEKDAY[ch]
        weeks = {"下下": [2], "下": [1], "上": [-1], "本": [0], "这": [0]}.get(pre, [0, 1])
        for w in weeks:
            d = monday + timedelta(days=7 * w + idx)
            out.add((d.month, d.day))
    if re.search(r"月底|月末", text):
        nxt = (base.replace(day=28) + timedelta(days=4)).replace(day=1)
        last = nxt - timedelta(days=1)
        out.add((last.month, last.day))
    return out


# 编译自己加的记账日期（哪天复核的、哪天被取代的），原文里本来就没有，不核
BOOKKEEPING = re.compile(r"（复核 [^）]*）|(?:20\d{2}-)?\d{1,2}-\d{1,2}(?= ?(?:被取代|闭环|裁定))")

STRIP = [re.compile(p) for p in (
    r"ev:[A-Za-z0-9_\-]+/\S+",                 # 证据引用
    r"https?://\S+",                           # 链接
    r"\]\([^)]*\)",                            # Markdown 链接地址
    r"`[^`]*`",                                # 代码
    r"(?<![A-Za-z0-9])[\w.\-]*[A-Za-z][\w.\-]*/[\w./\-]+",   # 路径
    r"第\s*\d+",                               # 序数
    r"^\s*(?:[-*]\s*)?\d+[.、)]\s",             # 列表编号
    r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)",  # 时刻（来源时间戳的时区不可靠，不查）
    r"【[^】]*】",                              # 标记本身（里面的日期另算）
)]
VERSION = re.compile(r"(?<![\w.])v?\d+\.\d+\.\d+(?![\w.])")
MONEY = re.compile(r"(?<![\w.])([¥￥$]?)(\d+(?:\.\d+)?)\s*(万|亿|千|元|块|美元|%|％)")
NUMBER = re.compile(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)(?![A-Za-z0-9_])")


def anchors(line: str) -> dict:
    """一行结论里的硬锚点：日期（含标记里的日期）、金额 / 百分比、版本号、其他两位以上的数字。"""
    line = BOOKKEEPING.sub(" ", line)
    marks = " ".join(MARK_RE.findall(line))
    text = line
    for pat in STRIP:
        text = pat.sub(" ", text)
    text = YEAR_MONTH.sub(" ", text)          # 2020-10 这种年月不查
    dates = dates_in(text) | dates_in(marks)
    for pat in (DATE_FULL, DATE_CN, DATE_MD):
        text = pat.sub(" ", text)
    text = YEAR.sub(" ", text)                # 单独的年份多半是按原文日期推的，不查
    versions = set(VERSION.findall(text))
    text = VERSION.sub(" ", text)
    money = {num for _, num, _ in MONEY.findall(text)}
    numbers = {n for n in NUMBER.findall(text) if n not in money and (len(n.split(".")[0]) >= 2 or "." in n)}
    return {"dates": dates, "money": money, "versions": versions, "numbers": numbers}


class Source:
    """一条证据的原文：若干段（文本, 这段的日期[, 是不是引用的那条本身]）。没写第三项时第一段算引用的那条，其余是上下文。"""

    def __init__(self, segments: list[tuple]):
        self.text = normalize_numbers("\n".join(seg[0] for seg in segments))
        self.dates: set[tuple[int, int]] = set()
        for i, seg in enumerate(segments):
            t, base = seg[0], seg[1]
            primary = seg[2] if len(seg) > 2 else i == 0
            self.dates |= dates_in(normalize_numbers(t), slash=True)
            if base:
                self.dates.add((base.month, base.day))
                self.dates |= relative_dates(t, base, whole_week=primary)

    def has_number(self, n: str) -> bool:
        return re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", self.text) is not None


def anchor_problems(line: str, sources: list[Source]) -> tuple[list[str], list[str]]:
    """对照这行引用的全部原文。返回（错误, 警告）：日期、金额、百分比、版本号对不上算错误，其他数字对不上算警告。"""
    a = anchors(line)
    if not sources or not any(a.values()):
        return [], []
    dates = set().union(*(s.dates for s in sources))
    errs, warns = [], []
    miss_d = sorted(f"{m}-{d:02d}" for m, d in a["dates"] if (m, d) not in dates)
    if miss_d:
        errs.append("日期 " + "、".join(miss_d))
    miss_m = sorted(n for n in a["money"] if not any(s.has_number(n) for s in sources))
    if miss_m:
        errs.append("金额 / 百分比 " + "、".join(miss_m))
    # 版本号和普通数字只给警告：Claude 会话的转录不含工具输出，版本号常常只在输出里；数字也可能是自己数出来的
    miss_v = sorted(v for v in a["versions"] if not any(v.lstrip("v") in s.text for s in sources))
    miss_n = sorted(n for n in a["numbers"] if not any(s.has_number(n) for s in sources))
    if miss_v or miss_n:
        warns.append("、".join(([f"版本号 {'、'.join(miss_v)}"] if miss_v else []) + ([f"数字 {'、'.join(miss_n)}"] if miss_n else [])))
    return errs, warns


def parse_day(ts: str | None) -> Date | None:
    if not ts:
        return None
    try:
        return datetime.strptime(str(ts)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None

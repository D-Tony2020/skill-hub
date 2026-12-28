#!/usr/bin/env python3
"""brain-publish：从知识仓库生成给某个受众（例如 FDE 团队）看的派生仓库内容。

  python publish.py --brain <知识仓库> --out <派生仓库检出> [--audience fde] [--aliases <代号对照.yml>]
                    [--source-commit <sha>] [--check]

规则（受众定义在知识仓库的 .brain/audiences.yml）：
  - 选文件：frontmatter 的 visibility 命中受众的 include 规则（例如 team，或 project:* 且 tags 含 fde）；
    写了 share: false 的不收；私有文件、日回顾、inbox、证据总表、.brain/ 一律不收。
  - 改写：删 <!-- private --> … <!-- /private --> 段落；ev: 引用里飞书 / GitLab / GitHub 的换成可点的链接
    （链接取自 evidence/refs.jsonl），Granola / Claude 会话 / 本机文件这类别人打不开的换成"〔内部依据〕"。
  - 生成：读者版 AGENTS.md、README.md、MANIFEST.json；给了 --aliases 时再生成 entities/代号对照.md（只含客户）。
  - 检查：输出里有密钥、手机号、证件号或残留的私有标记就拒绝（退出码 1，不写任何文件）。
  - 内容和派生仓库现有的一样（不算 MANIFEST.json）就什么都不写，返回 changed=false；有变化时，内容没变的文件原样保留
    （published 时间戳也不动），返回的 changed_files 只列真正改了的文件。
审核关卡是派生仓库里的 PR：发布内容先推到一个分支，Dean 合并才算发布。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sbcommon import IDCARD, PHONE, SECRET_KV, SECRET_PATTERNS, SECRET_ZH, emit, fmt, now_bj, yaml_file, yaml_load  # noqa: E402

FM_RE = re.compile(r"^---\s*\n([\s\S]*?)\n---\s*(\n|$)")
EV_RE = re.compile(r"ev:[A-Za-z0-9_\-]+/[^\s，。、；;：:（）)\]】`\"'<>|]+")
PRIVATE_BLOCK = re.compile(r"[ \t]*<!-- private -->[\s\S]*?<!-- /private -->[ \t]*\n?")
INTERNAL_PREFIXES = ("ev:claude/", "ev:local/", "ev:granola/", "ev:voice/")
INTERNAL_MARK = "〔内部依据〕"
ALWAYS_SKIP = ["README.md", "CLAUDE.md", "AGENTS.md", ".brain/**", "inbox/**", "journal/**", "now.md",
               "me/people.md", "evidence/**", "projects/_template/**"]
GENERATED = {"AGENTS.md", "README.md", "MANIFEST.json", "entities/代号对照.md"}
KEEP_IN_OUT = {".git", ".github"}   # 派生仓库自己的东西（例如开 PR 的 workflow），发布时不动


def _match(rel: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        return rel == pattern[:-3] or rel.startswith(pattern[:-2])
    return fnmatch.fnmatch(rel, pattern)


def load_audience(brain: Path, name: str) -> dict:
    aud = ((yaml_file(brain / ".brain" / "audiences.yml") or {}).get("audiences") or {}).get(name)
    if not aud:
        raise SystemExit(f"{brain / '.brain/audiences.yml'} 里没有受众 {name}")
    return aud


def frontmatter(text: str) -> dict | None:
    m = FM_RE.match(text)
    if not m:
        return None
    try:
        v = yaml_load(m.group(1))
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def included(fm: dict, rules: list) -> bool:
    if fm.get("share") is False:
        return False
    vis = str(fm.get("visibility") or "")
    tags = fm.get("tags") or []
    tags = [str(t) for t in (tags if isinstance(tags, list) else [tags])]
    for r in rules or []:
        want = str(r.get("visibility") or "")
        ok = vis == want or (want.endswith(":*") and vis.startswith(want[:-1]))
        if ok and (not r.get("tag") or str(r["tag"]) in tags):
            return True
    return False


def load_refs(brain: Path) -> dict[str, str]:
    out = {}
    p = brain / "evidence" / "refs.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("ev") and d.get("url"):
                    out[d["ev"]] = d["url"]
    return out


def rewrite(text: str, refs: dict[str, str], stamp: str) -> str:
    text = PRIVATE_BLOCK.sub("", text)
    m = FM_RE.match(text)
    head, body = (text[:m.end()], text[m.end():]) if m else ("", text)
    if head:   # frontmatter：去掉内部引用那几行，加发布标记
        internal = re.compile(r"^\s*-\s*(?:" + "|".join(re.escape(p) for p in INTERNAL_PREFIXES) + ")")
        lines = [ln for ln in head.split("\n") if not internal.match(ln) and not re.match(r"^reviewed\s*:", ln)]
        close = max(i for i, ln in enumerate(lines) if ln.strip() == "---")
        lines.insert(close, f"published: {stamp}")
        head = "\n".join(lines)

    def ev_sub(mt: re.Match) -> str:
        ev = mt.group(0).rstrip(".,")
        tail = mt.group(0)[len(ev):]
        before = body[max(0, mt.start() - 1):mt.start()]
        if ev.startswith(INTERNAL_PREFIXES):
            return INTERNAL_MARK + tail
        url = refs.get(ev)
        if url and before not in ("`", "[", "("):
            return f"[{ev}]({url}){tail}"
        return ev + tail

    body = EV_RE.sub(ev_sub, body)
    body = body.replace(f"`{INTERNAL_MARK}`", INTERNAL_MARK)
    return head + body


def leaks(text: str, real_names: list[str]) -> list[str]:
    found = []
    if "<!-- private" in text or "<!-- /private" in text:
        found.append("残留私有标记")
    pats = [*SECRET_PATTERNS, SECRET_KV, SECRET_ZH]
    if any(p.search(text) for p in pats):
        found.append("疑似密钥")
    if PHONE.search(text):
        found.append("手机号")
    if IDCARD.search(text):
        found.append("证件号")
    found += [f"真名：{n}" for n in real_names if n and n in text]
    return found


def legend(aliases_path: Path | None) -> tuple[str | None, list[str]]:
    """客户代号对照（只含 customers）；同时返回不该出现在其他文件里的人名（roles）。"""
    if not aliases_path or not aliases_path.is_file():
        return None, []
    d = yaml_file(aliases_path) or {}
    rows = [(str(c), str(n if not isinstance(n, list) else " / ".join(map(str, n)))) for c, n in (d.get("customers") or {}).items()]
    people = [str(n) for roles in (d.get("roles") or {}).values() for n in (roles or {}).values() if n]
    if not rows:
        return None, people
    lines = ["---", "id: team-code-legend", "type: entity", "visibility: team", "---", "", "# 客户代号对照", "",
             "仓库里客户用代号。这张表只给团队内部看，不要转发给客户或团队外。", "", "| 代号 | 客户 |", "|---|---|"]
    lines += [f"| {c} | {n} |" for c, n in sorted(rows)]
    return "\n".join(lines) + "\n", people


def reader_agents(audience: str, stamp: str) -> str:
    return f"""# AGENTS.md · 读 Dean 第二大脑的团队版

这是 Dean（黑湖科技 FDE 团队）工作第二大脑的团队版（受众：{audience}），由他的私有知识仓库自动生成，每次更新都经 Dean 审核合并。不要手改，下次发布会覆盖；发现不对，开 Issue 或直接问 Dean。

最近一次生成：{stamp}（北京时间）。

## 读取顺序

1. 本文件。
2. `index.md`：有哪些项目、每个项目一句话状态。
3. 按问题读 `projects/<id>/card.md`；要理由读 `decisions.md`，要经过读 `timeline.md`。
4. 通用知识：`domain/`（领域知识）、`playbooks/`（验证过的打法）、`evals/`（可复现的 AI 错误案例）。
5. 客户代号：`entities/代号对照.md`。

## 怎么理解

- 每个文件的 `as_of` 是截至时点。回答现状时带上它；超过 3 天要提醒可能过时。
- 标记：【事实】有依据；【陈述·谁】某人说的、未核实；【判断】Dean 的判断；【建议·Agent】Agent 提的、未经采纳；【未知】还不知道。转述时保留这些区分，冲突的说法并列转述。
- 证据：`[ev:feishu/…](链接)` 点开要有对应的飞书权限；"{INTERNAL_MARK}"表示依据在 Dean 的私有记录里（会议纪要、Claude 会话、本机文件），要核实就问 Dean。
- 库里没有的，回答"库里没有"，不要猜。

## 边界

- 这里的内容不是 Dean 的承诺。日期、报价、人员安排、对客户的说法，以 Dean 本人确认为准。
- 不要把内容转发给客户或团队外的人。
"""


BACKTICK = re.compile(r"`([^`\s]+)`")
MDLINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")
PRIVATE_NOTE = "（只在私库）"


def prune_dangling(text: str, rel: str, published: set[str], src_files: set[str]) -> tuple[str, list[str]]:
    """团队版里指向"私库有、团队版没有"的文件或目录的引用：
    表格行、只剩这类引用的列表项整行删掉；其他行把反引号路径标上"（只在私库）"、把链接改成纯文字。
    带占位符（<id>）、私库里本来就不存在的写法（如单独的 decisions.md）不当成引用。返回（新文本，被处理的引用）。"""
    base = posixpath.dirname(rel)
    src_dirs = {posixpath.dirname(f) for f in src_files}
    src_dirs |= {d.rsplit("/", i)[0] for d in list(src_dirs) for i in range(1, d.count("/") + 1)}
    pub_dirs = {posixpath.dirname(f) for f in published}
    pub_dirs |= {d.rsplit("/", i)[0] for d in list(pub_dirs) for i in range(1, d.count("/") + 1)}

    def target(tok: str, link: bool) -> str | None:
        t = tok.split("#", 1)[0].strip()
        if not t or re.search(r"[<>{}*]|://|^mailto:", t):
            return None
        cands = [posixpath.normpath(posixpath.join(base, t))] if link else [t.strip("/"), posixpath.normpath(posixpath.join(base, t))]
        for c in cands:
            c = c.strip("/")
            if c in src_files or c in src_dirs:
                return c
        return None

    def dangling(c: str) -> bool:
        return c not in published and c not in pub_dirs

    out, gone = [], []
    for line in text.split("\n"):
        refs = [(m, target(m.group(1), False), False) for m in BACKTICK.finditer(line)]
        refs += [(m, target(m.group(2), True), True) for m in MDLINK.finditer(line)]
        refs = [(m, c, link) for m, c, link in refs if c]
        bad = [(m, c, link) for m, c, link in refs if dangling(c)]
        if not bad:
            out.append(line)
            continue
        gone += [c for _, c, _ in bad]
        s = line.lstrip()
        is_item = bool(re.match(r"([-*+]|\d+\.)\s", s))
        if s.startswith("|") or (is_item and len(bad) == len(refs)):
            continue
        for m, c, link in sorted(bad, key=lambda x: x[0].start(), reverse=True):
            a, b = m.span()
            if link:
                line = line[:a] + m.group(1) + line[b:]
            elif not line[b:].startswith(PRIVATE_NOTE):
                line = line[:b] + PRIVATE_NOTE + line[b:]
        out.append(line)
    return "\n".join(out), sorted(set(gone))


def collect(brain: Path, audience: str, aliases: Path | None, source_commit: str) -> tuple[dict[str, str], dict]:
    aud = load_audience(brain, audience)
    redact = yaml_file(brain / ".brain" / "redact.yml") or {}
    skip = ALWAYS_SKIP + list(((redact.get("publish_rewrite") or {}).get("drop_files")) or [])
    refs = load_refs(brain)
    stamp = fmt(now_bj())
    leg, people = legend(aliases)
    files: dict[str, str] = {}
    report = {"included": [], "skipped": 0, "leaks": {}}
    for p in sorted(brain.rglob("*.md")):
        rel = p.relative_to(brain).as_posix()
        if rel.startswith(".git/") or any(_match(rel, s) for s in skip):
            continue
        text = p.read_text(encoding="utf-8")
        fm = frontmatter(text)
        if not fm or not included(fm, aud.get("include")):
            report["skipped"] += 1
            continue
        if text.count("<!-- private -->") != text.count("<!-- /private -->"):
            report["leaks"][rel] = ["私有标记不成对"]
            continue
        out = rewrite(text, refs, stamp)
        bad = leaks(out, people)
        if bad:
            report["leaks"][rel] = bad
            continue
        files[rel] = out
        report["included"].append(rel)
    if leg:
        files["entities/代号对照.md"] = leg
    # 指向私库里有、团队版没发布的文件（now.md、journal/ 这类）的行：删掉或标注，免得读团队版的 Agent 照着去找
    src_files = {p.relative_to(brain).as_posix() for p in brain.rglob("*") if p.is_file() and ".git" not in p.parts}
    report["pruned"] = {}
    for rel in list(files):
        if rel.endswith(".md"):
            files[rel], gone = prune_dangling(files[rel], rel, set(files), src_files)
            if gone:
                report["pruned"][rel] = gone
    files["AGENTS.md"] = reader_agents(audience, stamp)
    files["README.md"] = ("# Dean 第二大脑 · 团队版\n\n由私有知识仓库自动生成，Dean 审核后合并。Agent 从 [AGENTS.md](AGENTS.md) 开始读，"
                          "人从 [index.md](index.md) 开始读。不要手改。\n")
    manifest = {"audience": audience, "generated_at": stamp, "source_commit": source_commit,
                "files": {rel: (frontmatter(t) or {}).get("as_of", "") for rel, t in sorted(files.items()) if rel.endswith(".md")}}
    files["MANIFEST.json"] = json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"
    return files, report


def existing(out: Path) -> dict[str, str]:
    cur = {}
    if out.exists():
        for p in out.rglob("*"):
            rel = p.relative_to(out).as_posix()
            if p.is_file() and rel.split("/")[0] not in KEEP_IN_OUT:
                cur[rel] = p.read_text(encoding="utf-8")
    return cur


def _comparable(files: dict[str, str]) -> dict[str, str]:
    """比较内容时忽略只因"这次生成"而变的部分：MANIFEST.json、published 时间戳、AGENTS.md 里的生成时间。"""
    out = {}
    for rel, t in files.items():
        if rel == "MANIFEST.json":
            continue
        t = re.sub(r"(?m)^published: .*$", "published:", t)
        t = re.sub(r"最近一次生成：.*?（北京时间）", "最近一次生成：", t)
        out[rel] = t
    return out


def publish(brain: Path, out: Path, audience: str, aliases: Path | None, source_commit: str, check: bool) -> dict:
    files, report = collect(brain, audience, aliases, source_commit)
    res = {"status": "ok", "audience": audience, "files": len(files), "included": len(report["included"]),
           "skipped": report["skipped"], "leaks": report["leaks"], "pruned": report.get("pruned", {})}
    if report["leaks"]:
        res.update(status="error", error="有文件没通过泄漏检查，整次发布取消，什么都没写")
        return res
    cur = existing(out)
    new_cmp, cur_cmp = _comparable(files), _comparable(cur)
    changed = new_cmp != cur_cmp
    res["changed"] = changed
    res["changed_files"] = sorted([rel for rel in new_cmp if cur_cmp.get(rel) != new_cmp[rel]] +
                                  [f"{rel}（删除）" for rel in cur_cmp if rel not in new_cmp])
    if check or not changed:
        return res
    # 内容没变的文件原样保留（连同旧的 published 时间戳），PR 里只出现真正改了的文件
    for rel in files:
        if rel != "MANIFEST.json" and rel in cur and cur_cmp.get(rel) == new_cmp.get(rel):
            files[rel] = cur[rel]
    out.mkdir(parents=True, exist_ok=True)
    for p in list(out.iterdir()):
        if p.name in KEEP_IN_OUT:
            continue
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    for rel, text in files.items():
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--brain", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--audience", default="fde")
    ap.add_argument("--aliases", help="代号对照表（brain-lake 的 config/aliases.yml）")
    ap.add_argument("--source-commit", default="")
    ap.add_argument("--check", action="store_true", help="只检查、算出是否有变化，不写文件")
    a = ap.parse_args(argv)
    res = publish(Path(a.brain).expanduser(), Path(a.out).expanduser(), a.audience,
                  Path(a.aliases).expanduser() if a.aliases else None, a.source_commit, a.check)
    emit(res)
    return 0 if res["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""本机只读镜像：让人用 Obsidian（或任何 Markdown 编辑器）随时看知识仓库，成为和 Agent 并列的又一个消费者。

做法：
- 单独克隆一份（不和 Agent 的工作副本混用），计划任务每 N 分钟 fetch 一次，再 reset --hard 对齐远端。
  这份是只读镜像，强制对齐没有风险；云端编译每小时推一次，看到的内容最多晚 N 分钟。
- 例外一：镜像里 inbox/manual/ 下新建或改过的笔记，停笔 5 分钟后提交并推送到远端，再对齐；下一轮编译会把它并进正文。
- 例外二：其他被改过的已跟踪文件不会悄悄丢掉：对齐前先备份到 ~/.second-brain/mirror-overwritten/<时间>/。
- Obsidian 的 .obsidian/ 和镜像根目录的「镜像状态.md」写进本地 .git/info/exclude，不进仓库；
  install 时把 Obsidian 的新笔记默认位置设成 inbox/manual，并把这个文件夹登记成 Obsidian 的一个库。

用法：
  mirror.py install --dir <镜像目录> [--name 第二大脑] [--remote URL] [--branch main] [--interval 10]
                    [--inbox inbox/manual | --no-inbox] [--proxy URL] [--no-task] [--no-obsidian]
  mirror.py sync [--name 名字]            计划任务调用；不带 --name 时同步全部镜像
  mirror.py status
  mirror.py uninstall --name 名字 [--delete]

Windows 上 Claude 桌面版的 Bash 工具跑在 MSIX 容器里：写 AppData（Obsidian 的库列表）和注册计划任务要在容器外运行
（例如 Claude 的 PowerShell 工具或普通终端），否则写进的是容器私有的那份。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sbcommon import SB_HOME, load_config, save_config  # noqa: E402

BJ = timezone(timedelta(hours=8))
STATUS_FILE = "镜像状态.md"
EXCLUDES = [".obsidian/", ".trash/", STATUS_FILE]
SETTLE_SEC = 300          # inbox 笔记停笔这么久才推，免得把写到一半的稿子推上去
NET_ERR = re.compile(r"Could not resolve|unable to access|timed out|Connection|SSL|TLS|proxy|443|early EOF|RPC failed", re.I)
TASK_PREFIX = "SecondBrainMirror"


def now_bj() -> datetime:
    return datetime.now(BJ)


def fmt(dt: datetime) -> str:
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M")


def log(msg: str) -> None:
    SB_HOME.mkdir(parents=True, exist_ok=True)
    with open(SB_HOME / "mirror.log", "a", encoding="utf-8") as f:
        f.write(f"[{fmt(now_bj())}] {msg}\n")


def git(repo: Path | None, *args: str, proxy: str = "", check: bool = True, timeout: int = 180) -> subprocess.CompletedProcess:
    """跑 git；网络类失败且配了代理时，带上代理再试一次（计划任务里没有终端那份 HTTPS_PROXY）。"""
    base = ["git"] + (["-C", str(repo)] if repo else [])
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
    kw = dict(capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW：计划任务里不闪黑框
    r = subprocess.run(base + list(args), **kw)
    if r.returncode != 0 and proxy and NET_ERR.search(r.stderr or ""):
        r = subprocess.run(base[:1] + ["-c", f"http.proxy={proxy}", "-c", f"https.proxy={proxy}"] + base[1:] + list(args), **kw)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} 失败：{(r.stderr or r.stdout).strip()[:300]}")
    return r


# ------------------------------------------------------------------ 配置

def mirrors(cfg: dict | None = None) -> list[dict]:
    return list((cfg or load_config()).get("mirrors") or [])


def find_mirror(name: str | None, cfg: dict | None = None) -> dict:
    ms = mirrors(cfg)
    if not ms:
        raise SystemExit("还没有镜像，先运行 mirror.py install --dir <目录>")
    if name is None:
        if len(ms) == 1:
            return ms[0]
        raise SystemExit(f"有多个镜像，用 --name 指定：{', '.join(m['name'] for m in ms)}")
    for m in ms:
        if m["name"] == name:
            return m
    raise SystemExit(f"没有叫「{name}」的镜像")


def save_mirror(m: dict) -> None:
    cfg = load_config()
    ms = [x for x in mirrors(cfg) if x["name"] != m["name"]] + [m]
    cfg["mirrors"] = ms
    save_config(cfg)


def default_remote(cfg: dict) -> str:
    repo = cfg.get("brain_repo")
    if repo and (Path(repo).expanduser() / ".git").exists():
        r = git(Path(repo).expanduser(), "remote", "get-url", "origin", check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    raise SystemExit("找不到知识仓库的远端地址，用 --remote 指定")


def task_name(m: dict) -> str:
    return TASK_PREFIX if m["name"] == "第二大脑" else f"{TASK_PREFIX}-{re.sub(r'[^A-Za-z0-9_-]', '_', m['name'])}"


# ------------------------------------------------------------------ 同步

def _porcelain(repo: Path, *paths: str) -> list[tuple[str, str]]:
    r = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *paths)
    out, parts, i = [], r.stdout.split("\0"), 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        code, path = e[:2], e[3:]
        if code[0] in "RC":   # 重命名后面多跟一个原路径
            i += 1
        out.append((code, path))
    return out


def remote_blob(repo: Path, branch: str, path: str) -> bytes | None:
    """远端分支上这个文件的内容；没有返回 None。"""
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"origin/{branch}:{path}"], capture_output=True, timeout=60, **kw)
    return r.stdout if r.returncode == 0 else None


def ensure_identity(repo: Path) -> None:
    """镜像要提交 inbox 笔记：没有可用的作者信息时，照抄 Agent 工作副本的（Dean 的机器上身份配在各仓库里，没有全局的）。"""
    if git(repo, "config", "user.email", check=False).stdout.strip():
        return
    cfg = load_config()
    src = Path(cfg["brain_repo"]).expanduser() if cfg.get("brain_repo") else None
    name = email = ""
    if src and (src / ".git").exists():
        name = git(src, "config", "user.name", check=False).stdout.strip()
        email = git(src, "config", "user.email", check=False).stdout.strip()
    git(repo, "config", "user.name", name or cfg.get("owner") or "second-brain")
    git(repo, "config", "user.email", email or "second-brain-mirror@localhost")


def write_status(repo: Path, m: dict, *, ok: bool, note: str, pushed: list[str] | None = None, held: list[str] | None = None) -> None:
    head = git(repo, "log", "-1", "--format=%h|%ci|%s", check=False).stdout.strip().split("|", 2)
    lines = [
        "---", "镜像: true", "---", "",
        f"# {m['name']} · 镜像状态", "",
        f"- 最近一次同步：{fmt(now_bj())}（{'成功' if ok else '失败'}）",
    ]
    if len(head) == 3:
        try:
            when = fmt(datetime.fromisoformat(head[1].replace(" ", "T", 1).replace(" ", "")))
        except ValueError:
            when = head[1]
        lines.append(f"- 远端最新：{head[0]} · {head[2]} · {when}")
    lines.append(f"- 每 {m.get('interval_min', 10)} 分钟自动同步一次；这份镜像只读，直接改的内容会被下次同步覆盖（改过的已跟踪文件会先备份到 ~/.second-brain/mirror-overwritten/）。")
    if m.get("inbox"):
        lines.append(f"- 想记一笔：在 `{m['inbox']}/` 里新建笔记，停笔 {SETTLE_SEC // 60} 分钟后自动推上去，下一轮编译并入正文。")
    if pushed:
        lines.append(f"- 这次推上去的笔记：{'、'.join(pushed)}")
    if held:
        lines.append(f"- 还在等停笔再推：{'、'.join(held)}")
    if not ok:
        lines.append(f"- 出错：{note}")
    (repo / STATUS_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def sync(m: dict, *, settle: int = SETTLE_SEC) -> dict:
    repo = Path(m["dir"]).expanduser()
    branch = m.get("branch") or "main"
    proxy = m.get("proxy") or ""
    inbox = (m.get("inbox") or "").strip("/")
    pushed, held, backed = [], [], []
    try:
        if not (repo / ".git").exists():
            repo.parent.mkdir(parents=True, exist_ok=True)
            git(None, "clone", "--branch", branch, m["remote"], str(repo), proxy=proxy, timeout=600)
        ensure_excludes(repo)
        git(repo, "fetch", "--prune", "origin", branch, proxy=proxy)
        # 1. 记下 inbox 里人写的笔记（新建或改过的）和它们的修改时间（reset 会改写文件）
        notes: dict[str, tuple[bytes, float]] = {}
        if inbox:
            for code, path in _porcelain(repo, inbox):
                f = repo / path
                if code.strip() != "D" and f.is_file():
                    notes[path] = (f.read_bytes(), f.stat().st_mtime)
        # 2. 其他改过的已跟踪文件先备份
        changed = [(c, p) for c, p in _porcelain(repo, ".") if c != "??" and not (inbox and p.startswith(inbox + "/"))]
        if changed:
            dest = SB_HOME / "mirror-overwritten" / f"{m['name']}-{now_bj().strftime('%Y%m%d-%H%M%S')}"
            for _, p in changed:
                src = repo / p
                if src.is_file():
                    (dest / p).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest / p)
                    backed.append(p)
        # 3. 对齐远端
        if git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip() != branch:
            git(repo, "checkout", "-B", branch, f"origin/{branch}")
        git(repo, "reset", "--hard", f"origin/{branch}")
        # 4. inbox 笔记写回；停笔够久的提交推送
        ready = []
        for path, (data, mtime) in notes.items():
            f = repo / path
            if remote_blob(repo, branch, path) == data:
                continue  # 远端已经有一模一样的（推过了）
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
            os.utime(f, (mtime, mtime))
            (ready if time.time() - mtime >= settle else held).append(path)
        if ready:
            ensure_identity(repo)
            git(repo, "add", "--", *ready)
            git(repo, "commit", "-m", f"inbox: 从本机镜像记下 {len(ready)} 条笔记", "--", *ready)
            r = git(repo, "push", "origin", f"HEAD:{branch}", proxy=proxy, check=False)
            if r.returncode != 0:
                git(repo, "reset", "--mixed", f"origin/{branch}")  # 撤掉本地提交、保留文件，下次再推
                raise RuntimeError(f"推送笔记失败（下次再试）：{(r.stderr or r.stdout).strip()[:200]}")
            pushed = [Path(p).name for p in ready]
        note = "ok"
        if backed:
            note = f"有 {len(backed)} 个改过的文件被远端版本覆盖，原文备份在 ~/.second-brain/mirror-overwritten/"
        res = {"name": m["name"], "status": "ok", "head": git(repo, "rev-parse", "--short", "HEAD").stdout.strip(),
               "pushed": pushed, "held": [Path(p).name for p in held], "backed_up": backed, "note": note}
        write_status(repo, m, ok=True, note=note, pushed=res["pushed"], held=res["held"])
        log(f"{m['name']} ok head={res['head']} pushed={len(pushed)} held={len(held)} backed={len(backed)}")
        record(m, ok=True, note=note)
        return res
    except Exception as e:  # noqa: BLE001 —— 计划任务里要把任何错误都记下来
        try:
            write_status(repo, m, ok=False, note=str(e))
        except Exception:  # noqa: BLE001
            pass
        log(f"{m['name']} 失败：{e}")
        record(m, ok=False, note=str(e))
        return {"name": m["name"], "status": "error", "error": str(e)}


def record(m: dict, *, ok: bool, note: str) -> None:
    f = SB_HOME / "mirror-status.json"
    try:
        st = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except json.JSONDecodeError:
        st = {}
    cur = st.get(m["name"], {})
    cur["last_run"] = fmt(now_bj())
    if ok:
        cur.update(last_ok=cur["last_run"], failures=0, last_error=None, note=note)
    else:
        cur.update(failures=int(cur.get("failures") or 0) + 1, last_error=note)
    st[m["name"]] = cur
    SB_HOME.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    if not ok and cur["failures"] in (6, 36):   # 连续失败约 1 小时 / 6 小时提醒一次
        toast(f"第二大脑镜像「{m['name']}」同步失败", note[:120])


def toast(title: str, body: str) -> None:
    if os.name != "nt":
        return
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "$x = $t.GetElementsByTagName('text'); $x.Item(0).AppendChild($t.CreateTextNode($env:T1)) > $null; $x.Item(1).AppendChild($t.CreateTextNode($env:T2)) > $null;"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('second-brain').Show([Windows.UI.Notifications.ToastNotification]::new($t))")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], env={**os.environ, "T1": title, "T2": body},
                       capture_output=True, timeout=30, creationflags=0x08000000)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ 安装

def ensure_excludes(repo: Path) -> None:
    f = repo / ".git" / "info" / "exclude"
    f.parent.mkdir(parents=True, exist_ok=True)
    have = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    add = [e for e in EXCLUDES if e not in have]
    if add:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(("\n" if have and have[-1] else "") + "# second-brain 本机镜像\n" + "\n".join(add) + "\n")


def obsidian_config_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "obsidian"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "obsidian"
    return Path.home() / ".config" / "obsidian"


def obsidian_running() -> bool:
    try:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Obsidian.exe", "/NH"], capture_output=True, text=True, timeout=20)
            return "obsidian.exe" in r.stdout.lower()
        r = subprocess.run(["pgrep", "-if", "obsidian"], capture_output=True, text=True, timeout=20)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def setup_obsidian(repo: Path, inbox: str) -> str:
    """库内设置：新笔记默认放 inbox；把这个文件夹登记成 Obsidian 的库（Obsidian 开着时不改它的库列表）。"""
    od = repo / ".obsidian"
    od.mkdir(exist_ok=True)
    app = od / "app.json"
    conf = json.loads(app.read_text(encoding="utf-8")) if app.exists() else {}
    if inbox:
        conf.setdefault("newFileLocation", "folder")
        conf.setdefault("newFileFolderPath", inbox)
    conf.setdefault("alwaysUpdateLinks", False)
    app.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    cfgdir = obsidian_config_dir()
    reg = cfgdir / "obsidian.json"
    if not cfgdir.exists():
        return "没找到 Obsidian 的配置目录（还没装或没打开过）：装好后在 Obsidian 里「打开文件夹作为仓库」选这个目录"
    data = json.loads(reg.read_text(encoding="utf-8")) if reg.exists() else {}
    vaults = data.setdefault("vaults", {})
    target = os.path.normcase(str(repo.resolve()))
    if any(os.path.normcase(str(v.get("path", ""))) == target for v in vaults.values()):
        return "Obsidian 里已经有这个库"
    if obsidian_running():
        return "Obsidian 正开着，没有改它的库列表：在 Obsidian 里「打开文件夹作为仓库」选这个目录即可"
    vaults[secrets.token_hex(8)] = {"path": str(repo.resolve()), "ts": int(time.time() * 1000)}
    reg.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return "已登记为 Obsidian 的库：打开 Obsidian，在库列表里选它"


def register_task(m: dict) -> str:
    if os.name != "nt":
        py = sys.executable
        return f"不是 Windows，没注册定时任务。可以加一行 crontab：*/{m.get('interval_min', 10)} * * * * {py} {Path(__file__).resolve()} sync --name {m['name']}"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else Path(sys.executable))
    script = str(Path(__file__).resolve())
    name = task_name(m)
    ps = f"""
$ErrorActionPreference = 'Stop'
$a = New-ScheduledTaskAction -Execute $env:SB_EXE -Argument ('"' + $env:SB_SCRIPT + '" sync --name "' + $env:SB_NAME + '"')
$t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes {int(m.get('interval_min', 10))})
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName $env:SB_TASK -Action $a -Trigger @($t1, $t2) -Settings $s -Description '第二大脑本机镜像：对齐远端，推送 inbox 笔记（second-brain skill 的 mirror.py）' -Force | Out-Null
"""
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "SB_EXE": exe, "SB_SCRIPT": script, "SB_NAME": m["name"], "SB_TASK": name}, timeout=60)
    if r.returncode != 0:
        raise SystemExit(f"注册计划任务失败：{(r.stderr or r.stdout).strip()[:300]}")
    return f"已注册计划任务 {name}：登录时和每 {m.get('interval_min', 10)} 分钟同步一次"


def unregister_task(m: dict) -> str:
    if os.name != "nt":
        return "不是 Windows：记得删掉 crontab 里那一行"
    r = subprocess.run(["schtasks", "/Delete", "/TN", task_name(m), "/F"], capture_output=True, text=True, timeout=30)
    return f"已删除计划任务 {task_name(m)}" if r.returncode == 0 else f"没有计划任务 {task_name(m)}"


def task_state(m: dict) -> str:
    if os.name != "nt":
        return "—"
    r = subprocess.run(["schtasks", "/Query", "/TN", task_name(m), "/FO", "LIST"], capture_output=True, text=True, timeout=30,
                       encoding="mbcs" if os.name == "nt" else "utf-8", errors="replace")
    if r.returncode != 0:
        return "未注册"
    m2 = re.search(r"(?:Status|状态):\s*(.+)", r.stdout)
    return m2.group(1).strip() if m2 else "已注册"


def cmd_install(a) -> dict:
    cfg = load_config()
    m = {
        "name": a.name,
        "dir": str(Path(a.dir).expanduser().resolve()),
        "remote": a.remote or default_remote(cfg),
        "branch": a.branch,
        "interval_min": a.interval,
        "inbox": "" if a.no_inbox else a.inbox,
        "proxy": a.proxy if a.proxy is not None else (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""),
    }
    save_mirror(m)
    repo = Path(m["dir"])
    out = {"mirror": m}
    out["first_sync"] = sync(m)
    if out["first_sync"]["status"] != "ok":
        return out
    if not a.no_obsidian:
        out["obsidian"] = setup_obsidian(repo, m["inbox"])
    if not a.no_task:
        out["task"] = register_task(m)
    return out


def cmd_status() -> dict:
    f = SB_HOME / "mirror-status.json"
    st = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return {"mirrors": [{**m, **st.get(m["name"], {}), "task": task_state(m)} for m in mirrors()]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="知识仓库的本机只读镜像（给 Obsidian 看）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--dir", required=True)
    i.add_argument("--name", default="第二大脑")
    i.add_argument("--remote")
    i.add_argument("--branch", default="main")
    i.add_argument("--interval", type=int, default=10)
    i.add_argument("--inbox", default="inbox/manual")
    i.add_argument("--no-inbox", action="store_true", help="不推送任何笔记（纯只读，例如镜像 brain-lake）")
    i.add_argument("--proxy", default=None, help="网络失败时改走的代理（默认取当前的 HTTPS_PROXY）")
    i.add_argument("--no-task", action="store_true")
    i.add_argument("--no-obsidian", action="store_true")
    s = sub.add_parser("sync")
    s.add_argument("--name")
    sub.add_parser("status")
    u = sub.add_parser("uninstall")
    u.add_argument("--name", required=True)
    u.add_argument("--delete", action="store_true", help="同时删掉镜像目录")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if a.cmd == "install":
        res = cmd_install(a)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["first_sync"]["status"] == "ok" else 1
    if a.cmd == "sync":
        targets = [find_mirror(a.name)] if a.name else mirrors()
        results = [sync(m) for m in targets]
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0 if all(r["status"] == "ok" for r in results) else 1
    if a.cmd == "status":
        print(json.dumps(cmd_status(), ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "uninstall":
        m = find_mirror(a.name)
        out = {"task": unregister_task(m)}
        cfg = load_config()
        cfg["mirrors"] = [x for x in mirrors(cfg) if x["name"] != m["name"]]
        save_config(cfg)
        if a.delete:
            shutil.rmtree(Path(m["dir"]).expanduser(), ignore_errors=True)
            out["deleted"] = m["dir"]
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())

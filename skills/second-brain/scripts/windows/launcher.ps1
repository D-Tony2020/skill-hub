# 计划任务 SecondBrainDaily 的入口（由同目录 register.ps1 注册：每天北京时间 22:00，以及登录后补跑）。
#
# 为什么进 Claude 容器：Claude 桌面版是 MSIX 打包应用，飞书 token 存在容器私有的注册表里，
# 编译时要用到的飞书湖同步、lark-cli 都在容器里；和 FeishuKbSync 一样，用 Invoke-CommandInDesktopPackage
# 在容器里运行 `python brain.py daily`。
#
# brain.py daily 自己负责：选要编译的日期（漏掉的最近 3 天会补）、加锁、收割、写卡、编译、校验、提交推送、
# 写 ~/.second-brain/logs/daily.log，失败时弹 Windows 通知。本脚本只负责启动，不等它结束。

$ErrorActionPreference = 'Continue'
$skill = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$script = Join-Path $skill 'scripts\brain.py'
$sbHome = if ($env:SECOND_BRAIN_HOME) { $env:SECOND_BRAIN_HOME } else { Join-Path $env:USERPROFILE '.second-brain' }
$logDir = Join-Path $sbHome 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'launcher.log'

function Write-LauncherLog([string]$msg) {
    Add-Content -Path $log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz') $msg" -Encoding UTF8
}

function Show-Alert([string]$msg) {
    try {
        [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
        $t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
        $texts = $t.GetElementsByTagName('text')
        $texts.Item(0).AppendChild($t.CreateTextNode('第二大脑每日编译没有启动')) | Out-Null
        $texts.Item(1).AppendChild($t.CreateTextNode("$msg 让 Claude 查看 ~/.second-brain/logs/launcher.log")) | Out-Null
        $aumid = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
        [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($aumid).Show([Windows.UI.Notifications.ToastNotification]::new($t))
    } catch {
        Write-LauncherLog "ALERT-TOAST-FAILED $($_.Exception.Message)"
    }
}

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python -or $python -like '*WindowsApps*') {
    $cand = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Programs\Python') -Filter python.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cand) { $python = $cand.FullName }
}
if (-not $python -or -not (Test-Path $script)) {
    Write-LauncherLog "FAIL 找不到 python 或 $script"
    Show-Alert '找不到 python 或编译脚本。'
    exit 4
}

$pkg = Get-AppxPackage -Name 'Claude' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $pkg) {
    Write-LauncherLog 'FAIL 没找到 Claude 桌面版的包'
    Show-Alert '没找到 Claude 桌面版。'
    exit 5
}
$appId = 'Claude'
try {
    $id = (Get-AppxPackageManifest -Package $pkg).Package.Applications.Application | Select-Object -First 1 -ExpandProperty Id
    if ($id) { $appId = $id }
} catch {}

try {
    Invoke-CommandInDesktopPackage -PackageFamilyName $pkg.PackageFamilyName -AppId $appId -PreventBreakaway `
        -Command "$env:WINDIR\System32\conhost.exe" `
        -Args "--headless `"$python`" -I `"$script`" daily"
    Write-LauncherLog "launched daily in $($pkg.PackageFamilyName)"
} catch {
    Write-LauncherLog "FAIL 进不了 Claude 容器：$($_.Exception.Message)"
    Show-Alert '进不了 Claude 容器。'
    exit 6
}
exit 0

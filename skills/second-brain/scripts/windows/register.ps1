# 注册 / 更新 Windows 计划任务 SecondBrainDaily（可以重复运行，结果不变）。
# 触发：每天北京时间 22:00（与本机时区无关：触发时间带 +08:00 偏移，即"跨时区同步"）+ 登录后 15 分钟补跑。
# 补跑不会重复编译：brain.py daily 只编还没编过的日期（21:45 前编昨天，之后编今天，漏掉的最近 3 天会补）。
# 只在用户登录时运行，不需要管理员权限。
param([string]$At = '22:00')
$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'launcher.ps1'
$taskName = 'SecondBrainDaily'

$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" `
    -Argument "--headless `"$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -ExecutionPolicy Bypass -File `"$launcher`""

$daily = New-ScheduledTaskTrigger -Daily -At (Get-Date)
$daily.StartBoundary = (Get-Date -Format 'yyyy-MM-dd') + "T$($At):00+08:00"
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$atLogon.Delay = 'PT15M'

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($daily, $atLogon) -Settings $settings -Principal $principal `
    -Description '第二大脑每日编译（skill-hub/skills/second-brain）：北京时间 22:00 在 Claude 容器里运行 brain.py daily —— 收割 Claude 会话、补会话卡、编译日回顾、校验、提交推送。日志 ~/.second-brain/logs/daily.log' `
    -Force | Out-Null

$t = Get-ScheduledTask -TaskName $taskName
$t | Select-Object TaskName, State | Format-List
($t.Triggers | ForEach-Object { $_.StartBoundary }) -join ' | '
(Get-ScheduledTaskInfo -TaskName $taskName).NextRunTime

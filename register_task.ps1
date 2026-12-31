param(
    [int]$IntervalMinutes = 30,
    [switch]$Unregister
)

$TaskName = "MercariSedoriWatcher"
$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BatPath = Join-Path $BaseDir "run_watcher_once.bat"

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "登録解除しました: $TaskName"
    exit 0
}

if (-not (Test-Path $BatPath)) {
    Write-Error "run_watcher_once.bat が見つかりません: $BatPath"
    exit 1
}

$SafeMinutes = [Math]::Max(15, $IntervalMinutes)
$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatPath`"" -WorkingDirectory $BaseDir
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $SafeMinutes)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Write-Host "登録完了: $TaskName（${SafeMinutes}分間隔・通知専用）"
Write-Host "解除するには: powershell -ExecutionPolicy Bypass -File .\register_task.ps1 -Unregister"

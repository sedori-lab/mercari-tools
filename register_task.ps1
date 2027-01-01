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
# /auto: 失敗しても画面を止めない（止めると次の回が始まらなくなる）
$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"`"$BatPath`" /auto`"" -WorkingDirectory $BaseDir
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $SafeMinutes)
# 前の回が終わっていなければ新しい回は始めない。20分で打ち切る（固まったままになるのを防ぐ）
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Write-Host "登録しました: $TaskName（${SafeMinutes}分おき・見るだけで購入などはしません）"
Write-Host "スマホのアプリにも結果を出すには、.env に PUSH_RESULTS=1 を書いてください（git と gh auth login が必要）"
Write-Host "解除するには: powershell -ExecutionPolicy Bypass -File .\register_task.ps1 -Unregister"

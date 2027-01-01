@echo off
rem 家のPCで新着チェックを動かすための準備。何度実行しても大丈夫。
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] 必要なライブラリを入れます...
python -m pip install -r requirements.txt
if errorlevel 1 goto :err

echo [2/3] ブラウザを確認します...
echo   Windows では標準の Microsoft Edge を使うので、追加のダウンロードはしません。

echo [3/3] サイトに接続せずに動作を確かめます...
python watcher.py --mock-file mock_items.json --dry-run
if errorlevel 1 goto :err

echo.
echo 準備ができました。
echo  - 通知を受け取るには config.example.env を .env という名前でコピーし、DISCORD_WEBHOOK_URL を書きます。
echo  - 30分おきに自動で動かすには、PowerShell で次を実行します:
echo      powershell -ExecutionPolicy Bypass -File .\register_task.ps1
pause
exit /b 0

:err
echo.
echo うまくいきませんでした。Python が入っているか（python --version）を確認してください。
pause
exit /b 1

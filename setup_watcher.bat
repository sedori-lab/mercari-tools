@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] Playwright を確認・インストールします...
python -m pip install --upgrade playwright
if errorlevel 1 goto :err
echo [2/3] Chromium ブラウザを導入します...
python -m playwright install chromium
if errorlevel 1 goto :err
echo [3/3] モックデータで安全にドライラン確認します...
python watcher.py --mock-file mock_items.json --dry-run
if errorlevel 1 goto :err
echo.
echo セットアップ完了！ .env を作成して DISCORD_WEBHOOK_URL を記入すると通知できます。
pause
exit /b 0
:err
echo.
echo エラーが発生しました。Python がインストールされているか確認してください。
pause
exit /b 1

@echo off
rem 新着チェックを1回だけ動かす。
rem   手で動かすとき:        run_watcher_once.bat            （失敗したら画面を止めて表示）
rem   タスクスケジューラから: run_watcher_once.bat /auto      （画面を止めない。止めると次回以降が動かなくなるため）
rem .env に PUSH_RESULTS=1 と書いておくと、結果を GitHub に送り、スマホのアプリとウィジェットに反映する。
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PUSH_RESULTS="
if exist ".env" (
  for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="PUSH_RESULTS" set "PUSH_RESULTS=%%B"
  )
)

if "%PUSH_RESULTS%"=="1" (
  git pull --rebase --autostash -q
)

python watcher.py --once
set "CODE=%ERRORLEVEL%"

if "%PUSH_RESULTS%"=="1" (
  git add seen_items.json status.json widget.json
  git diff --cached --quiet
  if errorlevel 1 (
    git commit -q -m "chore: 新着チェックの結果を更新（家のPC）"
    rem 生成ファイルだけなので、ぶつかったときは手元の新しい結果を優先する
    git pull --rebase -X theirs -q
    git push -q
    if errorlevel 1 echo GitHub への送信に失敗しました。ネット接続と gh auth login を確認してください。
  )
)

if not "%CODE%"=="0" (
  echo.
  echo 確認がうまくいきませんでした（終了コード %CODE%）。上のメッセージを見てください。
  if /i not "%~1"=="/auto" pause
)
exit /b %CODE%

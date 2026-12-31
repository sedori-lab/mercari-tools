@echo off
chcp 65001 >nul
cd /d "%~dp0"
python watcher.py --once
if errorlevel 1 pause

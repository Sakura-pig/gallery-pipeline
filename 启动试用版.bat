@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m eh_pipeline gui
) else (
  python -m eh_pipeline gui
)
if errorlevel 1 pause

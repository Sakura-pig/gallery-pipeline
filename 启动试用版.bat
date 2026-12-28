@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ERROR] Python 3.10+ not found. Please install Python first.
  pause
  exit /b 1
)
if not exist "eh_pipeline\__init__.py" (
  echo [ERROR] eh_pipeline source folder is missing next to this launcher.
  pause
  exit /b 1
)
%PY% -m eh_pipeline gui
if errorlevel 1 (
  echo.
  echo [ERROR] Failed to start. Run the install script first to install dependencies.
  pause
)

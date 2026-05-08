@echo off
setlocal

set "PROJECT=C:\Users\Acer\Documents\python_lessons\ai-chating-bot"
set "VENV_PY=%PROJECT%\.venv\Scripts\python.exe"
set "SYS_PY=py.exe"

cd /d "%PROJECT%" || (
  echo Failed to change directory to "%PROJECT%".
  exit /b 1
)

set "PYTHONPATH=%PROJECT%"

if exist "%VENV_PY%" (
  "%VENV_PY%" -u -m src.main
) else (
  "%SYS_PY%" -u -m src.main
)

endlocal

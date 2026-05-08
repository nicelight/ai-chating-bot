:: run_tg_conversational_bot.bat
@echo off
chcp 65001 >nul

:: === ПУТЬ К ПРОЕКТУ ===
set "PROJECT=C:\Users\Acer\Documents\python_lessons\ai-chating-bot"

:: === ИНТЕРПРЕТАТОР PYTHON ===
set "VENV_PY=%PROJECT%\.venv\Scripts\python.exe"
set "SYS_PY=py.exe"

:: === ПОДГОТОВКА ОКРУЖЕНИЯ ===
cd /d "%PROJECT%"
set "PYTHONPATH=%PROJECT%"

:: === ВЫБОР PYTHON И ЗАПУСК С ВИДИМЫМ ОКНОМ И ЖИВЫМИ ЛОГАМИ ===
if exist "%VENV_PY%" (
  "%VENV_PY%" -u -m src.main
) else (
  "%SYS_PY%" -u -m src.main
)

:: чтобы окно не закрылось мгновенно при ошибке, раскомментируй:
:: pause

$ErrorActionPreference = 'Stop'

$project = 'C:\Users\Acer\Documents\python_lessons\ai-chating-bot'
$venvPython = Join-Path $project '.venv\Scripts\python.exe'
$sysPython = 'py.exe'
$logPath = Join-Path $project 'logs\bot-autostart.log'

if ($Host.Name -eq 'ConsoleHost') {
    $raw = $Host.UI.RawUI
    $raw.BackgroundColor = 'DarkBlue'
    $raw.ForegroundColor = 'Gray'
    $raw.WindowTitle = 'Telegram Bot Console'
    Clear-Host
}

Set-Location $project
$env:PYTHONPATH = $project

if (Test-Path $venvPython) {
    & $venvPython -u -m src.main 2>&1 | Tee-Object -FilePath $logPath
} else {
    & $sysPython -u -m src.main 2>&1 | Tee-Object -FilePath $logPath
}

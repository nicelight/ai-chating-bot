$ErrorActionPreference = 'Stop'

$project = 'C:\Users\Acer\Documents\python_lessons\ai-chating-bot'
$venvPython = Join-Path $project '.venv\Scripts\python.exe'
$sysPython = 'py.exe'
$mainPath = Join-Path $project 'src\main.py'
$logPath = Join-Path $project 'logs\bot-autostart.log'

if ($Host.Name -eq 'ConsoleHost') {
    $raw = $Host.UI.RawUI
    $raw.BackgroundColor = 'DarkBlue'
    $raw.ForegroundColor = 'Gray'
    $raw.WindowTitle = 'Telegram Bot Console'
    Clear-Host
}

Set-Location (Join-Path $project 'src')
$env:PYTHONPATH = Join-Path $project 'src'

if (Test-Path $venvPython) {
    & $venvPython -u $mainPath 2>&1 | Tee-Object -FilePath $logPath
} else {
    & $sysPython -u $mainPath 2>&1 | Tee-Object -FilePath $logPath
}

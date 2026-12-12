$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) {
    $pyLauncher = Get-Command 'py' -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        & py -3 -m venv .venv
    } else {
        & python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not create the Python environment. Install Python 3.11 or newer, then run this file again.'
    }
}

& $pythonExe -c "import sys; raise SystemExit(sys.version_info < (3, 11))"
if ($LASTEXITCODE -ne 0) {
    throw 'Python 3.11 or newer is required. Recreate .venv with a supported Python version, then run this file again.'
}

if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
    Write-Host 'Created .env. Connect your account from the dashboard when you are ready.' -ForegroundColor Cyan
}

& $pythonExe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    throw 'Could not install dependencies. Check your internet connection and try again.'
}

Write-Host ''
Write-Host 'Open the dashboard address printed below. You can save drafts without connecting an account.' -ForegroundColor Green
Write-Host 'Keep this PowerShell window open (or run install_autostart.ps1 to run it in the background at sign-in).' -ForegroundColor DarkGray
Write-Host 'The launcher restarts the app after unexpected exits. Logs are in the logs folder.' -ForegroundColor DarkGray
Write-Host ''

& (Join-Path $PSScriptRoot 'run_bot.ps1')
Read-Host 'Press Enter to close this window'

# Starts Bluesky Automation Tool in the background at Windows sign-in
# so scheduled posts and feed checks can run without an open PowerShell window.
#   Install:   powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1
#   Remove:    powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1 -Uninstall
#   For multiple accounts, give each copy its own -TaskName, data folder and APP_PORT.
param([switch]$Uninstall, [string]$TaskName = 'Bluesky Automation Tool')

$ErrorActionPreference = 'Stop'

# Reuse this checkout's existing task to avoid launching two workers after upgrades.
if (-not $PSBoundParameters.ContainsKey('TaskName')) {
    $legacy = Get-ScheduledTask -TaskName 'Bluesky News Feed Bot' -ErrorAction SilentlyContinue
    if ($legacy -and $legacy.Actions.WorkingDirectory -contains $PSScriptRoot) {
        $TaskName = 'Bluesky News Feed Bot'
    }
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the '$taskName' startup task." -ForegroundColor Yellow
    return
}

$script = Join-Path $PSScriptRoot 'run_bot.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Installed '$taskName'. The app will start automatically when you sign in." -ForegroundColor Green
Write-Host "Start it now without signing out:  Start-ScheduledTask -TaskName '$taskName'" -ForegroundColor DarkGray

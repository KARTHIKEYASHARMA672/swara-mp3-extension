<#
.SYNOPSIS
    Installs a persistent Windows logon task (SwaraMP3LocalBridge) so the local TTS bridge
    runs automatically in the background on every sign-in (zero console window) and starts it now.
#>
$ErrorActionPreference = 'Stop'

$TaskName = 'SwaraMP3LocalBridge'
$ProjectRoot = $PSScriptRoot

$VenvPythonw = Join-Path $ProjectRoot '.venv\Scripts\pythonw.exe'
$PythonwCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
$PythonCmd = Get-Command python.exe -ErrorAction SilentlyContinue

if (Test-Path -LiteralPath $VenvPythonw) {
    $PyExe = $VenvPythonw
} elseif ($PythonwCmd) {
    $PyExe = $PythonwCmd.Source
} elseif ($PythonCmd) {
    $PyExe = $PythonCmd.Source
} else {
    throw 'Python executable not found on PATH.'
}

$Args = '-m server.run_bridge'

$Action = New-ScheduledTaskAction -Execute $PyExe -Argument $Args -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description 'SwaraMP3 Local Neural TTS & FFmpeg Bridge (127.0.0.1:18765)' `
    -Force | Out-Null

# Ensure any stale process on 18765 is cleared cleanly before starting scheduled task
try {
    & (Join-Path $ProjectRoot 'stop_bridge.bat') | Out-Null
} catch {
}

Start-ScheduledTask -TaskName $TaskName

$Healthy = $false
for ($i = 0; $i -lt 25; $i++) {
    Start-Sleep -Milliseconds 350
    try {
        $resp = Invoke-RestMethod -Uri 'http://127.0.0.1:18765/health' -TimeoutSec 2
        if ($resp.service -eq 'swaramp3-bridge' -and $resp.status -eq 'ok') {
            $Healthy = $true
            break
        }
    } catch {
    }
}

if (-not $Healthy) {
    throw 'SwaraMP3LocalBridge task started, but /health did not respond in time.'
}

Write-Host "[OK] Registered logon task '$TaskName' ($PyExe)"
Write-Host "[OK] SwaraMP3 bridge is running permanently at http://127.0.0.1:18765"

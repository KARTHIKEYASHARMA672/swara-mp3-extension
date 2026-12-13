<#
.SYNOPSIS
    Registers the SwaraMP3 Native Messaging host for Chrome and Microsoft Edge (HKCU, no admin required).
#>
$ErrorActionPreference = 'Stop'

$HostName = 'com.swaramp3.bridge'
$NativeHostDir = Join-Path $PSScriptRoot 'native_host'
$ManifestPath = Join-Path $NativeHostDir "$HostName.json"
$BatPath = Join-Path $NativeHostDir 'native_host.bat'
$IdentityPath = Join-Path $PSScriptRoot 'extension_identity.json'

if (-not (Test-Path -LiteralPath $BatPath)) {
    throw "Native host launcher not found: $BatPath"
}

$allowedOrigins = @('chrome-extension://noohiebiflegfffgnajjfdheedlgbldb/')
if (Test-Path -LiteralPath $IdentityPath) {
    $identity = Get-Content -LiteralPath $IdentityPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($identity.extension_id) {
        $allowedOrigins = @("chrome-extension://$($identity.extension_id)/")
    }
}

$manifestObj = [ordered]@{
    name            = $HostName
    description     = 'SwaraMP3 Local Neural TTS & FFmpeg Bridge'
    path            = $BatPath
    type            = 'stdio'
    allowed_origins = $allowedOrigins
}

$manifestJson = ($manifestObj | ConvertTo-Json -Depth 4) + [Environment]::NewLine
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ManifestPath, $manifestJson, $utf8NoBom)

$registryRoots = @(
    "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Perplexity\Comet\NativeMessagingHosts\$HostName"
)

foreach ($regKey in $registryRoots) {
    if (-not (Test-Path -LiteralPath $regKey)) {
        New-Item -Path $regKey -Force | Out-Null
    }
    Set-Item -Path $regKey -Value $ManifestPath
    $registeredValue = (Get-Item -Path $regKey).GetValue('')
    Write-Host "[OK] Registered $regKey -> $registeredValue"
}

Write-Host "[OK] Updated manifest path: $BatPath"
Write-Host "[OK] Allowed origins: $($allowedOrigins -join ', ')"

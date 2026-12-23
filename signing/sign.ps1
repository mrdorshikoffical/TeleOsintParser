# Sign TeleOsintParser.exe with the local self-signed code-signing certificate.
# Usage:  powershell -ExecutionPolicy Bypass -File sign.ps1 [-Exe <path>]
param(
    [string]$Exe = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Exe) { $Exe = Join-Path (Split-Path -Parent $here) "TeleOsintParser.exe" }

$signtool = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signtool) { throw "signtool.exe not found (install Windows SDK)." }

$pfx = Join-Path $here "teleosint-codesign.pfx"
$pwd = (Get-Content (Join-Path $here "password.txt") -Raw).Trim()

& $signtool.FullName sign /f $pfx /p $pwd /fd SHA256 `
    /tr http://timestamp.digicert.com /td SHA256 `
    /d "TeleOsint Parser" $Exe
if ($LASTEXITCODE -ne 0) { throw "signtool sign failed: $LASTEXITCODE" }

& $signtool.FullName verify /pa $Exe
if ($LASTEXITCODE -ne 0) { throw "signature verification failed: $LASTEXITCODE" }

Get-AuthenticodeSignature $Exe | Select-Object Status, @{n='Signer';e={$_.SignerCertificate.Subject}}

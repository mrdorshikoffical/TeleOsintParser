# Build TeleOsintParser.exe (single file) from .\teleosint and sign it.
# Usage:  powershell -ExecutionPolicy Bypass -File build_exe.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $root "teleosint"
$ico = Join-Path $root "assets\teleosint.ico"
$ver = Join-Path $root "assets\version.txt"
$work = Join-Path $env:TEMP "teleosint-build"

python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing PyInstaller..."
    python -m pip install --disable-pip-version-check pyinstaller
}

python -m PyInstaller --noconfirm --clean --onefile --console `
    --name TeleOsintParser `
    --icon $ico `
    --add-data "$src\templates;templates" `
    --add-data "$src\static;static" `
    --version-file $ver `
    --distpath $root `
    --workpath "$work\work" `
    --specpath $work `
    (Join-Path $src "app.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed: $LASTEXITCODE" }

& (Join-Path $root "signing\sign.ps1") -Exe (Join-Path $root "TeleOsintParser.exe")
Write-Host "Done:" (Join-Path $root "TeleOsintParser.exe")

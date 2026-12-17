$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

$Python = if ($env:PYTHON) { $env:PYTHON } else { ".venv\Scripts\python.exe" }
$PyInstaller = if ($env:PYINSTALLER) { $env:PYINSTALLER } else { ".venv\Scripts\pyinstaller.exe" }

Write-Host "==> Generating icons..."
& $Python packaging\make_icons.py

Write-Host "==> Building RecoverX for Windows..."
& $PyInstaller --noconfirm --clean packaging\RecoverX.spec

$ExePath = Join-Path $RootDir "dist\RecoverX\RecoverX.exe"
if ($env:SIGN_CERT_PFX) {
    Write-Host "==> Signing $ExePath..."
    $SignArgs = @("sign", "/fd", "SHA256", "/f", $env:SIGN_CERT_PFX)
    if ($env:SIGN_CERT_PASS) { $SignArgs += @("/p", $env:SIGN_CERT_PASS) }
    $SignArgs += @("/tr", "http://timestamp.digicert.com", "/td", "SHA256", $ExePath)
    & signtool.exe @SignArgs
}

Write-Host "==> Done: $ExePath"

# Windows setup (PowerShell):  powershell -ExecutionPolicy Bypass -File deploy\windows\setup.ps1
Set-Location (Join-Path $PSScriptRoot "..\..")
py -3.15 -m venv .venv 2>$null; if (-not (Test-Path .venv)) { py -3.14 -m venv .venv }
.\.venv\Scripts\python -m pip install -r requirements.txt
if (-not (Test-Path config.yaml)) { Copy-Item config.example.pc.yaml config.yaml }
New-Item -ItemType Directory -Force secrets | Out-Null
Write-Host "Next: edit config.yaml, put client_secret.json into secrets\, then run start.bat"

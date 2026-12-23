$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$plannerPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $plannerPython)) { throw 'Run .\Setup-Local.ps1 first.' }
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env'))) { throw 'Run .\Setup-Local.ps1 to create local settings.' }
& $plannerPython manage.py runserver 127.0.0.1:8000
if ($LASTEXITCODE -ne 0) { throw 'The local server stopped with an error.' }

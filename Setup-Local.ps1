param([string]$PythonPath = 'python', [switch]$CreateAdmin)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& $PythonPath -c "import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 12), 'Use Python 3.11 or 3.12. Pass -PythonPath to select it.'"
if ($LASTEXITCODE -ne 0) { throw 'Select Python 3.11 or 3.12 before continuing.' }
$plannerPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $plannerPython)) {
    & $PythonPath -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
& $plannerPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $plannerPython scripts/setup_local.py
if ($LASTEXITCODE -ne 0) { throw 'Environment configuration failed.' }
& $plannerPython manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Database setup failed.' }
& $plannerPython manage.py check
if ($LASTEXITCODE -ne 0) { throw 'Django checks failed.' }
if ($CreateAdmin) {
    & $plannerPython manage.py createsuperuser
    if ($LASTEXITCODE -ne 0) { throw 'Administrator creation did not finish.' }
}
Write-Output 'Setup complete. Run .\Start-Local.ps1, then open http://127.0.0.1:8000/.'

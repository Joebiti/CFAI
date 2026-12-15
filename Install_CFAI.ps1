param([string]$Python='python')
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
& $Python -m venv .venv
if($LASTEXITCODE -ne 0){throw 'Virtual environment creation failed.'}
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if($LASTEXITCODE -ne 0){throw 'Dependency installation failed.'}
Write-Output 'Installation complete. Run .\.venv\Scripts\python.exe Launch_CFAI2.py'

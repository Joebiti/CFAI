$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path '.\.venv\Scripts\python.exe') {
    & .\.venv\Scripts\python.exe Launch_CFAI2.py @args
} else {
    python Launch_CFAI2.py @args
}
exit $LASTEXITCODE

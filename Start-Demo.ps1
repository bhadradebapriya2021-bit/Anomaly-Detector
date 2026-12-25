$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$portable = Join-Path $PSScriptRoot '.runtime\python.exe'
if (Test-Path -LiteralPath $portable) {
    & $portable app.py --demo
} else {
    & python app.py --demo
}

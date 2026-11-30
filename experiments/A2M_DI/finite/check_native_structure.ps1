param([Parameter(Mandatory=$true)][string]$IsaacRoot)
$ErrorActionPreference = 'Stop'
$kitPython = Join-Path $IsaacRoot 'kit\python\python.exe'
$extensions = Join-Path $IsaacRoot 'extscache'
$libraries = @(Get-ChildItem -LiteralPath $extensions -Directory -Filter 'omni.usd.libs-*' |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'pxr\Usd\_usd.pyd') })
if ($libraries.Count -ne 1) { throw 'Expected one bundled OpenUSD library matching this Kit Python.' }
$oldLibrary = $env:A2M_USD_LIB
$originalPath = $env:PATH
try {
    $env:A2M_USD_LIB = $libraries[0].FullName
    $env:PATH = (Join-Path $env:A2M_USD_LIB 'bin') + [IO.Path]::PathSeparator + $originalPath
    & $kitPython -B (Join-Path $PSScriptRoot 'check_native_structure.py')
    if ($LASTEXITCODE -ne 0) { throw "OpenUSD inspection failed with code $LASTEXITCODE" }
} finally {
    $env:PATH = $originalPath
    $env:A2M_USD_LIB = $oldLibrary
}

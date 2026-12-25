[CmdletBinding()]
param([string]$OutputDir = (Join-Path $PSScriptRoot '..\build'))

$ErrorActionPreference = 'Stop'
$work = Join-Path $OutputDir ('test-' + [guid]::NewGuid().ToString('N'))
& (Join-Path $PSScriptRoot 'Build.ps1') -OutputDir $work
$cli = Join-Path $work 'haios.exe'
& $cli --version
if ($LASTEXITCODE -ne 0) { throw 'Version check failed' }
foreach ($topic in 'node list','node usage','image list','exp list','job log','task events','exp stop','exp start','exp delete','task create','job create','exp create') {
    $words = $topic.Split(' ')
    $helpText = & $cli @words --help
    if ($LASTEXITCODE -ne 0 -or ($helpText -join ' ') -notmatch $topic) { throw "Help failed for $topic" }
}
if (($helpText -join ' ') -notmatch '--snapshot') { throw 'Missing snapshot help' }
Write-Host 'Offline help PASS'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$refs = @('/reference:System.Net.Http.dll', '/reference:System.Security.dll', '/reference:System.Web.Extensions.dll')
$core = @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'Haios*.cs' -File | ForEach-Object FullName)
foreach ($case in 'QueryRegression','MutationRegression','AuthRegression') {
    $exe = Join-Path $work ($case + '.exe')
    & $compiler /nologo /target:exe /codepage:65001 "/main:$case" "/out:$exe" @refs @core (Join-Path $PSScriptRoot ($case + '.cs'))
    if ($LASTEXITCODE -ne 0) { throw "$case build failed" }
    if ($case -eq 'QueryRegression') { & $exe }
    else { & $exe (Join-Path $work ($case + '-data')) }
    if ($LASTEXITCODE -ne 0) { throw "$case failed" }
}

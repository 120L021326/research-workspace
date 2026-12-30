[CmdletBinding()]
param([string]$OutputDir = (Join-Path $PSScriptRoot '..\build'))

$ErrorActionPreference = 'Stop'
# Leave room for the journal's 64-digit name and atomic-write suffix on .NET Framework.
$work = Join-Path $OutputDir ('test-' + [guid]::NewGuid().ToString('N').Substring(0,16))
& (Join-Path $PSScriptRoot 'Build.ps1') -OutputDir $work
$cli = Join-Path $work 'haios.exe'
$version = & $cli --version
if ($LASTEXITCODE -ne 0 -or $version -ne 'haios 0.1.2+workspace.api-v2.5') { throw 'Version check failed' }
Write-Host $version
foreach ($topic in 'site','site configure','site trust','site probe','login','logout','auth status','node list','node usage','image list','exp list','job log','task events','exp stop','exp start','exp delete','task create','job create','exp create') {
    $words = $topic.Split(' ')
    $helpText = & $cli @words --help
    if ($LASTEXITCODE -ne 0 -or ($helpText -join ' ') -notmatch $topic) { throw "Help failed for $topic" }
}
if (($helpText -join ' ') -notmatch '--snapshot') { throw 'Missing snapshot help' }
$campusHelp = & $cli --site campus exp list --help
if ($LASTEXITCODE -ne 0 -or ($campusHelp -join ' ') -notmatch 'exp list') { throw 'Prefix help failed' }
Write-Host 'Offline help PASS'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$refs = @('/reference:System.Net.Http.dll', '/reference:System.Security.dll', '/reference:System.Web.Extensions.dll')
$core = @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'Haios*.cs' -File | ForEach-Object FullName)
foreach ($case in 'QueryRegression','MutationRegression','CampusTlsRegression','AuthRegression','SiteRegression') {
    $exe = Join-Path $work ($case + '.exe')
    & $compiler /nologo /target:exe /codepage:65001 "/main:$case" "/out:$exe" @refs @core (Join-Path $PSScriptRoot ($case + '.cs'))
    if ($LASTEXITCODE -ne 0) { throw "$case build failed" }
    if ($case -in 'QueryRegression','CampusTlsRegression') { & $exe }
    else { & $exe (Join-Path $work $case.Substring(0,3)) }
    if ($LASTEXITCODE -ne 0) { throw "$case failed" }
}

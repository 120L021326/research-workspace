[CmdletBinding()]
param([string]$OutputDir = (Join-Path $PSScriptRoot '..\build'))

$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'Windows x64 with the .NET Framework 4.8 C# compiler is required.'
}
$dir = [IO.Directory]::CreateDirectory($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)).FullName
$exe = Join-Path $dir 'haios.exe'
$refs = @('/reference:System.Net.Http.dll', '/reference:System.Security.dll', '/reference:System.Web.Extensions.dll')
$sources = @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'Haios*.cs' -File | ForEach-Object FullName)
& $compiler /nologo /target:exe /optimize+ /codepage:65001 "/out:$exe" @refs @sources
if ($LASTEXITCODE -ne 0) { throw "C# compiler exited with $LASTEXITCODE" }
Write-Host "Built $exe"

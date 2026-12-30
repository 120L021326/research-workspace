# End-to-end check in a fresh directory, without touching the user's PATH, skills or CLI.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$WorkDir, [Parameter(Mandatory)][string]$Python)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $WorkDir) { throw 'Use a new test directory.' }
$root = Split-Path -Parent $PSScriptRoot
$options = @{
    BinDir = Join-Path $WorkDir 'cli bin'
    SkillsDir = Join-Path $WorkDir 'skills'
    Target = Join-Path $WorkDir 'demo workspace'
    Name = 'demo'
    Title = 'Research demo'
    Objective = 'Verify the standalone installation'
    Python = $Python
}
$oldPath = $env:Path
& (Join-Path $root 'install.ps1') @options
if ($env:Path -cne $oldPath) { throw 'PATH changed unexpectedly' }
foreach ($item in 'skills\research-discovery\SKILL.md','skills\research-discovery\references\upstream-licenses.txt',
    'skills\managing-haios-workloads\SKILL.md','demo workspace\.agents\skills\manage-project-research\SKILL.md',
    'demo workspace\LICENSE','demo workspace\.gitattributes','cli bin\haios.exe') {
    if (-not (Test-Path -LiteralPath (Join-Path $WorkDir $item) -PathType Leaf)) { throw "Missing $item" }
}
$installed = Join-Path $WorkDir 'cli bin\haios.exe'
$version = & $installed --version
if ($LASTEXITCODE -ne 0 -or $version -ne 'haios 0.1.2+workspace.api-v2.5') { throw 'Unexpected CLI version' }
$siteHelp = & $installed site --help
if ($LASTEXITCODE -ne 0 -or ($siteHelp -join ' ') -notmatch 'site configure campus') { throw 'Site help failed' }
& $installed --site campus exp create --help
if ($LASTEXITCODE) { throw 'CLI help failed' }
& $Python -B -X utf8 (Join-Path $options.Target 'scripts\research.py') check
if ($LASTEXITCODE) { throw 'Workspace check failed' }
$auth = Get-Content -LiteralPath (Join-Path $options.Target 'research\authorization.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($auth.authorized -ne $false -or $auth.max_total_gpu_seconds -ne 0) { throw 'Unexpected authority' }
$blocked = $false
try { & (Join-Path $root 'install.ps1') @options }
catch { if ($_.Exception.Message -notlike 'Skill already exists:*') { throw }; $blocked = $true }
if (-not $blocked) { throw 'Reinstall was not blocked' }
Write-Host 'Installation PASS'

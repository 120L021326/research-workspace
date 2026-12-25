#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Name,
    [string]$Title,
    [string]$Objective,
    [string]$Target,
    [string]$LibraryRoot,
    [string]$Python,
    [string]$SkillsDir,
    [string]$BinDir,
    [switch]$SkipHaios,
    [switch]$SkipSkills,
    [switch]$AddToPath
)
$ErrorActionPreference = 'Stop'
if (-not $SkillsDir) {
    $codexDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
    $SkillsDir = Join-Path $codexDir 'skills'
}
if (-not $BinDir) { $BinDir = Join-Path $env:LOCALAPPDATA 'Programs\research-workspace\bin' }
$BinDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BinDir)
$SkillsDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($SkillsDir)
$cli = Join-Path $BinDir 'haios.exe'
if ($AddToPath -and ($SkipHaios -or $BinDir.Contains(';'))) { throw 'Invalid -AddToPath combination or bin path.' }

# Check conflicts before installing anything. Existing tools and custom skills belong to the user.
$skills = @()
if (-not $SkipSkills) {
    $skills += 'research-discovery'
    if (-not $SkipHaios) { $skills += 'managing-haios-workloads' }
}
foreach ($skill in $skills) {
    $dest = Join-Path $SkillsDir $skill
    if (Test-Path -LiteralPath $dest) { throw "Skill already exists: $dest. Use -SkipSkills or a different -SkillsDir." }
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot "skills\$skill\SKILL.md"))) { throw "Missing skill: $skill" }
}
if (-not $SkipHaios) {
    if ((Test-Path -LiteralPath $cli) -or (Test-Path -LiteralPath (Join-Path $BinDir 'haios.LICENSE'))) {
        throw "CLI or license already exists in $BinDir. Use -SkipHaios or a different -BinDir."
    }
    if ($AddToPath -and (Get-Command haios -ErrorAction SilentlyContinue)) {
        throw 'Another haios is already on PATH. Omit -AddToPath and use the new executable by its absolute path.'
    }
}

$create = $Name -or $Title -or $Objective -or $Target -or $LibraryRoot
if ($create) {
    if (-not ($Name -and $Title -and $Objective)) { throw 'Supply -Name, -Title and -Objective together.' }
    if ($Target -and (Test-Path -LiteralPath $Target)) { throw 'Choose a new workspace directory.' }
    $pyArgs = @()
    if (-not $Python) {
        if (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue) {
            $Python = 'py.exe'
            $pyArgs = @('-3')
        } else { $Python = 'python.exe' }
    }
    & $Python @pyArgs -B -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'
    if ($LASTEXITCODE -ne 0) { throw 'Specify -Python with the path to a Python 3.10+ interpreter.' }
    $pyArgs += @('-B','-X','utf8',(Join-Path $PSScriptRoot 'create_workspace.py'),'--name',$Name,'--title',$Title,'--objective',$Objective)
    if ($Target) { $pyArgs += @('--target',$Target) }
    if ($LibraryRoot) { $pyArgs += @('--library-root',$LibraryRoot) }
}

if (-not $SkipHaios) {
    & (Join-Path $PSScriptRoot 'haios\Build.ps1') -OutputDir $BinDir
    & $cli --version
    if ($LASTEXITCODE -ne 0) { throw 'CLI version check failed.' }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'LICENSE') -Destination (Join-Path $BinDir 'haios.LICENSE') -ErrorAction Stop
}
foreach ($skill in $skills) {
    $dest = Join-Path $SkillsDir $skill
    [void][IO.Directory]::CreateDirectory($SkillsDir)
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "skills\$skill") -Destination $dest -Recurse
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'LICENSE') -Destination $dest
    Write-Host "Installed $dest"
}
if ($AddToPath) {
    # Preserve unexpanded variables and the existing registry value type.
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    try {
        $raw = $key.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $kind = if ($null -eq $raw) { [Microsoft.Win32.RegistryValueKind]::ExpandString } else { $key.GetValueKind('Path') }
        if (([Environment]::ExpandEnvironmentVariables([string]$raw) -split ';') -notcontains $BinDir) {
            $updated = if ($raw) { $raw.TrimEnd(';') + ';' + $BinDir } else { $BinDir }
            $key.SetValue('Path', $updated, $kind)
        }
    } finally { $key.Dispose() }
    if (($env:Path -split ';') -notcontains $BinDir) { $env:Path += ';' + $BinDir }
    Write-Host 'Updated user PATH. Restart your editor or sign out and back in to refresh existing processes.'
}
if ($create) {
    & $Python @pyArgs
    if ($LASTEXITCODE -ne 0) { throw 'Workspace creation failed. Installed components are retained. Retry with create_workspace.py.' }
}
Write-Host 'Done. No HAIOS login or workload was requested.'

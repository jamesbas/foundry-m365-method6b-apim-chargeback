#Requires -Version 7.0
<#
.SYNOPSIS
    Imports the Copilot Studio solution from copilot-studio/solution/ into the Power Platform
    environment, or (-Export) exports it from the environment into that folder (BUILD-SPEC 8.3).

.DESCRIPTION
    Import (default): `pac solution pack` the unpacked folder into out/solution/<name>.zip, then
    `pac solution import --publish-changes` into POWER_PLATFORM_ENVIRONMENT_ID. Importing an
    unmanaged solution that's already there updates it in place, so rerunning is safe. Prints the
    solution's version before and after. -SettingsFile passes a deployment settings file for
    connection references (create one with `pac solution create-settings`).

    -Export: `pac solution export` (unmanaged) into out/, then `pac solution unpack` into a
    temporary folder that replaces copilot-studio/solution/. Use it after building or changing the
    agent in Copilot Studio, then review the diff and commit. The export holds no secrets:
    connections stay in the environment, and the connector's client secret is never part of a
    solution.

    -Mock: the same, for the test-only solution built against the mock connector
    (scripts/30-build-connector.ps1 -Mock), in copilot-studio/solution-mock/ (default name
    fm6bMethod6bMock), so it never replaces the real solution. No azd environment needed.

    Runs anywhere (Power Platform APIs are public). Needs the pac CLI and `pac auth create`.
    Supports -WhatIf.

.PARAMETER PowerPlatformEnvironmentId
    Environment to use. Default: POWER_PLATFORM_ENVIRONMENT_ID from azd.

.PARAMETER SolutionName
    Unique name of the solution. Default: the UniqueName in copilot-studio/solution/Other/Solution.xml,
    else PP_SOLUTION_NAME from azd, else Method6BChargeback.

.EXAMPLE
    ./scripts/35-import-solution.ps1 -Export
    ./scripts/35-import-solution.ps1
    ./scripts/35-import-solution.ps1 -Mock -Export -PowerPlatformEnvironmentId <id>
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment,
    [switch]$Export,
    [string]$SolutionName,
    [string]$SettingsFile,
    [switch]$Mock,
    [string]$PowerPlatformEnvironmentId
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SolutionDir = Join-Path $RepoRoot $(if ($Mock) { 'copilot-studio/solution-mock' } else { 'copilot-studio/solution' })
$OutDir = Join-Path $RepoRoot 'out/solution'

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Invoke-Pac([string[]]$Arguments) {
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList $Arguments
    if ($r.ExitCode -ne 0) { throw "pac $($Arguments[0..1] -join ' ') failed: $($r.StdErr)$($r.StdOut)" }
    return $r.StdOut
}

function Get-SolutionVersion([string]$EnvironmentId, [string]$Name) {
    <# The solution's version in the environment, or '' if it isn't there. Parses the pac table output. #>
    $line = (Invoke-Pac @('solution', 'list', '--environment', $EnvironmentId)) -split "`n" | Where-Object { $_ -match "^\s*$([regex]::Escape($Name))\s" } | Select-Object -First 1
    if (-not $line) { return '' }
    $version = [regex]::Matches($line, '(?<=\s)\d+(?:\.\d+){1,3}(?=\s)') | Select-Object -Last 1 | ForEach-Object Value
    return $(if ($version) { $version } else { 'present' })
}

if ($Mock) {
    try { $values = Get-AzdEnvironment -Environment $Environment } catch { $values = @{} }
} else {
    $values = Get-AzdEnvironment -Environment $Environment
}
$envId = if ($PowerPlatformEnvironmentId) { $PowerPlatformEnvironmentId } else { Get-Value $values 'POWER_PLATFORM_ENVIRONMENT_ID' }
if (-not $envId) { throw 'No Power Platform environment. Pass -PowerPlatformEnvironmentId or run: azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>' }
if (-not (Get-Command 'pac' -ErrorAction SilentlyContinue)) { throw 'The pac CLI is not installed. See scripts/00-check-prereqs.ps1.' }
$auth = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('auth', 'list')
if ($auth.ExitCode -ne 0 -or $auth.StdOut -notmatch '\*') { throw "No active pac auth profile. Run: pac auth create --environment $envId" }

$solutionXml = Join-Path $SolutionDir 'Other/Solution.xml'
$name = $SolutionName
if (-not $name -and (Test-Path $solutionXml)) { $name = [string]([xml](Get-Content $solutionXml -Raw)).ImportExportXml.SolutionManifest.UniqueName }
if ($Mock -and $name -and $name -eq (Get-Value $values 'PP_SOLUTION_NAME' 'Method6BChargeback')) { throw "The mock solution can't be the real solution '$name'. Use another -SolutionName." }
if (-not $name) { $name = if ($Mock) { 'fm6bMethod6bMock' } else { Get-Value $values 'PP_SOLUTION_NAME' 'Method6BChargeback' } }
New-Item -ItemType Directory -Path $OutDir -Force -WhatIf:$false | Out-Null
$zip = Join-Path $OutDir "$name.zip"

if ($Export) {
    if (-not $PSCmdlet.ShouldProcess($SolutionDir, "Export solution $name from $envId and replace the unpacked folder")) { return }
    Invoke-Pac @('solution', 'export', '--name', $name, '--path', $zip, '--environment', $envId, '--overwrite') | Out-Null
    $staging = Join-Path $OutDir "unpack-$name"
    if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
    Invoke-Pac @('solution', 'unpack', '--zipfile', $zip, '--folder', $staging, '--packagetype', 'Unmanaged') | Out-Null
    New-Item -ItemType Directory -Path $SolutionDir -Force | Out-Null
    Get-ChildItem $SolutionDir -Force | Where-Object { $_.Name -ne '.gitkeep' } | Remove-Item -Recurse -Force
    Copy-Item (Join-Path $staging '*') $SolutionDir -Recurse -Force
    Remove-Item $staging -Recurse -Force
    Write-Host "Exported $name ($(Get-SolutionVersion $envId $name)) into $([IO.Path]::GetRelativePath($RepoRoot, $SolutionDir)). Review with git diff, then commit." -ForegroundColor Green
    return
}

if (-not (Test-Path $solutionXml)) {
    throw 'copilot-studio/solution has no unpacked solution yet. Build the agent in Copilot Studio (copilot-studio/README.md), then run: ./scripts/35-import-solution.ps1 -Export'
}
$before = Get-SolutionVersion $envId $name
if ($PSCmdlet.ShouldProcess($envId, "Import solution $name (in the environment: $(if ($before) { $before } else { 'not yet' }))")) {
    Invoke-Pac @('solution', 'pack', '--zipfile', $zip, '--folder', $SolutionDir, '--packagetype', 'Unmanaged') | Out-Null
    $importArgs = @('solution', 'import', '--path', $zip, '--environment', $envId, '--publish-changes')
    if ($SettingsFile) { $importArgs += @('--settings-file', $SettingsFile) }
    Invoke-Pac $importArgs | Out-Null
    $after = Get-SolutionVersion $envId $name
    Write-Host "Imported ${name}: $(if ($before) { $before } else { 'new' }) -> $after." -ForegroundColor Green
}

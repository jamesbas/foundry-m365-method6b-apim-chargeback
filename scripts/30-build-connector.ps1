#Requires -Version 7.0
<#
.SYNOPSIS
    Renders the custom connector from its templates and creates or updates it in the Power Platform
    environment, inside the solution (BUILD-SPEC 8.2).

.DESCRIPTION
    Without -Deploy: renders copilot-studio/connector/ into out/connector/ (git-ignored) from the
    azd environment (APIM_GATEWAY_HOST, TARGET_AGENT_NAME, ENTRA_CONNECTOR_APP_ID,
    ENTRA_GATEWAY_APP_ID, AZURE_TENANT_ID, GATEWAY_AUTH_MODE) and validates it. Read-only.

    -Deploy: also runs `pac connector create` (first time) or `pac connector update` (later) in
    POWER_PLATFORM_ENVIRONMENT_ID, adding the connector to the solution. The connector is found by
    its title, "Foundry Agent Gateway (6B)".

    Never writes, prints or sends a client secret. After the first deploy, a maker opens the
    connector in the maker portal (Security tab), pastes the connector app's client secret and
    saves, then copies the connector's redirect URL into the azd environment:
        azd env set CONNECTOR_REDIRECT_URI <redirect URL>
        ./scripts/05-entra-apps.ps1
    Runs anywhere: the Power Platform APIs are public. Needs `pac auth create` first. Supports -WhatIf.

.PARAMETER Deploy
    Create or update the connector in the Power Platform environment.

.PARAMETER SolutionName
    Unique name of the solution. Default: PP_SOLUTION_NAME from azd, else the UniqueName in
    copilot-studio/solution/Other/Solution.xml, else Method6BChargeback.

.EXAMPLE
    ./scripts/30-build-connector.ps1
    ./scripts/30-build-connector.ps1 -Deploy
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment,
    [switch]$Deploy,
    [string]$SolutionName
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Title = 'Foundry Agent Gateway (6B)'
$OutDir = Join-Path $RepoRoot 'out/connector'

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Get-SolutionName([hashtable]$Values, [string]$Explicit) {
    if ($Explicit) { return $Explicit }
    $fromAzd = Get-Value $Values 'PP_SOLUTION_NAME'
    if ($fromAzd) { return $fromAzd }
    $solutionXml = Join-Path $RepoRoot 'copilot-studio/solution/Other/Solution.xml'
    if (Test-Path $solutionXml) {
        $unique = ([xml](Get-Content $solutionXml -Raw)).ImportExportXml.SolutionManifest.UniqueName
        if ($unique) { return [string]$unique }
    }
    return 'Method6BChargeback'
}

function Find-ConnectorId([string]$EnvironmentId) {
    <# The connector with our title, or ''. Stops if the list can't be read, so it never creates a duplicate. #>
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('connector', 'list', '--environment', $EnvironmentId, '--json')
    if ($r.ExitCode -ne 0) { throw "pac connector list failed: $($r.StdErr)$($r.StdOut)" }
    # VERIFY: the field names in `pac connector list --json` (checked on the first run).
    # ConvertFrom-JsonText returns the parsed array as one object; don't wrap it in @() again.
    $parsed = ConvertFrom-JsonText $r.StdOut
    $items = if ($parsed -is [array]) { $parsed } else { @($parsed) }
    $matched = @($items | Where-Object { $_ -is [hashtable] } | Where-Object {
            $item = $_
            @('DisplayName', 'displayName', 'Name', 'name', 'Title', 'title') | Where-Object { $item.ContainsKey($_) -and $item[$_] -eq $Title }
        })
    if ($matched.Count -gt 1) { throw "$($matched.Count) connectors are titled '$Title'. Delete the extras in the maker portal, then rerun." }
    if ($matched.Count -eq 0) { return '' }
    foreach ($k in 'ConnectorId', 'connectorId', 'connectorid', 'Id', 'id') {
        if ($matched[0].ContainsKey($k) -and $matched[0][$k]) { return [string]$matched[0][$k] }
    }
    throw "Found the connector '$Title' but couldn't read its ID from pac connector list. Pass it to pac connector update by hand."
}

$values = Get-AzdEnvironment -Environment $Environment
$authMode = Get-Value $values 'GATEWAY_AUTH_MODE' 'gatewayAudience'
$settings = [ordered]@{
    host             = Get-Value $values 'APIM_GATEWAY_HOST'
    agent            = Get-Value $values 'TARGET_AGENT_NAME'
    'client-id'      = Get-Value $values 'ENTRA_CONNECTOR_APP_ID'
    'tenant-id'      = Get-Value $values 'AZURE_TENANT_ID'
    'auth-mode'      = $authMode
    'gateway-app-id' = Get-Value $values 'ENTRA_GATEWAY_APP_ID'
}
$missing = @($settings.Keys | Where-Object { $_ -ne 'gateway-app-id' -and -not $settings[$_] })
if ($missing) { throw "Missing azd values for: $($missing -join ', '). Run scripts/01-discover.ps1, scripts/05-entra-apps.ps1 and scripts/20-ensure-agent.py first." }

# Render (writes only to out/, which is git-ignored).
$python = Get-PythonCommand
$renderArgs = @('-m', 'scripts.lib.connector', 'render', '--out', $OutDir)
foreach ($k in $settings.Keys) { $renderArgs += @("--$k", [string]$settings[$k]) }
Push-Location $RepoRoot
try { & $python[0] @($python | Select-Object -Skip 1) @renderArgs } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw "Rendering the connector failed (exit code $LASTEXITCODE)." }
if (-not $Deploy) {
    Write-Host 'Next: ./scripts/30-build-connector.ps1 -Deploy (needs POWER_PLATFORM_ENVIRONMENT_ID and pac auth create).'
    return
}

$envId = Get-Value $values 'POWER_PLATFORM_ENVIRONMENT_ID'
if (-not $envId) { throw 'POWER_PLATFORM_ENVIRONMENT_ID is not set. Run: azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>' }
if (-not (Get-Command 'pac' -ErrorAction SilentlyContinue)) { throw 'The pac CLI is not installed. See scripts/00-check-prereqs.ps1.' }
$auth = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('auth', 'list')
if ($auth.ExitCode -ne 0 -or $auth.StdOut -notmatch '\*') { throw "No active pac auth profile. Run: pac auth create --environment $envId" }

$solution = Get-SolutionName $values $SolutionName
$connectorId = Find-ConnectorId $envId
$files = @('--api-definition-file', (Join-Path $OutDir 'apiDefinition.swagger.json'), '--api-properties-file', (Join-Path $OutDir 'apiProperties.json'), '--environment', $envId, '--solution-unique-name', $solution)
if ($connectorId) {
    if ($PSCmdlet.ShouldProcess("$Title ($connectorId)", "Update the connector in solution $solution")) {
        $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList (@('connector', 'update', '--connector-id', $connectorId) + $files)
        if ($r.ExitCode -ne 0) { throw "pac connector update failed: $($r.StdErr)$($r.StdOut)" }
        Write-Host "Updated connector '$Title' in solution $solution." -ForegroundColor Green
    }
} elseif ($PSCmdlet.ShouldProcess($Title, "Create the connector in solution $solution")) {
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList (@('connector', 'create') + $files)
    if ($r.ExitCode -ne 0) { throw "pac connector create failed: $($r.StdErr)$($r.StdOut). The solution '$solution' must exist in the environment first (docs/demo-runbook.md section 6)." }
    Write-Host "Created connector '$Title' in solution $solution." -ForegroundColor Green
}

Write-Host ''
Write-Host 'Manual steps (maker portal, then a tenant admin):' -ForegroundColor Yellow
Write-Host "  1. Power Apps > Custom connectors > $Title > Security: paste the client secret of the connector"
Write-Host '     app (create it in Entra under Certificates & secrets) and select Update connector. Never save it to a file.'
Write-Host '  2. Copy the Redirect URL shown there, then: azd env set CONNECTOR_REDIRECT_URI <URL>; ./scripts/05-entra-apps.ps1'
Write-Host '  3. Grant admin consent on the connector app if not done yet (docs/demo-runbook.md section 4).'

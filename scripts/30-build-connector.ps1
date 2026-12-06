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
    its title, "Foundry Agent Gateway 6B". If the solution doesn't exist yet, it's created first
    (pac solution init, pack and import, with publisher -PublisherName / -PublisherPrefix).

    -Mock: renders and deploys the test-only "Foundry Gateway 6B Mock" instead: the same
    operation and schemas, no authentication, and custom code (copilot-studio/connector/mock/
    script.csx) that answers like the gateway (200, 429 with Retry-After for #throttle, 403 for
    #quota, 400 for stream: true) without calling anything. Needs no Azure values, VNet link or
    Entra app, so the
    Copilot Studio agent and topic can be built in any Power Platform environment. Use it in a
    separate solution, never in place of the real connector.

    Never writes, prints or sends a client secret. After the first deploy, a maker opens the
    connector in the maker portal (Security tab), pastes the connector app's client secret and
    saves, then copies the connector's redirect URL into the azd environment:
        azd env set CONNECTOR_REDIRECT_URI <redirect URL>
        ./scripts/05-entra-apps.ps1
    Runs anywhere: the Power Platform APIs are public. Needs `pac auth create` first. Supports -WhatIf.

.PARAMETER Deploy
    Create or update the connector in the Power Platform environment.

.PARAMETER Mock
    Render (and with -Deploy, deploy) the test-only mock connector.

.PARAMETER PowerPlatformEnvironmentId
    Environment to deploy to. Default: POWER_PLATFORM_ENVIRONMENT_ID from azd.

.PARAMETER PublisherName
    Publisher unique name when the solution has to be created. Default: Method6B.

.PARAMETER PublisherPrefix
    Publisher customization prefix when the solution has to be created. Default: NAME_PREFIX from
    azd, else fm6b.

.PARAMETER SolutionName
    Unique name of the solution. Default: PP_SOLUTION_NAME from azd, else the UniqueName in
    copilot-studio/solution/Other/Solution.xml, else Method6BChargeback.

.EXAMPLE
    ./scripts/30-build-connector.ps1
    ./scripts/30-build-connector.ps1 -Deploy
    ./scripts/30-build-connector.ps1 -Mock -Deploy -PowerPlatformEnvironmentId <id> -SolutionName fm6bMethod6bMock
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment,
    [switch]$Deploy,
    [string]$SolutionName,
    [switch]$Mock,
    [string]$PowerPlatformEnvironmentId,
    [string]$PublisherName = 'Method6B',
    [string]$PublisherPrefix
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Title = if ($Mock) { 'Foundry Gateway 6B Mock' } else { 'Foundry Agent Gateway 6B' }
$OutDir = Join-Path $RepoRoot $(if ($Mock) { 'out/connector-mock' } else { 'out/connector' })

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Get-RealSolutionName([hashtable]$Values) {
    $fromAzd = Get-Value $Values 'PP_SOLUTION_NAME'
    if ($fromAzd) { return $fromAzd }
    $solutionXml = Join-Path $RepoRoot 'copilot-studio/solution/Other/Solution.xml'
    if (Test-Path $solutionXml) {
        $unique = ([xml](Get-Content $solutionXml -Raw)).ImportExportXml.SolutionManifest.UniqueName
        if ($unique) { return [string]$unique }
    }
    return 'Method6BChargeback'
}

function Get-SolutionName([hashtable]$Values, [string]$Explicit) {
    if ($Mock) {
        # The mock lives in its own solution (as in 35-import-solution.ps1 -Mock), never the real one.
        $name = $Explicit
        $mockXml = Join-Path $RepoRoot 'copilot-studio/solution-mock/Other/Solution.xml'
        if (-not $name -and (Test-Path $mockXml)) { $name = [string]([xml](Get-Content $mockXml -Raw)).ImportExportXml.SolutionManifest.UniqueName }
        if (-not $name) { $name = 'fm6bMethod6bMock' }
        if ($name -eq (Get-RealSolutionName $Values)) { throw "The mock connector can't go in the real solution '$name'. Use another -SolutionName." }
        return $name
    }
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

function Test-SolutionExist([string]$EnvironmentId, [string]$Name) {
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('solution', 'list', '--environment', $EnvironmentId)
    if ($r.ExitCode -ne 0) { throw "pac solution list failed: $($r.StdErr)$($r.StdOut)" }
    return [bool]($r.StdOut -split "`n" | Where-Object { $_ -match "^\s*$([regex]::Escape($Name))\s" })
}

function Initialize-Solution([string]$EnvironmentId, [string]$Name, [string]$Publisher, [string]$Prefix) {
    <# Creates an empty unmanaged solution: pac solution init (the folder name is the solution name), pack, import. #>
    if ($Name -notmatch '^[A-Za-z][A-Za-z0-9_]*$') { throw "Solution name '$Name' must start with a letter and use letters, digits or underscores." }
    $root = Join-Path ([IO.Path]::GetTempPath()) ("fm6b-solution-" + [guid]::NewGuid().ToString('N'))
    $folder = Join-Path $root $Name
    [void][IO.Directory]::CreateDirectory($folder)
    try {
        Push-Location $folder
        try { $init = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('solution', 'init', '--publisher-name', $Publisher, '--publisher-prefix', $Prefix) } finally { Pop-Location }
        if ($init.ExitCode -ne 0) { throw "pac solution init failed: $($init.StdErr)$($init.StdOut)" }
        $zip = Join-Path $root "$Name.zip"
        $pack = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('solution', 'pack', '--zipfile', $zip, '--folder', (Join-Path $folder 'src'), '--packagetype', 'Unmanaged')
        if ($pack.ExitCode -ne 0) { throw "pac solution pack failed: $($pack.StdErr)$($pack.StdOut)" }
        $import = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('solution', 'import', '--path', $zip, '--environment', $EnvironmentId)
        if ($import.ExitCode -ne 0) { throw "pac solution import failed: $($import.StdErr)$($import.StdOut)" }
    } finally {
        [IO.Directory]::Delete($root, $true)
    }
    if (-not (Test-SolutionExist $EnvironmentId $Name)) { throw "Solution $Name was imported but isn't listed in the environment yet. Rerun in a minute." }
    Write-Host "Created solution $Name (publisher $Publisher, prefix $Prefix)." -ForegroundColor Green
}

function Find-ConnectorId([string]$EnvironmentId) {
    <# The connector with our title, or ''. Stops if the list can't be read, so it never creates a duplicate. #>
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('connector', 'list', '--environment', $EnvironmentId, '--json')
    if ($r.ExitCode -ne 0) { throw "pac connector list failed: $($r.StdErr)$($r.StdOut)" }
    # pac 1.48.2 `connector list --json`: an array of { ConnectorId, Name, DisplayName, ConnectorType, ... }
    # (seen live); with no connectors it prints nothing.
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

if ($Mock) {
    # The mock needs no Azure values; an azd environment is optional.
    try { $values = Get-AzdEnvironment -Environment $Environment } catch { $values = @{} }
} else {
    $values = Get-AzdEnvironment -Environment $Environment
}

# Render (writes only to out/, which is git-ignored).
$python = Get-PythonCommand
$renderArgs = @('-m', 'scripts.lib.connector', 'render', '--out', $OutDir)
if ($Mock) {
    $renderArgs += '--mock'
} else {
    $settings = [ordered]@{
        host             = Get-Value $values 'APIM_GATEWAY_HOST'
        agent            = Get-Value $values 'TARGET_AGENT_NAME'
        'client-id'      = Get-Value $values 'ENTRA_CONNECTOR_APP_ID'
        'tenant-id'      = Get-Value $values 'AZURE_TENANT_ID'
        'auth-mode'      = Get-Value $values 'GATEWAY_AUTH_MODE' 'gatewayAudience'
        'gateway-app-id' = Get-Value $values 'ENTRA_GATEWAY_APP_ID'
    }
    $missing = @($settings.Keys | Where-Object { $_ -ne 'gateway-app-id' -and -not $settings[$_] })
    if ($missing) { throw "Missing azd values for: $($missing -join ', '). Run scripts/01-discover.ps1, scripts/05-entra-apps.ps1 and scripts/20-ensure-agent.py first." }
    foreach ($k in $settings.Keys) { $renderArgs += @("--$k", [string]$settings[$k]) }
}
Push-Location $RepoRoot
try { & $python[0] @($python | Select-Object -Skip 1) @renderArgs } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw "Rendering the connector failed (exit code $LASTEXITCODE)." }
if (-not $Deploy) {
    Write-Host "Next: ./scripts/30-build-connector.ps1 $(if ($Mock) { '-Mock ' })-Deploy (needs the environment ID and pac auth create)."
    return
}

$envId = if ($PowerPlatformEnvironmentId) { $PowerPlatformEnvironmentId } else { Get-Value $values 'POWER_PLATFORM_ENVIRONMENT_ID' }
if (-not $envId) { throw 'No Power Platform environment. Pass -PowerPlatformEnvironmentId or run: azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>' }
if (-not (Get-Command 'pac' -ErrorAction SilentlyContinue)) { throw 'The pac CLI is not installed. See scripts/00-check-prereqs.ps1.' }
$auth = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('auth', 'list')
if ($auth.ExitCode -ne 0 -or $auth.StdOut -notmatch '\*') { throw "No active pac auth profile. Run: pac auth create --environment $envId" }

$solution = Get-SolutionName $values $SolutionName
if (-not (Test-SolutionExist $envId $solution)) {
    $prefix = if ($PublisherPrefix) { $PublisherPrefix } else { Get-Value $values 'NAME_PREFIX' 'fm6b' }
    if ($PSCmdlet.ShouldProcess($envId, "Create the empty solution $solution (publisher $PublisherName, prefix $prefix)")) {
        Initialize-Solution $envId $solution $PublisherName $prefix
    } else {
        return
    }
}
$connectorId = Find-ConnectorId $envId
$files = @('--api-definition-file', (Join-Path $OutDir 'apiDefinition.swagger.json'), '--api-properties-file', (Join-Path $OutDir 'apiProperties.json'), '--environment', $envId, '--solution-unique-name', $solution)
if ($Mock) { $files += @('--script-file', (Join-Path $OutDir 'script.csx')) }
if ($connectorId) {
    if ($PSCmdlet.ShouldProcess("$Title ($connectorId)", "Update the connector in solution $solution")) {
        $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList (@('connector', 'update', '--connector-id', $connectorId) + $files)
        if ($r.ExitCode -ne 0) { throw "pac connector update failed: $($r.StdErr)$($r.StdOut)" }
        Write-Host "Updated connector '$Title' in solution $solution." -ForegroundColor Green
    }
} elseif ($PSCmdlet.ShouldProcess($Title, "Create the connector in solution $solution")) {
    $r = Invoke-NativeCommand -FilePath 'pac' -ArgumentList (@('connector', 'create') + $files)
    if ($r.ExitCode -ne 0) { throw "pac connector create failed: $($r.StdErr)$($r.StdOut)" }
    Write-Host "Created connector '$Title' in solution $solution." -ForegroundColor Green
}

Write-Host ''
if ($Mock) {
    Write-Host 'Next (Copilot Studio): build the agent and the Ask Foundry topic against this connector (copilot-studio/README.md, "Try it with the mock").' -ForegroundColor Yellow
    Write-Host 'The connection needs no sign-in. Send a message containing #throttle for the 429 path, or #quota for the quota 403.'
    return
}
Write-Host 'Manual steps (maker portal, then a tenant admin):' -ForegroundColor Yellow
Write-Host "  1. Power Apps > Custom connectors > $Title > Security: paste the client secret of the connector"
Write-Host '     app (create it in Entra under Certificates & secrets) and select Update connector. Never save it to a file.'
Write-Host '  2. Copy the Redirect URL shown there, then: azd env set CONNECTOR_REDIRECT_URI <URL>; ./scripts/05-entra-apps.ps1'
Write-Host '  3. Grant admin consent on the connector app if not done yet (docs/demo-runbook.md section 4).'

#Requires -Version 7.0
<#
.SYNOPSIS
    Discovers the Azure resources this repo can reuse, decides reuse or create for each, picks
    APIM_PATH, writes the decisions to azd and the reuse ledger, and prints the reuse table.

.DESCRIPTION
    BUILD-SPEC section 4 (discovery order 4.1, reuse matrix 4.2, ledger 4.3) and 7.4 (APIM path).
    Read-only against Azure, Entra and the companion repo: it runs az show/list/graph/rest GET
    calls and `azd env get-values` only. It writes only this repo's azd environment
    (`azd env set`) and .azure/<env>/reuse-ledger.json. Rerunning with no changes in Azure gives
    the same ledger.

    Runs anywhere. The Foundry agent row needs the private project endpoint, so run it from the
    jump box to include agents; elsewhere that row is skipped with the standard message.

    This script gathers facts; scripts/lib/discovery.py makes every decision (one function per
    reuse-matrix row, with its fitness check) so tests/test_discovery.py can test them.
    If anything stops discovery (more than one candidate, an unfit resource, address overlap),
    nothing is written and the exit code is 1.

.PARAMETER Environment
    azd environment. Defaults to the selected one.

.PARAMETER AllowCreateOnUnfit
    Create a new resource when a found one fails its fitness check, instead of stopping.

.PARAMETER SkipAgents
    Don't call the Foundry data plane, even from inside the VNet.

.EXAMPLE
    ./scripts/01-discover.ps1
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with console output.')]
[CmdletBinding()]
param(
    [string]$Environment,
    [switch]$AllowCreateOnUnfit,
    [switch]$SkipAgents
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
# Management-plane API versions, the same as the companion repo uses for these resource types.
$ApiVersionFoundry = '2025-04-01-preview'
$ApiVersionApim = '2024-05-01'
$ReferenceTables = @((Get-Content -Raw (Join-Path $PSScriptRoot 'lib/reference_tables.json') | ConvertFrom-Json).tables.name)

function Write-Step([string]$Text) { Write-Host "-- $Text" -ForegroundColor Cyan }

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Invoke-Graph([string]$Query, [string]$SubscriptionId) {
    $r = Get-AzJson @('graph', 'query', '--graph-query', $Query, '--subscriptions', $SubscriptionId, '--first', '1000')
    if ($null -eq $r) { throw 'Resource Graph query failed. Is the resource-graph extension installed (az extension add --name resource-graph)?' }
    $rows = @($r['data'])
    if ($rows.Count -ge 1000) { throw 'Resource Graph returned 1000 rows; narrow the scope (discovery reads one page).' }
    return , $rows
}

# ------------------------------------------------------------------------------ azd values
Write-Step 'Reading azd environments (read-only)'
$own = Get-AzdEnvironment -Environment $Environment
foreach ($name in 'AZURE_ENV_NAME', 'AZURE_SUBSCRIPTION_ID', 'AZURE_RESOURCE_GROUP') {
    if (-not (Get-Value $own $name)) { throw "Missing azd value $name. Set it with azd env set (BUILD-SPEC 6.1)." }
}
$envName = Get-Value $own 'AZURE_ENV_NAME'
$subscriptionId = Get-Value $own 'AZURE_SUBSCRIPTION_ID'
$resourceGroup = Get-Value $own 'AZURE_RESOURCE_GROUP'

$companion = @{}
$companionPath = Get-Value $own 'COMPANION_REPO_PATH'
$companionEnv = Get-Value $own 'COMPANION_ENV_NAME'
if ($companionPath -and $companionEnv) {
    try {
        $companion = Get-AzdEnvironment -Environment $companionEnv -Cwd $companionPath
        Write-Host "   companion environment '$companionEnv': $($companion.Count) values"
    } catch {
        Write-Warning "Couldn't read the companion azd environment; continuing with Resource Graph. $($_.Exception.Message)"
    }
    if ((Get-Value $companion 'AZURE_ENV_NAME') -eq $envName) { throw "This repo's azd environment name must differ from the companion's ('$envName')." }
} else {
    Write-Host '   COMPANION_REPO_PATH or COMPANION_ENV_NAME not set: using Resource Graph only.'
}

$parameters = [ordered]@{
    namePrefix    = Get-Value $own 'NAME_PREFIX' 'fm6b'
    ppRegion1     = Get-Value $own 'PP_REGION1' 'eastus'
    ppRegion2     = Get-Value $own 'PP_REGION2' 'westus'
    ppVnet1Prefix = Get-Value $own 'PP_VNET1_PREFIX' '10.251.0.0/24'
    ppVnet2Prefix = Get-Value $own 'PP_VNET2_PREFIX' '10.252.0.0/24'
    gatewayVnetPrefix = Get-Value $own 'GATEWAY_VNET_PREFIX' '10.253.0.0/24'
    gatewayAuthMode = Get-Value $own 'GATEWAY_AUTH_MODE' 'gatewayAudience'
    deployJumpbox = (Get-Value $own 'DEPLOY_JUMPBOX' 'false') -eq 'true'
}

# ------------------------------------------------------------------------------ Azure facts
Write-Step "Resource group and Resource Graph ($resourceGroup)"
$rgExists = $null -ne (Get-AzJson @('group', 'show', '--name', $resourceGroup, '--subscription', $subscriptionId))
$scopeGroups = @($resourceGroup)
$companionRg = Get-Value $own 'COMPANION_RESOURCE_GROUP'
if ($companionRg -and $companionRg -ne $resourceGroup) { $scopeGroups += $companionRg }
$inList = ($scopeGroups | ForEach-Object { "'$_'" }) -join ','
$resources = @()
if ($rgExists) {
    $resources = Invoke-Graph "resources | where resourceGroup in~ ($inList) | project id, name, type=tolower(type), location, resourceGroup, kind, sku, tags, identity, properties | order by id asc" $subscriptionId
}
Write-Host "   $($resources.Count) resources in scope"
$subscriptionVnets = Invoke-Graph "resources | where type =~ 'microsoft.network/virtualnetworks' | project id, name, location, addressPrefixes=properties.addressSpace.addressPrefixes, peerings=properties.virtualNetworkPeerings | order by id asc" $subscriptionId

function Select-Type([string]$Type) { $resources | Where-Object { $_['type'] -eq $Type } }

Write-Step 'Foundry model deployments, project connections and private endpoint DNS'
$modelDeployments = @{}
foreach ($a in Select-Type 'microsoft.cognitiveservices/accounts') {
    $list = Get-AzJson @('cognitiveservices', 'account', 'deployment', 'list', '--name', $a['name'], '--resource-group', $a['resourceGroup'], '--subscription', $subscriptionId)
    $modelDeployments[$a['id'].ToLowerInvariant()] = @(@($list) | Where-Object { $_ } | ForEach-Object {
            @{ name = $_['name']; model = $_['properties']['model']['name']; version = $_['properties']['model']['version']; skuName = $_['sku']['name']; capacity = $_['sku']['capacity']; provisioningState = $_['properties']['provisioningState'] }
        })
}
$projectConnections = @{}
foreach ($p in Select-Type 'microsoft.cognitiveservices/accounts/projects') {
    $list = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($p['id'])/connections?api-version=$ApiVersionFoundry")
    $projectConnections[$p['id'].ToLowerInvariant()] = @(if ($list) { @($list['value']) | ForEach-Object { @{ name = $_['name']; category = $_['properties']['category'] } } })
}
$peDnsZones = @{}
foreach ($pe in Select-Type 'microsoft.network/privateendpoints') {
    $links = @(@($pe['properties']['privateLinkServiceConnections']) | Where-Object { $_ -and "$($_['properties']['privateLinkServiceId'])" -match '/providers/Microsoft\.CognitiveServices/accounts/' })
    if ($links.Count -eq 0) { continue }
    $groups = Get-AzJson @('network', 'private-endpoint', 'dns-zone-group', 'list', '--endpoint-name', $pe['name'], '--resource-group', $pe['resourceGroup'], '--subscription', $subscriptionId)
    $peDnsZones[$pe['id'].ToLowerInvariant()] = @(@($groups) | Where-Object { $_ } | ForEach-Object { @($_['privateDnsZoneConfigs']) } | ForEach-Object {
            @{ zoneId = $_['privateDnsZoneId']; recordSets = @($_['recordSets']).Count }
        })
}

$dnsZoneARecords = @{}
foreach ($z in Select-Type 'microsoft.network/privatednszones') {
    # Only APIM gateway zones (path A): the delegated VNets resolve the gateway host through them.
    if ($z['name'] -notlike '*.azure-api.net') { continue }
    $records = Get-AzJson @('network', 'private-dns', 'record-set', 'a', 'list', '--zone-name', $z['name'], '--resource-group', $z['resourceGroup'], '--subscription', $subscriptionId)
    $dnsZoneARecords[$z['id'].ToLowerInvariant()] = @(@($records) | Where-Object { $_ } | ForEach-Object {
            @{ name = $_['name']; ips = @(@($_['aRecords']) | Where-Object { $_ } | ForEach-Object { [string]$_['ipv4Address'] }) }
        })
}

Write-Step 'Workspace tables and saved functions'
$workspaceTables = @{}
$workspaceFunctions = @{}
foreach ($w in Select-Type 'microsoft.operationalinsights/workspaces') {
    $tables = @{}
    foreach ($t in $ReferenceTables) {
        $table = Get-AzJson @('monitor', 'log-analytics', 'workspace', 'table', 'show', '--resource-group', $w['resourceGroup'], '--workspace-name', $w['name'], '--name', $t, '--subscription', $subscriptionId)
        $tables[$t] = if ($table) { @(@($table['schema']['columns']) | ForEach-Object { @{ name = $_['name']; type = $_['type'] } }) } else { $null }
    }
    $workspaceTables[$w['id'].ToLowerInvariant()] = $tables
    $saved = Get-AzJson @('monitor', 'log-analytics', 'workspace', 'saved-search', 'list', '--resource-group', $w['resourceGroup'], '--workspace-name', $w['name'], '--subscription', $subscriptionId)
    $workspaceFunctions[$w['id'].ToLowerInvariant()] = @(@($saved) | Where-Object { $_ -and $_['functionAlias'] } | ForEach-Object { [string]$_['functionAlias'] } | Sort-Object)
}

Write-Step 'APIM before snapshot (APIs, loggers, diagnostics, diagnostic settings)'
$apimSnapshots = @{}
foreach ($s in Select-Type 'microsoft.apimanagement/service') {
    $snapshot = @{}
    foreach ($child in 'apis', 'loggers', 'diagnostics') {
        $list = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($s['id'])/$($child)?api-version=$ApiVersionApim")
        $snapshot[$(if ($child -eq 'apis') { 'apiIds' } else { $child })] = @(if ($list) { @($list['value']) | ForEach-Object { [string]$_['name'] } | Sort-Object })
        if ($child -eq 'loggers' -and $list) {
            # Only type and target: logger credentials are never read into the facts.
            $snapshot['loggerDetails'] = @(@($list['value']) | ForEach-Object { @{ name = [string]$_['name']; loggerType = [string]$_['properties']['loggerType']; resourceId = [string]$_['properties']['resourceId'] } })
        }
    }
    $settings = Get-AzJson @('monitor', 'diagnostic-settings', 'list', '--resource', $s['id'])
    # A setting can name categories or category groups (allLogs, audit); keep both.
    $snapshot['diagnosticSettings'] = @(@($settings) | Where-Object { $_ } | ForEach-Object {
        @{
            name           = [string]$_['name']
            workspaceId    = [string]$_['workspaceId']
            categories     = @(@($_['logs']) | Where-Object { $_ -and $_['enabled'] -and $_['category'] } | ForEach-Object { [string]$_['category'] })
            categoryGroups = @(@($_['logs']) | Where-Object { $_ -and $_['enabled'] -and $_['categoryGroup'] } | ForEach-Object { [string]$_['categoryGroup'] })
        }
        })
    $apimSnapshots[$s['id'].ToLowerInvariant()] = $snapshot
}

Write-Step 'Role assignments on the Foundry projects, Application Insights and workspaces (BUILD-SPEC 7.9)'
$roleAssignments = @{}
$rbacScopes = @(Select-Type 'microsoft.cognitiveservices/accounts/projects') + @(Select-Type 'microsoft.insights/components') + @(Select-Type 'microsoft.operationalinsights/workspaces')
foreach ($r in $rbacScopes) {
    $list = Get-AzJson @('role', 'assignment', 'list', '--scope', $r['id'], '--include-inherited', '--subscription', $subscriptionId)
    $roleAssignments[$r['id'].ToLowerInvariant()] = @(@($list) | Where-Object { $_ } | ForEach-Object {
            @{ id = $_['id']; scope = $_['scope']; principalId = $_['principalId']; roleDefinitionId = $_['roleDefinitionId']; description = [string]$_['description'] }
        })
}

Write-Step 'Entra: test user group and app registrations'
$groups = @{}
foreach ($g in @((Get-Value $own 'TEST_USER_GROUP_ID'), (Get-Value $companion 'TEST_USER_GROUP_ID')) | Where-Object { $_ } | Sort-Object -Unique) {
    $groups[$g] = $null -ne (Get-AzJson @('ad', 'group', 'show', '--group', $g))
}
$entraApps = @{}
foreach ($role in 'gateway', 'connector') {
    $display = "$($parameters.namePrefix)-6b-$role"
    $apps = Get-AzJson @('ad', 'app', 'list', '--display-name', $display)
    $entraApps[$display] = @(@($apps) | Where-Object { $_ -and $_['displayName'] -eq $display } | ForEach-Object { @{ appId = $_['appId']; id = $_['id'] } })
}

$agents = @{ reachable = $false; message = 'Skipped (-SkipAgents)' }
if (-not $SkipAgents) {
    Write-Step 'Foundry agents (data plane; needs the VNet)'
    $endpoint = Get-Value $own 'FOUNDRY_PROJECT_ENDPOINT' (Get-Value $companion 'FOUNDRY_PROJECT_ENDPOINT')
    $projects = @(Select-Type 'microsoft.cognitiveservices/accounts/projects')
    if (-not $endpoint -and $projects.Count -eq 1) {
        $parts = $projects[0]['name'] -split '/'
        $endpoint = "https://$($parts[0]).services.ai.azure.com/api/projects/$($parts[1])"
    }
    $agents = if ($endpoint) { Get-FoundryAgentList -Endpoint $endpoint } else { @{ reachable = $false; message = 'No project endpoint to call' } }
    Write-Host "   $(if ($agents.reachable) { "$(@($agents.items).Count) agents" } else { $agents.message })"
}

# ------------------------------------------------------------------------------ decide
$facts = [ordered]@{
    schemaVersion           = 1
    environmentName         = $envName
    subscriptionId          = $subscriptionId
    resourceGroup           = $resourceGroup
    resourceGroupExists     = $rgExists
    parameters              = $parameters
    overrides               = $own
    companion               = $companion
    resources               = $resources
    subscriptionVnets       = $subscriptionVnets
    modelDeployments        = $modelDeployments
    projectConnections      = $projectConnections
    privateEndpointDnsZones = $peDnsZones
    dnsZoneARecords         = $dnsZoneARecords
    workspaceTables         = $workspaceTables
    workspaceFunctions      = $workspaceFunctions
    apimSnapshots           = $apimSnapshots
    roleAssignments         = $roleAssignments
    groups                  = $groups
    entraApps               = $entraApps
    agents                  = $agents
}

$ledgerPath = Join-Path $RepoRoot ".azure/$envName/reuse-ledger.json"
$work = Join-Path ([IO.Path]::GetTempPath()) "fm6b-discover-$PID"
New-Item -ItemType Directory $work -Force | Out-Null
try {
    $factsPath = Join-Path $work 'facts.json'
    $resultPath = Join-Path $work 'result.json'
    # Facts hold the companion's azd values: keep them out of the repo and delete them afterwards.
    [IO.File]::WriteAllText($factsPath, ($facts | ConvertTo-Json -Depth 100), [Text.UTF8Encoding]::new($false))

    Write-Host ''
    $python = Get-PythonCommand
    $pyArgs = @($python | Select-Object -Skip 1) + @('-m', 'scripts.lib.discovery', '--facts', $factsPath, '--ledger', $ledgerPath, '--result', $resultPath)
    if ($AllowCreateOnUnfit) { $pyArgs += '--allow-create-on-unfit' }
    Push-Location $RepoRoot
    try { & $python[0] @pyArgs; $code = $LASTEXITCODE } finally { Pop-Location }
    if ($code -eq 2) { Write-Error 'Discovery stopped (see above). Nothing was written.' -ErrorAction Continue; exit 1 }
    if ($code -ne 0) { throw "scripts/lib/discovery.py failed (exit code $code)." }
    $result = ConvertFrom-JsonText (Get-Content -Raw $resultPath)
} finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------------------ write azd
$changed = 0
$keys = @($result['azdValues'].Keys | Sort-Object)
foreach ($key in $keys) {
    $value = [string]$result['azdValues'][$key]
    if ((Get-Value $own $key) -ceq $value) { continue }
    $set = Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('env', 'set', $key, $value, '--environment', $envName)
    if ($set.ExitCode -ne 0) { throw "azd env set $key failed: $($set.StdErr)" }
    Write-Host "   azd env set $key"
    $changed++
}
Write-Host "azd environment '$envName': $changed value(s) changed, $($keys.Count - $changed) unchanged."
Write-Host 'Next: review the table. Then azd provision (with the operator''s go-ahead), or M2 for the Power Platform network.'

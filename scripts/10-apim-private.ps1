#Requires -Version 7.0
<#
.SYNOPSIS
    Makes the APIM gateway private for paths B and C: consumer check, typed confirmation, ledger
    record of the before value, then publicNetworkAccess = Disabled (BUILD-SPEC 7.4).

.DESCRIPTION
    Path A (internal-mode APIM) is already private: the script says so and changes nothing.

    Paths B and C, after `azd provision` created the inbound private endpoint:
    1. Checks the instance has an approved private endpoint connection. Learn ("Connect privately
       to API Management by using an inbound private endpoint"): public network access can be
       disabled only after a private endpoint exists, only on an existing instance.
    2. Consumer check: lists the instance's APIs, products and subscriptions, then the last 30 days
       of ApiManagementGatewayLogs grouped by API and caller IP, flagging callers outside private
       ranges. Without gateway logs it shows the Requests metric instead (validation item V8).
    3. With -WhatIf, stops after listing.
    4. Asks for the APIM name to be typed.
    5. Path B (reused APIM): records the current publicNetworkAccess in the reuse ledger first, so
       teardown can offer to restore it.
    6. Sets publicNetworkAccess to Disabled and waits until the update finishes.

    Runs anywhere (management plane and Log Analytics query API only). Idempotent: rerunning on a
    private instance changes nothing. Never prints keys or tokens.

.PARAMETER Environment
    azd environment. Defaults to the selected one.

.PARAMETER TimeoutMinutes
    How long to wait for the APIM update. Default 60.

.EXAMPLE
    ./scripts/10-apim-private.ps1 -WhatIf
    ./scripts/10-apim-private.ps1
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment,
    [int]$TimeoutMinutes = 60
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
# The companion repo's APIM API version (BUILD-SPEC Appendix A).
$ApiVersion = '2024-05-01'

function Get-Value([hashtable]$Values, [string]$Name) {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return ''
}

function Test-PrivateAddress([string]$Address) {
    <# RFC 1918, shared address space (RFC 6598), loopback, link-local and IPv6 unique local. #>
    $ip = $null
    if (-not [System.Net.IPAddress]::TryParse($Address, [ref]$ip)) { return $false }
    if ($ip.IsIPv4MappedToIPv6) { $ip = $ip.MapToIPv4() }
    if ($ip.AddressFamily -eq 'InterNetworkV6') {
        $b = $ip.GetAddressBytes()
        return $ip.Equals([System.Net.IPAddress]::IPv6Loopback) -or ($b[0] -band 0xFE) -eq 0xFC -or ($b[0] -eq 0xFE -and ($b[1] -band 0xC0) -eq 0x80)
    }
    $b = $ip.GetAddressBytes()
    return $b[0] -eq 10 -or $b[0] -eq 127 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or
    ($b[0] -eq 192 -and $b[1] -eq 168) -or ($b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127) -or ($b[0] -eq 169 -and $b[1] -eq 254)
}

function Get-ApimChild([string]$ApimId, [string]$Child) {
    $list = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$ApimId/$($Child)?api-version=$ApiVersion")
    if (-not $list) { return @() }
    return @($list['value'])
}

function Invoke-Ledger([string[]]$Arguments) {
    $python = Get-PythonCommand
    Push-Location $RepoRoot
    try { & $python[0] @($python | Select-Object -Skip 1) -m scripts.lib.ledger @Arguments } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "Updating the reuse ledger failed (exit code $LASTEXITCODE)." }
}

$values = Get-AzdEnvironment -Environment $Environment
$envName = Get-Value $values 'AZURE_ENV_NAME'
$path = Get-Value $values 'APIM_PATH'
if (-not $path) { throw 'APIM_PATH is not set. Run ./scripts/01-discover.ps1 first.' }
if ($path -eq 'A') {
    Write-Host 'APIM_PATH = A: the APIM is in internal VNet mode and has no public gateway endpoint. Nothing to change.' -ForegroundColor Green
    Write-Host 'Check it with smoke tests S1 (from the jump box) and S2 (from outside the VNet): scripts/25-smoke-gateway.py.'
    return
}

$apimId = Get-Value $values 'APIM_ID'
if (-not $apimId) { throw 'APIM_ID is not set. Run azd provision first (path C creates the APIM).' }
$apimName = $apimId.Split('/')[-1]
$ledger = Join-Path $RepoRoot ".azure/$envName/reuse-ledger.json"

$apim = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($apimId)?api-version=$ApiVersion")
if (-not $apim) { throw "Couldn't read APIM $apimName." }
$props = $apim['properties']
Write-Host "APIM $apimName ($($apim['sku']['name'])), path $path, publicNetworkAccess $($props['publicNetworkAccess'])"

$approved = @(@($props['privateEndpointConnections']) | Where-Object {
        $_ -and $_['properties']['privateLinkServiceConnectionState']['status'] -eq 'Approved'
    })
if ($approved.Count -eq 0) {
    throw 'The APIM has no approved private endpoint connection. Run azd provision first; public access can only be disabled after a private endpoint exists (Learn).'
}
Write-Host "Approved private endpoint connections: $($approved.Count)"

if ($props['publicNetworkAccess'] -eq 'Disabled') {
    Write-Host 'Public network access is already Disabled. Nothing to change.' -ForegroundColor Green
    return
}

# ------------------------------------------------------------------------------ consumer check
Write-Host ''
Write-Host '== Consumer check (BUILD-SPEC 7.4, V8)' -ForegroundColor Cyan
$ownApis = @()
if (Test-Path $ledger) {
    $ownApis = @((Get-Content -Raw $ledger | ConvertFrom-Json).children | Where-Object { $_.parentResourceId -ieq $apimId -and $_.type -eq 'apimApi' } | ForEach-Object { $_.childId.Split('/')[-1] })
}
$apis = @(Get-ApimChild $apimId 'apis' | Where-Object { $ownApis -notcontains $_['name'] })
$products = @(Get-ApimChild $apimId 'products')
$subscriptions = @(Get-ApimChild $apimId 'subscriptions')
Write-Host "APIs other than this repo's ($($apis.Count)): $(($apis | ForEach-Object { $_['name'] }) -join ', ')"
Write-Host "Products ($($products.Count)): $(($products | ForEach-Object { $_['name'] }) -join ', ')"
Write-Host "Subscriptions ($($subscriptions.Count)): $(($subscriptions | ForEach-Object { "$($_['properties']['displayName']) [$($_['properties']['state'])]" }) -join ', ')"

$customerId = Get-Value $values 'LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID'
$rows = @()
$logsRead = $false
if ($customerId) {
    $kql = "ApiManagementGatewayLogs | where TimeGenerated > ago(30d) | where _ResourceId =~ '$($apimId.ToLowerInvariant())' | summarize Calls = count(), LastSeen = max(TimeGenerated) by ApiId, CallerIpAddress | order by Calls desc"
    # Read-only scratch file: runs under -WhatIf too.
    $bodyFile = New-TemporaryFile -WhatIf:$false
    try {
        Set-Content -Path $bodyFile -Value (@{ query = $kql; timespan = 'P30D' } | ConvertTo-Json -Compress) -Encoding utf8NoBOM -WhatIf:$false
        $result = Get-AzJson @('rest', '--method', 'post', '--url', "https://api.loganalytics.io/v1/workspaces/$customerId/query", '--resource', 'https://api.loganalytics.io', '--body', "@$bodyFile")
    } finally { Remove-Item $bodyFile -ErrorAction SilentlyContinue -WhatIf:$false }
    if ($result -and $result['tables']) {
        $logsRead = $true
        $columns = @($result['tables'][0]['columns'] | ForEach-Object { $_['name'] })
        $rows = @($result['tables'][0]['rows'] | ForEach-Object {
                $r = $_; $o = [ordered]@{}; for ($i = 0; $i -lt $columns.Count; $i++) { $o[$columns[$i]] = $r[$i] }; [pscustomobject]$o
            })
    }
}
if ($logsRead -and $rows.Count -gt 0) {
    $rows | ForEach-Object { $_ | Add-Member -NotePropertyName Private -NotePropertyValue (Test-PrivateAddress ([string]$_.CallerIpAddress)) }
    $rows | Format-Table ApiId, CallerIpAddress, Private, Calls, LastSeen -AutoSize | Out-String -Width 200 | Write-Host
    $public = @($rows | Where-Object { -not $_.Private })
    if ($public.Count) {
        Write-Host "$($public.Count) caller(s) from outside private ranges in the last 30 days. Disabling public access breaks them (V8)." -ForegroundColor Red
    } else {
        Write-Host 'Every caller in the last 30 days came from a private range.' -ForegroundColor Green
    }
} else {
    $why = if ($logsRead) { 'No gateway log rows in the last 30 days' } else { "Couldn't read ApiManagementGatewayLogs" }
    Write-Host "$why; showing the Requests metric instead."
    $metric = Get-AzJson @('monitor', 'metrics', 'list', '--resource', $apimId, '--metric', 'Requests', '--aggregation', 'Total', '--interval', '24h', '--offset', '30d')
    $total = 0
    if ($metric) { foreach ($ts in @($metric['value'][0]['timeseries'])) { foreach ($d in @($ts['data'])) { if ($d['total']) { $total += [double]$d['total'] } } } }
    Write-Host "Requests in the last 30 days: $total (callers unknown without gateway logs)."
}

if (-not $PSCmdlet.ShouldProcess($apimName, 'Set publicNetworkAccess to Disabled')) {
    Write-Host 'Listed only (-WhatIf). Nothing was changed.'
    return
}

Write-Host ''
$typed = Read-Host "Type the APIM name ($apimName) to disable its public network access"
if ($typed.Trim() -ne $apimName) { throw 'The typed name did not match. Nothing was changed.' }

if ($path -eq 'B') {
    # Before value first, so teardown can offer to restore it (BUILD-SPEC 4.3, 14).
    $children = ConvertTo-Json -Compress -InputObject @(@{
            childId = "$apimId#publicNetworkAccess"; parentResourceId = $apimId; type = 'settingChange'
            setting = 'publicNetworkAccess'; before = [string]$props['publicNetworkAccess']; after = 'Disabled'
        })
    Invoke-Ledger @('add-children', '--ledger', $ledger, '--source', 'scripts/10-apim-private.ps1', '--children', $children)
}

# Learn documents the REST Update (PATCH publicNetworkAccess) for classic and Premium v2 and the
# portal for Standard v2. This PATCH on 2024-05-01 also worked on a Standard v2 instance with an
# approved private endpoint (December 2026).
$bodyFile = New-TemporaryFile
try {
    Set-Content -Path $bodyFile -Value '{"properties":{"publicNetworkAccess":"Disabled"}}' -Encoding utf8NoBOM
    $patch = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('rest', '--method', 'patch', '--url', "https://management.azure.com$($apimId)?api-version=$ApiVersion", '--body', "@$bodyFile", '--only-show-errors')
} finally { Remove-Item $bodyFile -ErrorAction SilentlyContinue }
if ($patch.ExitCode -ne 0) { throw "Disabling public network access failed: $($patch.StdErr)" }

Write-Host "Update accepted. Waiting for $apimName to finish (up to $TimeoutMinutes minutes)..."
$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
do {
    Start-Sleep -Seconds 30
    $now = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($apimId)?api-version=$ApiVersion")
    $state = if ($now) { "$($now['properties']['provisioningState']) / publicNetworkAccess $($now['properties']['publicNetworkAccess'])" } else { 'unknown' }
    Write-Host "  $state"
} while ((Get-Date) -lt $deadline -and -not ($now -and $now['properties']['provisioningState'] -eq 'Succeeded' -and $now['properties']['publicNetworkAccess'] -eq 'Disabled'))

if (-not ($now -and $now['properties']['publicNetworkAccess'] -eq 'Disabled')) { throw 'Timed out before publicNetworkAccess showed Disabled. Rerun this script to check.' }
Write-Host "Public network access is Disabled on $apimName." -ForegroundColor Green
Write-Host 'Next: smoke test S2 from outside the VNet (python scripts/25-smoke-gateway.py --tests S2) and S1 from the jump box.'

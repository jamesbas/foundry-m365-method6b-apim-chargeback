#Requires -Version 7.0
<#
.SYNOPSIS
    Shows the Power Platform enterprise policy, links it to (or unlinks it from) the Power Platform
    environment, and runs subnet diagnostics from both delegated subnets (BUILD-SPEC 7.3).

.DESCRIPTION
    The policy itself is created by `azd provision` (infra/modules/pp-enterprise-policy.bicep).
    This script does the steps that follow:

    (no switch)  Read-only. Shows the policy and the delegated subnets it references.
    -Link        Links the policy to POWER_PLATFORM_ENVIRONMENT_ID with Enable-SubnetInjection.
                 Run by a Power Platform admin. Warns that linking changes networking for every
                 supported connector in the environment and can cause up to 30 minutes of
                 instability, then asks for the environment ID to be typed. Never replaces a
                 policy that's already linked (no -Swap). Records the link in the reuse ledger
                 and sets ENTERPRISE_POLICY_LINKED=true in azd: Power Platform rejects updates to
                 a linked policy (EnterprisePolicyUpdateNotAllowed), so azd provision then leaves
                 it alone.
    -Unlink      Unlinks it with Disable-SubnetInjection (same warning and confirmation),
                 removes the ledger entry and sets ENTERPRISE_POLICY_LINKED=false. Needed before
                 the delegated subnets can be deleted, or to change the policy.
    -Diagnose    After the link: Get-EnvironmentRegion, then Test-DnsResolution and
                 Test-NetworkConnectivity (443) to the APIM gateway host from the delegated subnet
                 in each region (smoke test S1 and validation item V3). Writes the result to
                 out/v3-diagnose.json for scripts/70-findings.py.

    Cmdlets and parameters are from the Microsoft.PowerPlatform.EnterprisePolicies module
    reference on Learn. Runs anywhere: these calls go to the Power Platform admin APIs, which are
    public. Supports -WhatIf.

.PARAMETER Environment
    azd environment. Defaults to the selected one.

.EXAMPLE
    ./scripts/15-enterprise-policy.ps1 -Link
    ./scripts/15-enterprise-policy.ps1 -Diagnose
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored warnings.')]
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', '', Justification = 'The switches select the parameter set, read through $PSCmdlet.ParameterSetName.')]
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName = 'Show')]
param(
    [string]$Environment,
    [Parameter(ParameterSetName = 'Link', Mandatory)][switch]$Link,
    [Parameter(ParameterSetName = 'Unlink', Mandatory)][switch]$Unlink,
    [Parameter(ParameterSetName = 'Diagnose', Mandatory)][switch]$Diagnose
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$ModuleName = 'Microsoft.PowerPlatform.EnterprisePolicies'
# Pinned (BUILD-SPEC 13). Latest on the PowerShell Gallery when this script was written.
$ModuleVersion = '0.21.0'
$RepoRoot = Split-Path -Parent $PSScriptRoot

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Import-EnterprisePolicyModule {
    if (-not (Get-Module -ListAvailable -Name $ModuleName | Where-Object { $_.Version -eq [version]$ModuleVersion })) {
        throw "$ModuleName $ModuleVersion isn't installed. Run: Install-Module $ModuleName -RequiredVersion $ModuleVersion -Scope CurrentUser (if the download fails, see docs/demo-runbook.md section 2)"
    }
    # The module's import-time scripts read unset globals ($Global:InPesterExecution), which
    # fails under this script's strict mode. Strict mode set here is local to this function.
    Set-StrictMode -Off
    Import-Module $ModuleName -RequiredVersion $ModuleVersion -Force
}

function Invoke-Ledger([string[]]$Arguments) {
    $python = Get-PythonCommand
    Push-Location $RepoRoot
    try { & $python[0] @($python | Select-Object -Skip 1) -m scripts.lib.ledger @Arguments } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "Updating the reuse ledger failed (exit code $LASTEXITCODE)." }
}

function Get-LinkedPolicyId([string]$EnvironmentId, [string]$TenantId) {
    <# The policy linked to the environment, or '' if none. The cmdlet throws when none is linked. #>
    try {
        $linked = Get-SubnetInjectionEnterprisePolicy -EnvironmentId $EnvironmentId -TenantId $TenantId
        return [string]$linked.ResourceId
    } catch {
        if ($_.Exception.Message -match 'No Subnet Injection Enterprise Policy is linked') { return '' }
        throw
    }
}

function Test-ExpectedAddress([string]$Address, [string]$Expected) {
    <# Expected is an IP (path A) or the private endpoint subnet prefix (paths B and C). #>
    if (-not $Expected) { return $true }
    if ($Expected -notmatch '/') { return $Address -eq $Expected }
    $net, $bits = $Expected.Split('/')
    $a = [System.Net.IPAddress]::Parse($Address).GetAddressBytes()
    $n = [System.Net.IPAddress]::Parse($net).GetAddressBytes()
    if ($a.Length -ne $n.Length) { return $false }
    for ($i = 0; $i -lt $a.Length; $i++) {
        $take = [Math]::Max(0, [Math]::Min(8, [int]$bits - 8 * $i))
        $mask = [byte]((0xFF -shl (8 - $take)) -band 0xFF)
        if (($a[$i] -band $mask) -ne ($n[$i] -band $mask)) { return $false }
    }
    return $true
}

function Confirm-EnvironmentChange([string]$Action, [string]$EnvironmentId) {
    Write-Host ''
    Write-Host "WARNING: $Action changes networking for EVERY supported connector and plug-in in this" -ForegroundColor Red
    Write-Host 'Power Platform environment, not only this demo''s connector, and can cause up to 30 minutes' -ForegroundColor Red
    Write-Host 'of unavailability or instability while connections initialize. Use a dedicated demo' -ForegroundColor Red
    Write-Host 'environment; never change one that other makers use without its owner''s sign-off.' -ForegroundColor Red
    Write-Host ''
    $typed = Read-Host "Type the environment ID ($EnvironmentId) to continue"
    if ($typed.Trim() -ne $EnvironmentId) { throw 'The typed environment ID did not match. Nothing was changed.' }
}

$values = Get-AzdEnvironment -Environment $Environment
$envName = Get-Value $values 'AZURE_ENV_NAME'
$policyId = Get-Value $values 'ENTERPRISE_POLICY_ID'
if (-not $policyId) { throw 'ENTERPRISE_POLICY_ID is not set. Run azd provision first (it creates the policy).' }
$ledger = Join-Path $RepoRoot ".azure/$envName/reuse-ledger.json"
$ppEnvironmentId = Get-Value $values 'POWER_PLATFORM_ENVIRONMENT_ID'
$tenantId = [string](Get-AzJson @('account', 'show', '--query', 'tenantId'))

$policy = Get-AzJson @('resource', 'show', '--ids', $policyId)
if (-not $policy) { throw "Couldn't read the enterprise policy $policyId." }
Write-Host "Enterprise policy $($policy['name']) (kind $($policy['kind']), location $($policy['location']))"
foreach ($v in @($policy['properties']['networkInjection']['virtualNetworks'])) {
    Write-Host "  $($v['id'].Split('/')[-1]) / $($v['subnet']['name'])"
}
if ($PSCmdlet.ParameterSetName -eq 'Show') {
    Write-Host ''
    Write-Host 'Next: a Power Platform admin runs ./scripts/15-enterprise-policy.ps1 -Link, or links it in the'
    Write-Host 'Power Platform admin center (Security > Data and privacy > Azure Virtual Network policies).'
    Write-Host 'If that admin can''t read the policy in Azure, grant them Reader on it first.'
    return
}

if (-not $ppEnvironmentId) { throw 'POWER_PLATFORM_ENVIRONMENT_ID is not set. Run: azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>' }
Import-EnterprisePolicyModule
$linkChildId = "powerplatform:/environments/$ppEnvironmentId/subnetInjection"

function Add-LinkToLedger {
    $children = ConvertTo-Json -Compress -InputObject @(@{ childId = $linkChildId; parentResourceId = $policyId; type = 'powerPlatformPolicyLink'; environmentId = $ppEnvironmentId })
    Invoke-Ledger @('add-children', '--ledger', $ledger, '--source', 'scripts/15-enterprise-policy.ps1 -Link', '--children', $children)
    Write-LinkedFlag 'true'
}

function Write-LinkedFlag([string]$Value) {
    <# azd provision can't update a linked policy (EnterprisePolicyUpdateNotAllowed), so main.bicepparam skips it while this is true. #>
    $r = Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('env', 'set', 'ENTERPRISE_POLICY_LINKED', $Value, '--environment', $envName)
    if ($r.ExitCode -ne 0) { throw "azd env set ENTERPRISE_POLICY_LINKED failed: $($r.StdErr)" }
    Write-Host "azd: ENTERPRISE_POLICY_LINKED=$Value"
}

switch ($PSCmdlet.ParameterSetName) {
    'Link' {
        $region = Get-EnvironmentRegion -EnvironmentId $ppEnvironmentId -TenantId $tenantId
        # Get-EnvironmentRegion returns the environment's Azure region (for example westus), not
        # the policy's geo (unitedstates), so compare it with the delegated VNets' regions.
        $vnetRegions = @((Get-Value $values 'PP_REGION1' 'eastus'), (Get-Value $values 'PP_REGION2' 'westus'))
        Write-Host "Power Platform environment region: $region; policy location: $($policy['location']); delegated VNets: $($vnetRegions -join ', ')"
        if ("$region".ToLowerInvariant() -notin $vnetRegions) {
            Write-Warning "The environment's Azure region isn't one of the delegated VNets' regions. The delegated VNets must be in that region's Azure regions (BUILD-SPEC 3)."
        }
        $linked = Get-LinkedPolicyId $ppEnvironmentId $tenantId
        if ($linked -ieq $policyId) {
            # Already linked, for example by an earlier run that failed before recording it.
            Write-Host 'This policy is already linked to the environment. Nothing to change.' -ForegroundColor Yellow
            if ($PSCmdlet.ShouldProcess($ledger, 'Record the policy link')) { Add-LinkToLedger }
            return
        }
        if ($linked) { throw "The environment already has another enterprise policy linked ($($linked.Split('/')[-1])). This script never swaps policies; ask the environment owner." }
        if ($PSCmdlet.ShouldProcess($ppEnvironmentId, "Link enterprise policy $($policy['name'])")) {
            Confirm-EnvironmentChange 'Linking the enterprise policy' $ppEnvironmentId
            $ok = Enable-SubnetInjection -EnvironmentId $ppEnvironmentId -PolicyArmId $policyId -TenantId $tenantId
            if ($ok -ne $true) { throw 'Enable-SubnetInjection did not report success. Rerun -Link to check the state; it records an existing link without changing it.' }
            Add-LinkToLedger
            Write-Host 'Linked. Wait up to 30 minutes, then run ./scripts/15-enterprise-policy.ps1 -Diagnose.' -ForegroundColor Green
        }
    }
    'Unlink' {
        # Disable-SubnetInjection unlinks whatever policy is linked, so only go ahead if it's ours.
        $linked = Get-LinkedPolicyId $ppEnvironmentId $tenantId
        if (-not $linked) {
            Write-Host 'No enterprise policy is linked to the environment.' -ForegroundColor Yellow
            if ($PSCmdlet.ShouldProcess($ledger, 'Remove the policy link entry')) { Invoke-Ledger @('remove-children', '--ledger', $ledger, '--child-id', $linkChildId); Write-LinkedFlag 'false' }
            return
        }
        if ($linked -ine $policyId) { throw "The environment has another enterprise policy linked ($($linked.Split('/')[-1])), not this repo's. Nothing was changed." }
        if ($PSCmdlet.ShouldProcess($ppEnvironmentId, 'Unlink the subnet injection enterprise policy')) {
            Confirm-EnvironmentChange 'Unlinking the enterprise policy' $ppEnvironmentId
            $ok = Disable-SubnetInjection -EnvironmentId $ppEnvironmentId -TenantId $tenantId
            if ($ok -ne $true) { throw 'Disable-SubnetInjection did not report success.' }
            Invoke-Ledger @('remove-children', '--ledger', $ledger, '--child-id', $linkChildId)
            Write-LinkedFlag 'false'
            Write-Host 'Unlinked. Connections may be unstable for up to 30 minutes.' -ForegroundColor Green
        }
    }
    'Diagnose' {
        $apimHost = Get-Value $values 'APIM_GATEWAY_HOST'
        $apimIp = Get-Value $values 'APIM_PRIVATE_IP'
        if (-not $apimHost) { throw 'APIM_GATEWAY_HOST is not set. Run ./scripts/01-discover.ps1 first.' }
        Write-Host "Environment region: $(Get-EnvironmentRegion -EnvironmentId $ppEnvironmentId -TenantId $tenantId)"
        $failures = 0
        $checks = @()
        foreach ($azureRegion in @((Get-Value $values 'PP_REGION1' 'eastus'), (Get-Value $values 'PP_REGION2' 'westus'))) {
            Write-Host ''
            Write-Host "== Delegated subnet in $azureRegion" -ForegroundColor Cyan
            # Result types (module Private/Types.psm1): HostResolutionInformation, ConnectivityInformation.
            $dns = Test-DnsResolution -EnvironmentId $ppEnvironmentId -HostName $apimHost -TenantId $tenantId -Region $azureRegion
            $ips = @($dns.IPAddresses | Where-Object { $_ })
            $dnsOk = $dns.Success -and $ips.Count -gt 0 -and @($ips | Where-Object { -not (Test-ExpectedAddress $_ $apimIp) }).Count -eq 0
            Write-Host ("DNS  {0}: {1} -> {2} (DNS servers {3}){4}" -f $(if ($dnsOk) { 'PASS' } else { 'FAIL' }), $apimHost, ($ips -join ', '), (@($dns.DnsServers) -join ', '), $(if ($dns.ErrorMessage) { " $($dns.ErrorMessage)" } else { '' }))
            $tcp = Test-NetworkConnectivity -EnvironmentId $ppEnvironmentId -Destination $apimHost -Port 443 -TenantId $tenantId -Region $azureRegion
            Write-Host ("TCP  {0}: {1}:443 from container {2}{3}" -f $(if ($tcp.TCPSuccess) { 'PASS' } else { 'FAIL' }), $apimHost, $tcp.ContainerIpAddress, $(if ($tcp.TCPErrorMessage) { " $($tcp.TCPErrorMessage)" } else { '' }))
            if (-not $dnsOk) { $failures++ }
            if (-not $tcp.TCPSuccess) { $failures++ }
            $checks += [ordered]@{ region = $azureRegion; dns = [bool]$dnsOk; resolvedTo = $ips; tcp443 = [bool]$tcp.TCPSuccess; containerIp = [string]$tcp.ContainerIpAddress }
        }
        # Read by scripts/70-findings.py for V3 (out/ is git-ignored).
        $outDir = Join-Path $RepoRoot 'out'
        New-Item -ItemType Directory -Path $outDir -Force | Out-Null
        $result = [ordered]@{ time = (Get-Date).ToUniversalTime().ToString('o'); environment = $envName; host = $apimHost; expected = $apimIp; status = $(if ($failures) { 'FAIL' } else { 'PASS' }); checks = $checks }
        $result | ConvertTo-Json -Depth 5 | Set-Content -Path (Join-Path $outDir 'v3-diagnose.json') -Encoding utf8
        Write-Host ''
        if ($failures) {
            Write-Host "S1/V3 FAIL: $failures check(s) failed. Check the DNS zone links, peerings and NSGs (BUILD-SPEC 7.2)." -ForegroundColor Red
            exit 1
        }
        Write-Host "S1/V3 PASS: $apimHost resolves to $(if ($apimIp) { $apimIp } else { 'a private IP' }) and TCP 443 connects from both regions." -ForegroundColor Green
    }
}
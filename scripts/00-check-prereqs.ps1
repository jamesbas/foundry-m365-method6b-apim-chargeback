#Requires -Version 7.0
<#
.SYNOPSIS
    Checks tools, sign-in, the deployment target, resource providers, Azure Policy and the Power
    Platform environment before discovery and `azd provision` (BUILD-SPEC 6.1).

.DESCRIPTION
    Read-only: changes nothing in Azure, Entra, Power Platform or the azd environment. Runs
    anywhere; it doesn't call the Foundry project endpoint or the APIM gateway.

    Checks:
    - Tools: Azure CLI and its resource-graph extension, Bicep, azd, Python 3.11+, git, the pac
      CLI and the Microsoft.PowerPlatform.EnterprisePolicies module.
    - azd environment: AZURE_SUBSCRIPTION_ID (a GUID), AZURE_RESOURCE_GROUP, AZURE_LOCATION, and
      an environment name that differs from the companion's.
    - The companion azd environment is readable (optional; discovery falls back to Resource Graph).
    - Resource providers, including Microsoft.PowerPlatform and Microsoft.ApiManagement.
    - The resource group exists and the operator has Owner, or Contributor plus User Access
      Administrator, on it.
    - Azure Policy assignments that mention APIM, networking, private endpoints or local auth.
    - Power Platform (unless -SkipPowerPlatform): POWER_PLATFORM_ENVIRONMENT_ID is set, the
      operator can see it with `pac admin list`, and it is a Managed Environment.

    Exit code 0 when every check passes or only warns; 1 when any check fails.

.PARAMETER Environment
    azd environment to check. Defaults to the selected one.

.PARAMETER SkipPowerPlatform
    Skip the checks that run the pac CLI.

.EXAMPLE
    ./scripts/00-check-prereqs.ps1
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive check script with colored console output.')]
[CmdletBinding()]
param(
    [string]$Environment,
    [switch]$SkipPowerPlatform
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$GuidPattern = '^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$'
# Foundry and observability (reused from the companion), APIM, VNets and Power Platform VNet
# support (Learn: "Set up virtual network support for Power Platform", manual setup step 1).
$RequiredProviders = @(
    'Microsoft.CognitiveServices', 'Microsoft.Network', 'Microsoft.OperationalInsights',
    'Microsoft.Insights', 'Microsoft.ApiManagement', 'Microsoft.PowerPlatform'
)
$PolicyKeywords = 'api\s*management|apim|private\s*endpoint|privateendpoint|public\s*network|publicnetwork|virtual\s*network|subnet|peering|power\s*platform|local\s*auth|localauth'

$script:Results = [System.Collections.Generic.List[object]]::new()

function Add-CheckResult {
    param(
        [Parameter(Mandatory)][ValidateSet('PASS', 'WARN', 'FAIL', 'INFO')][string]$Status,
        [Parameter(Mandatory)][string]$Check,
        [string]$Detail = ''
    )
    $script:Results.Add([pscustomobject]@{ Status = $Status; Check = $Check })
    $color = @{ PASS = 'Green'; WARN = 'Yellow'; FAIL = 'Red'; INFO = 'Gray' }[$Status]
    Write-Host ('[{0}] {1}' -f $Status, $Check) -ForegroundColor $color
    foreach ($line in ($Detail -split "`n" | Where-Object { $_ })) { Write-Host "       $line" }
}

function Write-Section([string]$Title) { Write-Host ''; Write-Host "== $Title" -ForegroundColor Cyan }

function Get-FirstLine([string]$Text) {
    if (-not $Text) { return '' }
    return ($Text -split "`n" | Where-Object { $_.Trim() } | Select-Object -First 1).Trim()
}

function Get-Value([hashtable]$Values, [string]$Name) {
    if ($Values -and $Values.ContainsKey($Name)) { return [string]$Values[$Name] }
    return ''
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Tools'

$az = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('version', '--output', 'json')
if ($az.ExitCode -eq 0) {
    $azInfo = ConvertFrom-JsonText $az.StdOut
    Add-CheckResult PASS "Azure CLI $($azInfo['azure-cli'])"
    if ($azInfo['extensions'] -and $azInfo['extensions'].ContainsKey('resource-graph')) {
        Add-CheckResult PASS "resource-graph extension $($azInfo['extensions']['resource-graph'])"
    } else {
        Add-CheckResult FAIL 'Azure CLI resource-graph extension' 'Discovery uses az graph query. Run: az extension add --name resource-graph'
    }
} else {
    Add-CheckResult FAIL 'Azure CLI' 'Install it: https://learn.microsoft.com/cli/azure/install-azure-cli'
}

$bicep = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('bicep', 'version')
if ($bicep.ExitCode -eq 0 -and "$($bicep.StdOut)`n$($bicep.StdErr)" -match 'Bicep CLI version (\S+)') {
    Add-CheckResult PASS "Bicep CLI $($Matches[1])"
} else {
    Add-CheckResult WARN 'Bicep CLI' 'Run: az bicep install (local builds only; azd uses its own copy).'
}

$azd = Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('version')
if ($azd.ExitCode -eq 0) { Add-CheckResult PASS (Get-FirstLine $azd.StdOut) } else { Add-CheckResult FAIL 'Azure Developer CLI (azd)' 'Install it: https://aka.ms/azd-install' }

try {
    $python = Get-PythonCommand
    $pv = Invoke-NativeCommand -FilePath $python[0] -ArgumentList (@($python | Select-Object -Skip 1) + '--version')
    Add-CheckResult PASS "$(Get-FirstLine $pv.StdOut) ($($python -join ' '))"
} catch {
    Add-CheckResult FAIL 'Python 3.11 or later' 'Discovery (scripts/lib/discovery.py) and the Python scripts need it.'
}

$git = Invoke-NativeCommand -FilePath 'git' -ArgumentList @('--version')
if ($git.ExitCode -eq 0) { Add-CheckResult PASS (Get-FirstLine $git.StdOut) } else { Add-CheckResult WARN 'git' 'Not found.' }

if (Get-Command 'pac' -ErrorAction SilentlyContinue) {
    Add-CheckResult PASS 'Power Platform CLI (pac) is on PATH'
} else {
    Add-CheckResult WARN 'Power Platform CLI (pac) not found' 'Needed from M6 (connector and solution). Install the Power Platform Tools extension or: dotnet tool install --global Microsoft.PowerApps.CLI.Tool --version 1.48.2 (2.x needs the .NET 10 SDK)'
}

# Pinned version, the same as scripts/15-enterprise-policy.ps1 imports (BUILD-SPEC 13).
$epModule = Get-Module -ListAvailable -Name 'Microsoft.PowerPlatform.EnterprisePolicies' | Where-Object { $_.Version -eq [version]'0.21.0' } | Select-Object -First 1
if ($epModule) {
    Add-CheckResult PASS "Microsoft.PowerPlatform.EnterprisePolicies $($epModule.Version)"
} else {
    Add-CheckResult WARN 'Microsoft.PowerPlatform.EnterprisePolicies 0.21.0 not installed' 'Needed for scripts/15-enterprise-policy.ps1 (link and subnet diagnostics). Run: Install-Module Microsoft.PowerPlatform.EnterprisePolicies -RequiredVersion 0.21.0 -Scope CurrentUser. If the download fails, see docs/demo-runbook.md section 2.'
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Sign-in'

$account = Get-AzJson @('account', 'show')
if ($account) { Add-CheckResult PASS "Azure CLI signed in as $($account['user']['name'])" } else { Add-CheckResult FAIL 'Azure CLI sign-in' 'Run: az login' }
$azdAuth = Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('auth', 'login', '--check-status')
if ($azdAuth.ExitCode -eq 0) { Add-CheckResult PASS 'azd signed in' } elseif ($azdAuth.Found) { Add-CheckResult FAIL 'azd sign-in' 'Run: azd auth login' }

# ---------------------------------------------------------------------------------------------
Write-Section 'azd environment (BUILD-SPEC 6.1)'

$values = $null
try { $values = Get-AzdEnvironment -Environment $Environment } catch { Add-CheckResult FAIL 'azd environment' $_.Exception.Message }
$envName = Get-Value $values 'AZURE_ENV_NAME'
$subscriptionId = Get-Value $values 'AZURE_SUBSCRIPTION_ID'
$resourceGroup = Get-Value $values 'AZURE_RESOURCE_GROUP'
$location = Get-Value $values 'AZURE_LOCATION'
if ($values) {
    if ($envName) { Add-CheckResult PASS "AZURE_ENV_NAME = $envName" } else { Add-CheckResult FAIL 'AZURE_ENV_NAME is not set' }
    if ($subscriptionId -match $GuidPattern) {
        Add-CheckResult PASS 'AZURE_SUBSCRIPTION_ID is a GUID'
    } else {
        Add-CheckResult FAIL 'AZURE_SUBSCRIPTION_ID is missing or not a GUID' 'Run: azd env set AZURE_SUBSCRIPTION_ID <subscription GUID>'
        $subscriptionId = ''
    }
    if ($resourceGroup) { Add-CheckResult PASS "AZURE_RESOURCE_GROUP = $resourceGroup" } else { Add-CheckResult FAIL 'AZURE_RESOURCE_GROUP is not set' 'Run: azd env set AZURE_RESOURCE_GROUP <existing resource group>' }
    if ($location) { Add-CheckResult PASS "AZURE_LOCATION = $location" } else { Add-CheckResult FAIL 'AZURE_LOCATION is not set' 'Default: the Foundry account''s region.' }
}

$companionPath = Get-Value $values 'COMPANION_REPO_PATH'
$companionEnv = Get-Value $values 'COMPANION_ENV_NAME'
if ($companionPath -and $companionEnv) {
    if ($companionEnv -eq $envName) { Add-CheckResult FAIL 'COMPANION_ENV_NAME equals AZURE_ENV_NAME' 'This repo''s environment name must differ from the companion''s.' }
    try {
        $companion = Get-AzdEnvironment -Environment $companionEnv -Cwd $companionPath
        if ((Get-Value $companion 'AZURE_ENV_NAME') -eq $envName) {
            Add-CheckResult FAIL 'The companion uses the same azd environment name' 'Both repos tag resources with azd-env-name; the names must differ.'
        } else {
            Add-CheckResult PASS "Companion azd environment '$companionEnv' is readable ($($companion.Count) values, read-only)"
        }
        if ((Get-Value $companion 'AZURE_SUBSCRIPTION_ID') -and (Get-Value $companion 'AZURE_SUBSCRIPTION_ID') -ne $subscriptionId) {
            Add-CheckResult WARN 'The companion uses another subscription' 'Discovery only looks in AZURE_SUBSCRIPTION_ID.'
        }
    } catch {
        Add-CheckResult WARN "Companion azd environment isn't readable" "$($_.Exception.Message)`nDiscovery falls back to Resource Graph."
    }
} else {
    Add-CheckResult INFO 'No companion environment configured' 'Discovery uses Resource Graph only (BUILD-SPEC 4.1 step 3).'
}

$tenantId = ''
if ($subscriptionId -and $account) {
    $sub = Get-AzJson @('account', 'show', '--subscription', $subscriptionId)
    if ($sub) {
        $tenantId = [string]$sub['tenantId']
        Add-CheckResult INFO "Subscription '$($sub['name'])' is in tenant $tenantId" 'Test users must be in this tenant.'
        if ($account['id'] -ne $subscriptionId) { Add-CheckResult FAIL 'Azure CLI default subscription differs from AZURE_SUBSCRIPTION_ID' "Run: az account set --subscription $subscriptionId" }
    } else {
        Add-CheckResult FAIL 'Subscription access' "The signed-in account can't see subscription $subscriptionId."
        $subscriptionId = ''
    }
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Resource providers (BUILD-SPEC 6.1)'

if ($subscriptionId) {
    $providers = Get-AzJson @('provider', 'list', '--subscription', $subscriptionId, '--query', '[].{ns:namespace, state:registrationState}')
    $state = @{}
    foreach ($p in @($providers)) { if ($p) { $state[$p['ns'].ToLowerInvariant()] = $p['state'] } }
    foreach ($ns in $RequiredProviders) {
        $s = $state[$ns.ToLowerInvariant()]
        if ($s -eq 'Registered') {
            Add-CheckResult PASS "$ns registered"
        } else {
            Add-CheckResult FAIL "$ns is $(if ($s) { $s } else { 'not found' })" "Ask the subscription owner to run: az provider register --namespace $ns --subscription $subscriptionId"
        }
    }
} else {
    Add-CheckResult FAIL 'Resource providers' 'Skipped: no usable subscription.'
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Resource group and permissions (BUILD-SPEC 4.2 and 6.1)'

$rg = $null
if ($subscriptionId -and $resourceGroup) {
    $rg = Get-AzJson @('group', 'show', '--name', $resourceGroup, '--subscription', $subscriptionId)
    if ($rg) { Add-CheckResult PASS "Resource group '$resourceGroup' exists ($($rg['location']))" } else { Add-CheckResult FAIL "Resource group '$resourceGroup' not found" 'This repo deploys into an existing resource group and never creates one.' }
}
if ($rg -and $account) {
    $principal = if ($account['user']['type'] -eq 'user') { Get-AzJson @('ad', 'signed-in-user', 'show', '--query', '{id:id}') } else { Get-AzJson @('ad', 'sp', 'show', '--id', $account['user']['name'], '--query', '{id:id}') }
    if (-not $principal) {
        Add-CheckResult WARN 'Role check skipped' "Couldn't resolve the signed-in principal. You need Owner, or Contributor plus User Access Administrator, on the resource group."
    } else {
        $roles = @(Get-AzJson @('role', 'assignment', 'list', '--assignee', $principal['id'], '--scope', $rg['id'], '--include-inherited', '--include-groups', '--subscription', $subscriptionId, '--query', '[].roleDefinitionName')) | Where-Object { $_ } | Sort-Object -Unique
        if (($roles -contains 'Owner') -or (($roles -contains 'Contributor') -and ($roles -contains 'User Access Administrator'))) {
            Add-CheckResult PASS 'Signed-in principal can deploy and create role assignments' "Roles: $($roles -join ', ')"
        } else {
            Add-CheckResult FAIL 'Signed-in principal lacks the required roles' "Need Owner, or Contributor plus User Access Administrator. Found: $(if ($roles) { $roles -join ', ' } else { 'none' }). Activate PIM-eligible roles first."
        }
    }
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Azure Policy assignments on the resource group'

if ($rg) {
    $assignments = Get-AzJson @('policy', 'assignment', 'list', '--resource-group', $resourceGroup, '--disable-scope-strict-match', '--subscription', $subscriptionId)
    if ($null -eq $assignments) {
        Add-CheckResult WARN "Couldn't list policy assignments"
    } else {
        $assignments = @($assignments | Where-Object { $_ })
        Add-CheckResult INFO "$($assignments.Count) policy assignment(s) apply to the resource group (including inherited)"
        $highlighted = 0
        foreach ($pa in $assignments) {
            $text = "$($pa['name']) $($pa['displayName']) $($pa['description']) $($pa['policyDefinitionId'])"
            if ($text -match $PolicyKeywords) {
                $highlighted++
                $name = if ($pa['displayName']) { $pa['displayName'] } else { $pa['name'] }
                Add-CheckResult WARN "Policy: $name (enforcement: $($pa['enforcementMode']))" "Mentions '$($Matches[0])'. Scope: $($pa['scope'])"
            }
        }
        if ($highlighted -eq 0) { Add-CheckResult PASS 'No assignment mentions APIM, networking, private endpoints or local auth' }
    }
}

# ---------------------------------------------------------------------------------------------
Write-Section 'Power Platform environment (BUILD-SPEC 6.1 and 8.1)'

$ppEnvironment = Get-Value $values 'POWER_PLATFORM_ENVIRONMENT_ID'
if ($SkipPowerPlatform) {
    Add-CheckResult INFO 'Skipped (-SkipPowerPlatform): pac admin list and the Managed Environment check'
} elseif (-not $ppEnvironment) {
    Add-CheckResult WARN 'POWER_PLATFORM_ENVIRONMENT_ID is not set' 'Needed from M2 (policy link) and M6. Run: azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>'
} elseif (-not (Get-Command 'pac' -ErrorAction SilentlyContinue)) {
    Add-CheckResult FAIL 'Power Platform environment not checked' 'The pac CLI is missing.'
} else {
    $list = Invoke-NativeCommand -FilePath 'pac' -ArgumentList @('admin', 'list', '--environment', $ppEnvironment, '--json')
    $envs = $null
    if ($list.ExitCode -eq 0 -and $list.StdOut) { try { $envs = @(ConvertFrom-JsonText $list.StdOut) } catch { $envs = $null } }
    if (-not $envs) {
        Add-CheckResult FAIL "Can't see Power Platform environment $ppEnvironment" "Run 'pac auth create' as a Power Platform admin. $(Get-FirstLine "$($list.StdErr)`n$($list.StdOut)")"
    } else {
        Add-CheckResult PASS "Power Platform environment $ppEnvironment is visible"
        # A Managed Environment has governance protection level 'Standard' (Learn: "Enable managed
        # environments"). `pac admin list --json` doesn't return it, so read the Power Platform admin
        # API: properties.governanceConfiguration.protectionLevel and location (seen live, pac 1.48.2).
        $details = $null
        $tok = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('account', 'get-access-token', '--resource', 'https://service.powerapps.com/', '--query', 'accessToken', '--output', 'tsv')
        if ($tok.ExitCode -eq 0 -and $tok.StdOut) {
            try {
                $details = Invoke-RestMethod -Uri "https://api.bap.microsoft.com/providers/Microsoft.BusinessAppPlatform/scopes/admin/environments/$($ppEnvironment)?api-version=2021-04-01" -Headers @{ Authorization = "Bearer $($tok.StdOut.Trim())" } -TimeoutSec 60
            } catch { $details = $null }
        }
        $tok = $null
        $protection = if ($details) { [string]$details.properties.governanceConfiguration.protectionLevel } else { '' }
        if ($protection -eq 'Standard') {
            Add-CheckResult PASS 'It is a Managed Environment (protectionLevel Standard)'
        } elseif ($protection) {
            Add-CheckResult FAIL "It is not a Managed Environment (protectionLevel $protection)" 'Virtual network support needs a Managed Environment. A Power Platform admin enables it in the admin center.'
        } else {
            Add-CheckResult WARN "Couldn't tell whether it's a Managed Environment" 'The admin API needs az login in the environment''s tenant. Check in the Power Platform admin center (Environments, Managed Environments column).'
        }
        $geo = Get-Value $values 'POWER_PLATFORM_GEO'
        if (-not $geo) { $geo = 'unitedstates' }
        if ($details -and [string]$details.location -ne $geo) {
            Add-CheckResult FAIL "The environment is in $($details.location), not $geo" 'The delegated VNets must be in the Azure regions of the environment''s region (POWER_PLATFORM_GEO, PP_REGION1, PP_REGION2).'
        }
    }
}

# ---------------------------------------------------------------------------------------------
Write-Host ''
$fail = @($script:Results | Where-Object Status -eq 'FAIL').Count
$warn = @($script:Results | Where-Object Status -eq 'WARN').Count
Write-Host "Summary: $fail failed, $warn warnings." -ForegroundColor $(if ($fail) { 'Red' } elseif ($warn) { 'Yellow' } else { 'Green' })
if ($fail) { exit 1 }
Write-Host 'Next: ./scripts/01-discover.ps1'

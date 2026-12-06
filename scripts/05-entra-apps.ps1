#Requires -Version 7.0
<#
.SYNOPSIS
    Creates or updates the two Entra app registrations for Method 6B (BUILD-SPEC 7.7).

.DESCRIPTION
    <namePrefix>-6b-gateway    The audience APIM validates in gatewayAuthMode = gatewayAudience.
                               Application ID URI api://<appId>, access token version 2, a
                               delegated scope Agent.Invoke, and assignment required. The test user
                               group (TEST_USER_GROUP_ID) and OPERATOR_PRINCIPAL_IDS are assigned,
                               so only they can get tokens. Azure CLI is preauthorized for
                               Agent.Invoke so operators can run
                               `az account get-access-token --scope api://<appId>/Agent.Invoke`
                               for smoke tests (assignment still decides who gets a token).
    <namePrefix>-6b-connector  The OAuth client for the Copilot Studio custom connector (M6). A
                               delegated permission to the gateway's Agent.Invoke (or, in
                               userPassthrough, to user_impersonation on https://ai.azure.com), a
                               service principal, and the connector's redirect URI if
                               CONNECTOR_REDIRECT_URI is set.

    Never creates, prints or stores a secret. The connector's client secret is created by the
    operator in M6 and pasted only into the custom connector. Admin consent for the connector app
    is a manual tenant admin step; the script prints it.

    Idempotent: finds each app by display name, changes only what differs and prints each change.
    Both apps are tagged foundry-m365-method6b:<env> and, with every app role assignment it adds,
    recorded in the reuse ledger so teardown can find them (Entra objects carry no Azure tags).
    Writes ENTRA_GATEWAY_APP_ID, ENTRA_GATEWAY_AUDIENCE (the app ID, which v2 tokens carry in aud),
    ENTRA_GATEWAY_SCOPE,
    ENTRA_CONNECTOR_APP_ID and AZURE_TENANT_ID to the azd environment.

    Runs anywhere (Microsoft Graph is public). Needs an Entra role that can create applications
    and app role assignments, for example Application Administrator or Cloud Application
    Administrator. Supports -WhatIf.

.PARAMETER Environment
    azd environment. Defaults to the selected one.

.EXAMPLE
    ./scripts/05-entra-apps.ps1 -WhatIf
    ./scripts/05-entra-apps.ps1
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Graph = 'https://graph.microsoft.com/v1.0'
$ScopeValue = 'Agent.Invoke'
# Azure CLI's well-known public client ID (Learn: "Azure CLI" first-party application).
$AzureCliAppId = '04b07795-8ddb-461a-bbee-02f9e1bf7b46'
# First-party "Azure Machine Learning Services" app, which owns https://ai.azure.com (userPassthrough).
$AzureMachineLearningServicesAppId = '18a66f5f-dbdf-4c17-9dd7-1634712a9cbe'
# Apps that define no app roles are assigned with the default role ID (Graph appRoleAssignment).
$DefaultAppRoleId = '00000000-0000-0000-0000-000000000000'

function Get-Value([hashtable]$Values, [string]$Name, [string]$Default = '') {
    if ($Values.ContainsKey($Name) -and "$($Values[$Name])") { return [string]$Values[$Name] }
    return $Default
}

function Invoke-Graph {
    <# Microsoft Graph through az rest. Throws with Graph's message on failure. #>
    param(
        [Parameter(Mandatory)][ValidateSet('GET', 'POST', 'PATCH', 'DELETE')][string]$Method,
        [Parameter(Mandatory)][string]$Path,
        [object]$Body
    )
    $azArgs = @('rest', '--method', $Method.ToLowerInvariant(), '--url', "$Graph$Path", '--output', 'json', '--only-show-errors')
    $bodyFile = $null
    if ($null -ne $Body) {
        # A file avoids shell quoting of the JSON; GetTempFileName works under -WhatIf too.
        $bodyFile = [System.IO.Path]::GetTempFileName()
        [System.IO.File]::WriteAllText($bodyFile, (ConvertTo-Json -InputObject $Body -Depth 20 -Compress))
        $azArgs += @('--headers', 'Content-Type=application/json', '--body', "@$bodyFile")
    }
    try { $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList $azArgs } finally { if ($bodyFile) { Remove-Item $bodyFile -Force } }
    if ($r.ExitCode -ne 0) { throw "Graph $Method $Path failed: $($r.StdErr)" }
    if (-not $r.StdOut) { return $null }
    return , (ConvertFrom-JsonText $r.StdOut)
}

function Get-GraphList([string]$Path) {
    $items = [System.Collections.Generic.List[object]]::new()
    $page = Invoke-Graph GET $Path
    while ($page) {
        foreach ($i in @($page['value'])) { if ($i) { $items.Add($i) } }
        $next = if ($page.ContainsKey('@odata.nextLink')) { [string]$page['@odata.nextLink'] } else { '' }
        $page = if ($next) { Invoke-Graph GET $next.Substring($Graph.Length) } else { $null }
    }
    return $items.ToArray()
}

function Get-Filter([string]$Expression) { return '?$filter=' + [uri]::EscapeDataString($Expression) }

function Get-App([string]$DisplayName) {
    $found = @(Get-GraphList "/applications$(Get-Filter "displayName eq '$DisplayName'")")
    if ($found.Count -gt 1) { throw "$($found.Count) app registrations are named $DisplayName. Delete the extras or rename them, then rerun." }
    if ($found.Count -eq 1) { return $found[0] }
    return $null
}

function New-App {
    [CmdletBinding(SupportsShouldProcess)]
    param([string]$DisplayName, [hashtable]$Extra)
    $body = @{ displayName = $DisplayName; signInAudience = 'AzureADMyOrg'; tags = @($script:OwnerTag) } + $Extra
    if (-not $PSCmdlet.ShouldProcess($DisplayName, 'Create app registration')) { return $null }
    $app = Invoke-Graph POST '/applications' $body
    Write-Host "  created app registration $DisplayName (appId $($app['appId']))" -ForegroundColor Green
    return $app
}

function Set-AppProperty {
    [CmdletBinding(SupportsShouldProcess)]
    param([hashtable]$App, [hashtable]$Patch, [string]$What)
    if ($PSCmdlet.ShouldProcess($App['displayName'], $What)) {
        Invoke-Graph PATCH "/applications/$($App['id'])" $Patch | Out-Null
        Write-Host "  $($App['displayName']): $What" -ForegroundColor Green
    }
}

function Get-ServicePrincipal([string]$AppId) {
    return @(Get-GraphList "/servicePrincipals$(Get-Filter "appId eq '$AppId'")") | Select-Object -First 1
}

function Confirm-ServicePrincipal {
    [CmdletBinding(SupportsShouldProcess)]
    param([hashtable]$App, [bool]$AssignmentRequired)
    $sp = Get-ServicePrincipal $App['appId']
    if (-not $sp) {
        if (-not $PSCmdlet.ShouldProcess($App['displayName'], 'Create service principal')) { return $null }
        $sp = Invoke-Graph POST '/servicePrincipals' @{ appId = $App['appId']; appRoleAssignmentRequired = $AssignmentRequired }
        Write-Host "  created service principal for $($App['displayName'])" -ForegroundColor Green
    } elseif ($AssignmentRequired -and -not $sp['appRoleAssignmentRequired']) {
        if ($PSCmdlet.ShouldProcess($App['displayName'], 'Require assignment')) {
            Invoke-Graph PATCH "/servicePrincipals/$($sp['id'])" @{ appRoleAssignmentRequired = $true } | Out-Null
            Write-Host "  $($App['displayName']): assignment required" -ForegroundColor Green
        }
    }
    return $sp
}

function Add-LedgerChild {
    [CmdletBinding(SupportsShouldProcess)]
    param([object[]]$Children)
    if (-not $Children -or -not $PSCmdlet.ShouldProcess($script:Ledger, "Record $(@($Children).Count) Entra object(s)")) { return }
    $python = Get-PythonCommand
    $json = ConvertTo-Json -Compress -Depth 5 -InputObject @($Children)
    Push-Location $RepoRoot
    try { & $python[0] @($python | Select-Object -Skip 1) -m scripts.lib.ledger add-children --ledger $script:Ledger --source 'scripts/05-entra-apps.ps1' --children $json } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "Updating the reuse ledger failed (exit code $LASTEXITCODE)." }
}

# ------------------------------------------------------------------------------ settings
$values = Get-AzdEnvironment -Environment $Environment
$envName = Get-Value $values 'AZURE_ENV_NAME'
$prefix = Get-Value $values 'NAME_PREFIX' 'fm6b'
$authMode = Get-Value $values 'GATEWAY_AUTH_MODE' 'gatewayAudience'
$groupId = Get-Value $values 'TEST_USER_GROUP_ID'
$redirectUri = Get-Value $values 'CONNECTOR_REDIRECT_URI'
$operatorText = Get-Value $values 'OPERATOR_PRINCIPAL_IDS' '[]'
$operatorList = try { @(ConvertFrom-Json $operatorText -NoEnumerate) } catch { @($operatorText -split ',') }
$operators = @($operatorList | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
$script:OwnerTag = "foundry-m365-method6b:$envName"
$script:Ledger = Join-Path $RepoRoot ".azure/$envName/reuse-ledger.json"
if (-not (Test-Path $script:Ledger)) { throw "No reuse ledger at $script:Ledger. Run ./scripts/01-discover.ps1 first." }
if ($authMode -notin 'gatewayAudience', 'userPassthrough') { throw "GATEWAY_AUTH_MODE '$authMode' must be gatewayAudience or userPassthrough." }
if (-not $groupId) { throw 'TEST_USER_GROUP_ID is not set. Create the group (BUILD-SPEC 4.1), then: azd env set TEST_USER_GROUP_ID <object ID>' }
$tenantId = [string](Get-AzJson @('account', 'show', '--query', 'tenantId'))
if (-not $tenantId) { throw 'Not signed in to Azure CLI. Run az login.' }
$ledgerChildren = [System.Collections.Generic.List[hashtable]]::new()
if (-not $operators) { Write-Warning 'OPERATOR_PRINCIPAL_IDS is empty, so no operator will be assigned to the gateway app and smoke tests S3/S4 cannot get a gateway token.' }

# ------------------------------------------------------------------------------ gateway app
$gatewayName = "$prefix-6b-gateway"
Write-Host "Gateway app $gatewayName" -ForegroundColor Cyan
$gateway = Get-App $gatewayName
$scope = @{
    id                      = [guid]::NewGuid().ToString()
    value                   = $ScopeValue
    type                    = 'User'
    isEnabled               = $true
    adminConsentDisplayName = 'Invoke the Method 6B Foundry agent'
    adminConsentDescription = 'Lets the app call the Foundry agent through the private APIM gateway as the signed-in user.'
    userConsentDisplayName  = 'Invoke the Foundry agent'
    userConsentDescription  = 'Lets the app call the Foundry agent as you.'
}
if (-not $gateway) {
    $gateway = New-App $gatewayName @{ api = @{ requestedAccessTokenVersion = 2; oauth2PermissionScopes = @($scope) } }
}
$scopeId = $scope.id
if ($gateway) {
    # PATCH the whole api object (a copy of the current one plus the change) so nothing else in
    # it is lost, whatever Graph's merge behavior for complex properties.
    $api = [hashtable]($gateway['api'] ?? @{})
    $existingScope = @($api['oauth2PermissionScopes']) | Where-Object { $_ -and $_['value'] -eq $ScopeValue } | Select-Object -First 1
    if ($existingScope) {
        $scopeId = [string]$existingScope['id']
        if (-not $existingScope['isEnabled']) { throw "The $ScopeValue scope on $gatewayName is disabled. Enable it in the Entra admin center, then rerun." }
    }
    if (-not $existingScope -or $api['requestedAccessTokenVersion'] -ne 2) {
        if (-not $existingScope) { $api['oauth2PermissionScopes'] = @(@($api['oauth2PermissionScopes']) | Where-Object { $_ }) + @($scope) }
        $api['requestedAccessTokenVersion'] = 2
        Set-AppProperty $gateway @{ api = $api } "add the $ScopeValue scope and accept v2 access tokens"
    }
    $audience = "api://$($gateway['appId'])"
    if (@($gateway['identifierUris']) -notcontains $audience) {
        Set-AppProperty $gateway @{ identifierUris = @(@($gateway['identifierUris'] | Where-Object { $_ }) + $audience) } "set Application ID URI $audience"
    }
    # Preauthorizing needs the scope to exist already, so it is a separate PATCH.
    $preauth = @(@($api['preAuthorizedApplications']) | Where-Object { $_ })
    $cli = $preauth | Where-Object { $_['appId'] -eq $AzureCliAppId } | Select-Object -First 1
    if (-not $cli -or @($cli['delegatedPermissionIds']) -notcontains $scopeId) {
        $others = @($preauth | Where-Object { $_['appId'] -ne $AzureCliAppId })
        $ids = @(@($cli ? $cli['delegatedPermissionIds'] : @()) | Where-Object { $_ }) + $scopeId | Select-Object -Unique
        $api['preAuthorizedApplications'] = @($others + @{ appId = $AzureCliAppId; delegatedPermissionIds = @($ids) })
        Set-AppProperty $gateway @{ api = $api } "preauthorize Azure CLI for $ScopeValue"
    }
    $ledgerChildren.Add(@{ childId = "entra:/applications/$($gateway['id'])"; parentResourceId = "entra:/tenants/$tenantId"; type = 'entraApplication'; displayName = $gatewayName; appId = $gateway['appId'] })

    $gatewaySp = Confirm-ServicePrincipal $gateway $true
    if ($gatewaySp) {
        $assigned = @(Get-GraphList "/servicePrincipals/$($gatewaySp['id'])/appRoleAssignedTo")
        foreach ($principal in @(@($groupId) + $operators | Select-Object -Unique)) {
            $existing = $assigned | Where-Object { $_['principalId'] -eq $principal } | Select-Object -First 1
            if (-not $existing -and $PSCmdlet.ShouldProcess($principal, "Assign to $gatewayName")) {
                try {
                    $existing = Invoke-Graph POST "/servicePrincipals/$($gatewaySp['id'])/appRoleAssignedTo" @{ principalId = $principal; resourceId = $gatewaySp['id']; appRoleId = $DefaultAppRoleId }
                    Write-Host "  assigned $($existing['principalType']) $($existing['principalDisplayName'])" -ForegroundColor Green
                } catch {
                    if ($principal -eq $groupId) {
                        Write-Warning "Couldn't assign the test group: $($_.Exception.Message). Group assignment needs Microsoft Entra ID P1 or P2; assign the test users individually in the Entra admin center (Enterprise applications > $gatewayName > Users and groups)."
                        continue
                    }
                    throw
                }
            }
            if ($existing) {
                $ledgerChildren.Add(@{ childId = "entra:/servicePrincipals/$($gatewaySp['id'])/appRoleAssignedTo/$($existing['id'])"; parentResourceId = "entra:/directoryObjects/$principal"; type = 'entraAppRoleAssignment' })
            }
        }
    }
}

# ------------------------------------------------------------------------------ connector app
$connectorName = "$prefix-6b-connector"
Write-Host "Connector app $connectorName" -ForegroundColor Cyan
if ($authMode -eq 'gatewayAudience') {
    $access = if ($gateway) { @{ resourceAppId = $gateway['appId']; resourceAccess = @(@{ id = $scopeId; type = 'Scope' }) } } else { $null }
} else {
    # The permission is user_impersonation (an Azure CLI token for https://ai.azure.com carries that
    # scp; V6, December 2026) on the first-party "Azure Machine Learning Services" app, which owns
    # https://ai.azure.com (checked in two tenants in December 2026: appOwnerOrganizationId is the
    # Microsoft Services tenant, and user_impersonation has the same ID in both). Older tenants'
    # service principal for it doesn't list https://ai.azure.com in servicePrincipalNames, so fall
    # back to its app ID.
    $ai = @(Get-GraphList "/servicePrincipals$(Get-Filter "servicePrincipalNames/any(n:n eq 'https://ai.azure.com')")") | Select-Object -First 1
    if (-not $ai) { $ai = @(Get-GraphList "/servicePrincipals$(Get-Filter "appId eq '$AzureMachineLearningServicesAppId'")") | Select-Object -First 1 }
    $aiScope = if ($ai) { @($ai['oauth2PermissionScopes']) | Where-Object { $_ -and $_['value'] -eq 'user_impersonation' } | Select-Object -First 1 } else { $null }
    if (-not $aiScope) { throw 'userPassthrough: no user_impersonation permission found on the https://ai.azure.com service principal in this tenant. Check it in the Entra admin center.' }
    $access = @{ resourceAppId = $ai['appId']; resourceAccess = @(@{ id = $aiScope['id']; type = 'Scope' }) }
}
$connector = Get-App $connectorName
if (-not $connector) {
    $extra = @{}
    if ($access) { $extra.requiredResourceAccess = @($access) }
    if ($redirectUri) { $extra.web = @{ redirectUris = @($redirectUri) } }
    $connector = New-App $connectorName $extra
} elseif ($access) {
    $required = @(@($connector['requiredResourceAccess']) | Where-Object { $_ })
    $current = $required | Where-Object { $_['resourceAppId'] -eq $access.resourceAppId } | Select-Object -First 1
    if (-not $current -or @($current['resourceAccess'] | Where-Object { $_['id'] -eq $access.resourceAccess[0].id }).Count -eq 0) {
        $merged = @($required | Where-Object { $_['resourceAppId'] -ne $access.resourceAppId })
        $entries = @(@($current ? $current['resourceAccess'] : @()) | Where-Object { $_ }) + $access.resourceAccess
        Set-AppProperty $connector @{ requiredResourceAccess = @($merged + @{ resourceAppId = $access.resourceAppId; resourceAccess = @($entries) }) } 'request the delegated permission'
    }
}
if ($connector) {
    $web = [hashtable]($connector['web'] ?? @{})
    $uris = @(@($web['redirectUris']) | Where-Object { $_ })
    if ($redirectUri -and $uris -notcontains $redirectUri) {
        # Drop redirectUriSettings if Graph returned it (it mirrors redirectUris); send the rest unchanged.
        $web.Remove('redirectUriSettings')
        $web['redirectUris'] = @($uris + $redirectUri)
        Set-AppProperty $connector @{ web = $web } "add redirect URI $redirectUri"
    }
    $ledgerChildren.Add(@{ childId = "entra:/applications/$($connector['id'])"; parentResourceId = "entra:/tenants/$tenantId"; type = 'entraApplication'; displayName = $connectorName; appId = $connector['appId'] })
    Confirm-ServicePrincipal $connector $false | Out-Null
}

# ------------------------------------------------------------------------------ record
Add-LedgerChild $ledgerChildren.ToArray()
$outputs = [ordered]@{ AZURE_TENANT_ID = $tenantId }
if ($gateway) {
    $outputs.ENTRA_GATEWAY_APP_ID = $gateway['appId']
    # v2 access tokens carry the app ID (not the api:// URI) in aud; APIM validates this value.
    $outputs.ENTRA_GATEWAY_AUDIENCE = $gateway['appId']
    $outputs.ENTRA_GATEWAY_SCOPE = "api://$($gateway['appId'])/$ScopeValue"
}
if ($connector) { $outputs.ENTRA_CONNECTOR_APP_ID = $connector['appId'] }
foreach ($k in $outputs.Keys) {
    if ((Get-Value $values $k) -ne $outputs[$k] -and $PSCmdlet.ShouldProcess("azd env $envName", "Set $k")) {
        $r = Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('env', 'set', $k, $outputs[$k], '--environment', $envName)
        if ($r.ExitCode -ne 0) { throw "azd env set $k failed: $($r.StdErr)" }
        Write-Host "  azd env: $k = $($outputs[$k])"
    }
}

Write-Host ''
Write-Host 'Manual steps (a tenant admin):' -ForegroundColor Yellow
Write-Host "  1. Grant admin consent for ${connectorName}: Entra admin center > App registrations > $connectorName >"
Write-Host '     API permissions > Grant admin consent.'
Write-Host "  2. In M6, create the connector's client secret on $connectorName (Certificates & secrets) and paste it only"
Write-Host '     into the custom connector. Never store it in the repo, azd or a file.'
if (-not $redirectUri) { Write-Host '  3. After M6 creates the connector, azd env set CONNECTOR_REDIRECT_URI <its redirect URL> and rerun this script.' }
Write-Host ''
Write-Host 'Check: az account get-access-token --scope <ENTRA_GATEWAY_SCOPE> --query expiresOn' -ForegroundColor Cyan

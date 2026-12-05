#Requires -Version 7.0
<#
.SYNOPSIS
    Ledger-driven, ownership-aware teardown (BUILD-SPEC 14). Deletes only what this azd environment
    created and removes the children it added to reused resources. Never deletes the resource
    group or a reused parent.

.DESCRIPTION
    1. Lists the manual steps that come first (Copilot Studio agent, connector, policy unlink).
    2. Builds the plan (scripts/lib/teardown.py) from the reuse ledger and the resources tagged
       azd-env-name = <environment>, and shows it: children to remove from reused resources,
       created resources to delete, what's held back and why, Entra apps, local files with user
       IDs, and the reused resources that are left alone.
    3. With -WhatIf, stops there. Otherwise asks for the environment name to be typed (-Force
       skips every prompt).
    4. Path B only: asks whether to restore the APIM's recorded public network access. The default
       leaves it private and keeps its private endpoint (a private-only APIM with no endpoint is
       unreachable).
    5. Removes the children in order, deletes the created resources in dependency order (a created
       APIM is purged after deletion), deletes a created agent (inside the VNet), then the Entra
       apps after a separate confirmation. Updates the ledger as it goes.
    6. Verifies: reports anything planned that still exists and each reused resource's state
       compared with the ledger's before snapshot. Deletes local out/ files with user IDs. Exits 1
       if a planned item remains.

    Runs anywhere except the agent deletion, which needs the VNet (jump box, VPN or ExpressRoute).

.PARAMETER Environment
    azd environment. Defaults to the selected one.

.PARAMETER Force
    No prompts: deletes the Entra apps and leaves a path B APIM private unless
    -RestoreApimPublicAccess is given.

.PARAMETER RestoreApimPublicAccess
    Path B: restore the APIM's recorded publicNetworkAccess, then delete its private endpoint.

.PARAMETER KeepEntraApps
    Leave the gateway and connector app registrations.

.PARAMETER TimeoutMinutes
    How long to wait for each deletion to finish. Default 45 (an APIM can take that long).

.EXAMPLE
    ./scripts/99-teardown.ps1 -WhatIf
    ./scripts/99-teardown.ps1
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive script with colored output.')]
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$Environment,
    [switch]$Force,
    [switch]$RestoreApimPublicAccess,
    [switch]$KeepEntraApps,
    [int]$TimeoutMinutes = 45
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'lib/Method6b.psm1') -Force

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ApimApiVersion = '2024-05-01'

function Invoke-Python([string[]]$Arguments) {
    $python = Get-PythonCommand
    Push-Location $RepoRoot
    try {
        $r = Invoke-NativeCommand -FilePath $python[0] -ArgumentList (@($python | Select-Object -Skip 1) + $Arguments)
    } finally { Pop-Location }
    return $r
}

function Invoke-LedgerRemoval([string[]]$ChildIds) {
    if (-not $ChildIds) { return }
    $ledgerArgs = @('-m', 'scripts.lib.ledger', 'remove-children', '--ledger', $script:Ledger)
    foreach ($id in $ChildIds) { $ledgerArgs += @('--child-id', $id) }
    $r = Invoke-Python $ledgerArgs
    if ($r.ExitCode -ne 0) { Write-Warning "Couldn't update the reuse ledger: $($r.StdErr)" }
}

function Test-ArmExist([string]$Id, [string]$ApiVersion) {
    <# $true, $false, or $null when it couldn't tell. #>
    $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('rest', '--method', 'get', '--url', "https://management.azure.com$($Id)?api-version=$ApiVersion", '--only-show-errors', '--output', 'none')
    if ($r.ExitCode -eq 0) { return $true }
    if ($r.StdErr -match 'NotFound|Not Found|\(404\)|could not be found|does not exist') { return $false }
    return $null
}

function Invoke-ArmDeletion([hashtable]$Item) {
    <# DELETE with the module's API version, then wait until GET says it's gone. True if gone. #>
    $id = [string]$Item['id']; $version = [string]$Item['apiVersion']
    if (-not $version) { Write-Warning "No API version known for $($Item['armType']); delete $($Item['name']) yourself."; return $false }
    if ((Test-ArmExist $id $version) -eq $false) { Write-Host "  already gone: $($Item['name'])"; return $true }
    $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('rest', '--method', 'delete', '--url', "https://management.azure.com$($id)?api-version=$version", '--only-show-errors', '--output', 'none')
    if ($r.ExitCode -ne 0) { Write-Warning "Deleting $($Item['name']) failed: $($r.StdErr)"; return $false }
    $deadline = (Get-Date).AddMinutes($TimeoutMinutes)
    while ((Get-Date) -lt $deadline) {
        if ((Test-ArmExist $id $version) -eq $false) { Write-Host "  deleted: $($Item['name'])"; return $true }
        Start-Sleep -Seconds 15
    }
    Write-Warning "Timed out waiting for $($Item['name']) to be deleted."
    return $false
}

function Get-Plan([bool]$Restore) {
    $planArgs = @('-m', 'scripts.lib.teardown', 'plan', '--ledger', $script:Ledger, '--resources', $script:TaggedFile, '--environment', $script:EnvName, '--out-dir', (Join-Path $RepoRoot 'out'))
    if ($Restore) { $planArgs += '--restore-public-access' }
    if ($script:AgentCreated) { $planArgs += @('--agent-created', $script:AgentCreated) }
    $r = Invoke-Python $planArgs
    if ($r.ExitCode -ne 0) { throw "Building the teardown plan failed: $($r.StdErr)" }
    return (ConvertFrom-JsonText $r.StdOut)
}

function Test-OwnerTag([string]$TagsJson) {
    # Assign first: @(ConvertFrom-JsonText ...) would wrap the array in another array.
    $tags = ConvertFrom-JsonText $TagsJson
    return [bool](@($tags) -contains $script:OwnerTag)
}

function Get-EntraOwnership([string]$ObjectId) {
    <# 'owned' (tagged foundry-m365-method6b:<env>, as 05-entra-apps.ps1 tags its apps), 'gone', or 'not owned'. #>
    if (-not $script:EntraOwned.ContainsKey($ObjectId)) {
        $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('ad', 'app', 'show', '--id', $ObjectId, '--query', 'tags', '--output', 'json', '--only-show-errors')
        $script:EntraOwned[$ObjectId] = if ($r.ExitCode -ne 0) {
            if ($r.StdErr -match 'does not exist|NotFound|Request_ResourceNotFound') { 'gone' } else { 'unknown' }
        } elseif ((Test-OwnerTag $r.StdOut)) { 'owned' } else { 'not owned' }
    }
    return $script:EntraOwned[$ObjectId]
}

function Show-Section([string]$Title, [object[]]$Lines) {
    Write-Host ''
    Write-Host "$Title ($(@($Lines).Count))" -ForegroundColor Cyan
    if (-not @($Lines).Count) { Write-Host '  (none)'; return }
    foreach ($l in $Lines) { Write-Host "  $l" }
}

function Show-Plan([hashtable]$Plan) {
    Show-Section 'Children to remove from reused resources, in this order' @($Plan['children'] | ForEach-Object { "[$($_['type'])] $($_['name'])" })
    Show-Section 'Created resources to delete, in this order' @($Plan['created'] | ForEach-Object { "[$($_['armType'])] $($_['name'])$(if ($_['purge']) { ' (then purge)' })" })
    if ($Plan['agent']) { Show-Section 'Foundry agent to delete (inside the VNet)' @($Plan['agent']) }
    $entra = @($Plan['entra'] | ForEach-Object {
            $state = Get-EntraOwnership ([string]$_['objectId'])
            $note = switch ($state) { 'owned' { '' } 'gone' { ' - already gone' } default { " - $state (no $script:OwnerTag tag): kept" } }
            "$($_['displayName']) (app ID $($_['appId']))$note"
        })
    if ($KeepEntraApps) { $entra = @($entra | ForEach-Object { "$_ - kept (-KeepEntraApps)" }) }
    Show-Section "Entra app registrations to delete (their $($Plan['entraAssignments']) app role assignments go with them)" $entra
    if ($Plan['publicAccess']) {
        $pa = $Plan['publicAccess']
        Show-Section 'APIM public network access (path B)' @("Recorded before: $($pa['before']); now: $($pa['after']). $(if ($pa['restore']) { 'Will be restored.' } else { 'Stays private (default).' })")
    }
    Show-Section 'Held back' @($Plan['held'] | ForEach-Object { "[$($_['armType'])] $($_['name']): $($_['reason'])" })
    if (@($Plan['conflicts']).Count) { Show-Section 'Conflicts (left alone)' @($Plan['conflicts'] | ForEach-Object { "$($_['name']): $($_['reason'])" }) }
    if (@($Plan['unknownChildren']).Count) { Show-Section 'Ledger children of an unknown type (left alone; remove by hand)' @($Plan['unknownChildren'] | ForEach-Object { "[$($_['type'])] $($_['childId'])" }) }
    Show-Section 'Local files with user IDs to delete' @($Plan['outFiles'] | ForEach-Object { [IO.Path]::GetRelativePath($RepoRoot, $_) })
    $left = @($Plan['reused'] | ForEach-Object { "$($_['label'])$(if ($_['name']) { ": $($_['name'])" }) ($($_['owner']))" })
    Show-Section 'Left alone (reused or not owned; never deleted)' $left
}

# --- Settings and the plan -----------------------------------------------------------------------
$values = Get-AzdEnvironment -Environment $Environment
$script:EnvName = [string]$values['AZURE_ENV_NAME']
$script:Ledger = Join-Path $RepoRoot ".azure/$script:EnvName/reuse-ledger.json"
$subscription = [string]$values['AZURE_SUBSCRIPTION_ID']
$resourceGroup = [string]$values['AZURE_RESOURCE_GROUP']
$script:OwnerTag = "foundry-m365-method6b:$script:EnvName"
$script:EntraOwned = @{}
$script:AgentCreated = if ("$($values['TARGET_AGENT_CREATED'])" -eq 'true') { [string]$values['TARGET_AGENT_NAME'] } else { '' }
if (-not (Test-Path $script:Ledger)) { throw "No reuse ledger at $script:Ledger. Nothing was created by this environment, or run ./scripts/01-discover.ps1 first." }

Write-Host "Teardown of azd environment $script:EnvName (resource group $($values['AZURE_RESOURCE_GROUP']) is never deleted)." -ForegroundColor Cyan
Write-Host ''
Write-Host 'Manual steps first (BUILD-SPEC 14 step 1):' -ForegroundColor Yellow
Write-Host '  1. Unpublish or delete the Copilot Studio agent (Teams and Microsoft 365 Copilot channels).'
Write-Host '  2. Remove the custom connector and its connections from the Power Platform environment.'
Write-Host '  3. A Power Platform admin unlinks the enterprise policy: ./scripts/15-enterprise-policy.ps1 -Unlink'
Write-Host '     (subnets can''t be deleted while linked; expect up to 30 minutes of instability).'

# Everything in the resource group with its tags; the plan keeps only resources tagged with both
# this environment and demo = foundry-m365-method6b, so another azd project's resources stay out.
$tagged = Get-AzJson @('resource', 'list', '--subscription', $subscription, '--resource-group', $resourceGroup, '--query', '[].{id:id, type:type, name:name, location:location, resourceGroup:resourceGroup, tags:tags}')
if ($null -eq $tagged) { throw "Couldn't list the resources in $resourceGroup. Run az login and check the subscription." }
# .NET calls, not New-TemporaryFile and Set-Content: those honor -WhatIf and would skip the plan's input.
$script:TaggedFile = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($script:TaggedFile, (ConvertTo-Json -InputObject @($tagged) -Depth 5))
    $plan = Get-Plan $RestoreApimPublicAccess.IsPresent
    Show-Plan $plan
    if (@($plan['policyLinks']).Count) {
        Write-Warning 'The ledger shows the enterprise policy is linked. The policy and the delegated VNets are held back until ./scripts/15-enterprise-policy.ps1 -Unlink runs.'
    }

    if ($WhatIfPreference) {
        Write-Host ''
        Write-Host 'What if: nothing was changed. Run without -WhatIf to tear down.' -ForegroundColor Green
        return
    }

    if (-not $Force) {
        Write-Host ''
        $typed = Read-Host "Type the environment name ($script:EnvName) to delete the items above"
        if ($typed.Trim() -ne $script:EnvName) { throw 'The typed name did not match. Nothing was changed.' }
        if ($plan['publicAccess'] -and -not $RestoreApimPublicAccess) {
            $answer = Read-Host "Restore the APIM's public network access to '$($plan['publicAccess']['before'])' and delete its private endpoint? Type 'restore', or press Enter to leave it private"
            if ($answer.Trim() -eq 'restore') { $plan = Get-Plan $true }
        }
    }

    $remaining = [System.Collections.Generic.List[string]]::new()

    # --- Path B: restore public access before the private endpoint goes -------------------------
    $pa = $plan['publicAccess']
    if ($pa -and $pa['restore'] -and $PSCmdlet.ShouldProcess('APIM', "Restore publicNetworkAccess to $($pa['before'])")) {
        $bodyFile = New-TemporaryFile
        try {
            Set-Content -Path $bodyFile -Value (ConvertTo-Json -Compress -InputObject @{ properties = @{ publicNetworkAccess = $pa['before'] } }) -Encoding utf8NoBOM
            $patch = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('rest', '--method', 'patch', '--url', "https://management.azure.com$($pa['apimId'])?api-version=$ApimApiVersion", '--body', "@$bodyFile", '--only-show-errors')
        } finally { Remove-Item $bodyFile -ErrorAction SilentlyContinue }
        if ($patch.ExitCode -ne 0) { throw "Restoring public network access failed: $($patch.StdErr). Nothing else was changed." }
        $deadline = (Get-Date).AddMinutes($TimeoutMinutes)
        do {
            Start-Sleep -Seconds 30
            $now = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($pa['apimId'])?api-version=$ApimApiVersion")
        } while ((Get-Date) -lt $deadline -and -not ($now -and $now['properties']['provisioningState'] -eq 'Succeeded' -and $now['properties']['publicNetworkAccess'] -eq $pa['before']))
        if (-not ($now -and $now['properties']['publicNetworkAccess'] -eq $pa['before'])) { throw 'Timed out before public network access was restored. Rerun this script.' }
        Write-Host "  restored: publicNetworkAccess $($pa['before'])"
        Invoke-LedgerRemoval @([string]$pa['childId'])
    }

    # --- Children on reused resources ------------------------------------------------------------
    Write-Host ''; Write-Host 'Removing children from reused resources...' -ForegroundColor Cyan
    foreach ($child in $plan['children']) {
        if (-not $PSCmdlet.ShouldProcess($child['name'], "Remove $($child['type'])")) { continue }
        if (Invoke-ArmDeletion $child) { Invoke-LedgerRemoval @([string]$child['id']) } else { $remaining.Add("[$($child['type'])] $($child['name'])") }
    }

    # --- Created resources -----------------------------------------------------------------------
    Write-Host ''; Write-Host 'Deleting created resources...' -ForegroundColor Cyan
    foreach ($res in $plan['created']) {
        if (-not $PSCmdlet.ShouldProcess($res['name'], "Delete $($res['armType'])")) { continue }
        if (-not (Invoke-ArmDeletion $res)) { $remaining.Add("[$($res['armType'])] $($res['name'])"); continue }
        if ($res['purge']) {
            $purge = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('apim', 'deletedservice', 'purge', '--service-name', [string]$res['name'], '--location', [string]$res['location'], '--only-show-errors')
            if ($purge.ExitCode -ne 0) { Write-Warning "Purging the soft-deleted APIM $($res['name']) failed: $($purge.StdErr)" } else { Write-Host "  purged: $($res['name'])" }
        }
    }

    # --- Created agent (data plane, inside the VNet) ----------------------------------------------
    if ($plan['agent'] -and $PSCmdlet.ShouldProcess([string]$plan['agent'], 'Delete Foundry agent')) {
        $r = Invoke-Python @('-m', 'scripts.lib.teardown', 'delete-agent', '--endpoint', [string]$values['FOUNDRY_PROJECT_ENDPOINT'], '--name', [string]$plan['agent'], '--environment', $script:EnvName)
        Write-Host "  $($r.StdOut)"
        if ($r.ExitCode -ne 0) {
            Write-Warning $r.StdErr
            $remaining.Add("[Foundry agent] $($plan['agent'])$(if ($r.ExitCode -eq 2) { ': Run this from inside the VNet (jump box, VPN or ExpressRoute)' })")
        } else {
            Invoke-NativeCommand -FilePath 'azd' -ArgumentList @('env', 'set', 'TARGET_AGENT_CREATED', 'false', '--environment', $script:EnvName) | Out-Null
        }
    }

    # --- Entra apps ------------------------------------------------------------------------------
    $apps = @($plan['entra'])
    if ($apps.Count -and -not $KeepEntraApps) {
        $go = $Force
        if (-not $go) {
            $answer = Read-Host "Delete the $($apps.Count) Entra app registrations listed above? Type 'delete' to confirm"
            $go = $answer.Trim() -eq 'delete'
        }
        if ($go) {
            $ledgerJson = ConvertFrom-JsonText (Get-Content $script:Ledger -Raw)
            $assignmentIds = @($ledgerJson['children'] | Where-Object { $_['type'] -eq 'entraAppRoleAssignment' } | ForEach-Object { [string]$_['childId'] })
            $allGone = $true
            foreach ($app in $apps) {
                $state = Get-EntraOwnership ([string]$app['objectId'])
                if ($state -eq 'gone') { Invoke-LedgerRemoval @([string]$app['childId']); continue }
                if ($state -ne 'owned') {
                    # Another environment (or an admin) owns it; 05-entra-apps.ps1 may have adopted it by name.
                    Write-Host "  kept: $($app['displayName']) ($state; no $script:OwnerTag tag)"
                    $allGone = $false
                    continue
                }
                if (-not $PSCmdlet.ShouldProcess([string]$app['displayName'], 'Delete Entra app registration')) { $allGone = $false; continue }
                $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('ad', 'app', 'delete', '--id', [string]$app['objectId'], '--only-show-errors')
                if ($r.ExitCode -eq 0 -or $r.StdErr -match 'does not exist|NotFound|Request_ResourceNotFound') {
                    Write-Host "  deleted: $($app['displayName']) (recoverable from Entra's deleted applications for 30 days)"
                    Invoke-LedgerRemoval @([string]$app['childId'])
                } else {
                    $allGone = $false
                    $remaining.Add("[Entra app] $($app['displayName'])")
                    Write-Warning "Deleting $($app['displayName']) failed: $($r.StdErr)"
                }
            }
            # The assignments were made on the gateway app's service principal, which goes with it.
            if ($allGone) { Invoke-LedgerRemoval $assignmentIds }
        } else {
            Write-Host '  Entra apps kept.'
        }
    }

    # --- Verify ----------------------------------------------------------------------------------
    Write-Host ''; Write-Host 'Verifying...' -ForegroundColor Cyan
    foreach ($item in @($plan['children']) + @($plan['created'])) {
        if ($remaining -match [regex]::Escape([string]$item['name'])) { continue }
        if ((Test-ArmExist ([string]$item['id']) ([string]$item['apiVersion'])) -ne $false) { $remaining.Add("[$($item['armType'])] $($item['name'])") }
    }
    foreach ($held in $plan['held']) { Write-Host "  held (still there by design): $($held['name'])" }
    $ledgerNow = ConvertFrom-JsonText (Get-Content $script:Ledger -Raw)
    foreach ($res in @($ledgerNow['resources'] | Where-Object { $_['owner'] -in @('reused', 'not owned') -and $_['resourceId'] -and "$($_['resourceId'])".StartsWith('/subscriptions/') })) {
        $show = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('resource', 'show', '--ids', [string]$res['resourceId'], '--query', 'id', '--only-show-errors', '--output', 'tsv')
        $state = if ($show.ExitCode -eq 0) { 'present' } else { 'NOT FOUND' }
        Write-Host "  reused, left alone: $($res['label']) $($res['name']): $state"
        if ($res['key'] -eq 'apim' -and $show.ExitCode -eq 0 -and $res['before']) {
            $apim = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($res['resourceId'])?api-version=$ApimApiVersion")
            $apis = Get-AzJson @('rest', '--method', 'get', '--url', "https://management.azure.com$($res['resourceId'])/apis?api-version=$ApimApiVersion")
            $nowApis = @($apis['value'] | ForEach-Object { [string]$_['name'] } | Sort-Object)
            $beforeApis = @($res['before']['apiIds'] | ForEach-Object { ([string]$_).Split('/')[-1] } | Sort-Object)
            $extra = @($nowApis | Where-Object { $_ -notin $beforeApis })
            Write-Host "    publicNetworkAccess before $($res['before']['publicNetworkAccess']), now $($apim['properties']['publicNetworkAccess']); APIs added since the snapshot: $(if ($extra) { $extra -join ', ' } else { 'none' })"
        }
    }

    foreach ($file in $plan['outFiles']) {
        if ($PSCmdlet.ShouldProcess($file, 'Delete local file with user IDs')) { Remove-Item -LiteralPath $file -Force; Write-Host "  deleted local file: $([IO.Path]::GetRelativePath($RepoRoot, $file))" }
    }

    Write-Host ''
    if ($remaining.Count) {
        Write-Host "Teardown incomplete. Still there ($($remaining.Count)):" -ForegroundColor Yellow
        $remaining | Sort-Object -Unique | ForEach-Object { Write-Host "  $_" }
        exit 1
    }
    Write-Host "Teardown of $script:EnvName finished. Reused resources were left alone. Tear down the companion repo next, if you want to." -ForegroundColor Green
} finally {
    [IO.File]::Delete($script:TaggedFile)
}

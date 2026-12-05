#Requires -Version 7.0
<#
.SYNOPSIS
    azd provision hooks (azure.yaml). Pre: refuses to provision before discovery. Post: records
    the children Bicep added to reused resources in the reuse ledger (BUILD-SPEC 4.3).

.DESCRIPTION
    Pre: fails unless scripts/01-discover.ps1 wrote .azure/<env>/reuse-ledger.json for this
    environment, so `azd provision` never runs on undecided reuse values.
    Post: reads the LEDGER_CHILDREN output of infra/main.bicep (VNet peerings on reused VNets, DNS
    zone links on reused zones) and appends any new ones to the ledger. Idempotent.

.PARAMETER Phase
    pre or post.
#>
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Hook output for the operator.')]
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('pre', 'post')][string]$Phase
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'Method6b.psm1') -Force

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
# azd runs hooks with the environment being provisioned in AZURE_ENV_NAME (also with `azd provision
# -e <name>`, which doesn't change the default environment).
$values = Get-AzdEnvironment -Environment $env:AZURE_ENV_NAME
$envName = [string]$values['AZURE_ENV_NAME']
$ledger = Join-Path $repoRoot ".azure/$envName/reuse-ledger.json"
$python = Get-PythonCommand
$leading = @($python | Select-Object -Skip 1)

Push-Location $repoRoot
try {
    if ($Phase -eq 'pre') {
        & $python[0] @leading -m scripts.lib.ledger check --ledger $ledger --environment $envName
        if ($LASTEXITCODE -ne 0) { throw 'Run ./scripts/01-discover.ps1 before azd provision (BUILD-SPEC 4.1).' }
        return
    }
    $children = if ($values.ContainsKey('LEDGER_CHILDREN') -and $values['LEDGER_CHILDREN']) { [string]$values['LEDGER_CHILDREN'] } else { '[]' }
    & $python[0] @leading -m scripts.lib.ledger add-children --ledger $ledger --children $children --source 'azd provision'
    if ($LASTEXITCODE -ne 0) { throw 'Recording provisioned children in the reuse ledger failed.' }
} finally {
    Pop-Location
}

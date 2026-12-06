#Requires -Version 7.0
<#
.SYNOPSIS
    Shared helpers for the PowerShell scripts in scripts/ (BUILD-SPEC Appendix A).

.DESCRIPTION
    - Invoke-NativeCommand: runs a tool without throwing; returns exit code, stdout and stderr.
    - Get-AzJson: runs an az command that returns JSON; $null on failure.
    - Get-AzdEnvironment: reads `azd env get-values` for an existing environment, read-only.
    - Get-PythonCommand: Python 3.11+ (the repo .venv first).
    - Get-FoundryAgentList: lists agents on the private project endpoint, or reports that this
      machine isn't inside the VNet.
#>
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:NotInVnetMessage = 'Run this from inside the VNet (jump box, VPN or ExpressRoute)'
$script:RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

function Get-NotInVnetMessage { $script:NotInVnetMessage }

function Invoke-NativeCommand {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @()
    )
    if (-not (Get-Command $FilePath -ErrorAction SilentlyContinue)) {
        return [pscustomobject]@{ Found = $false; ExitCode = -1; StdOut = ''; StdErr = "$FilePath not found" }
    }
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    $stdout = [System.Collections.Generic.List[string]]::new()
    $stderr = [System.Collections.Generic.List[string]]::new()
    & $FilePath @ArgumentList 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { $stderr.Add($_.ToString()) } else { $stdout.Add([string]$_) }
    }
    [pscustomobject]@{
        Found    = $true
        ExitCode = $LASTEXITCODE
        StdOut   = ($stdout -join "`n").Trim()
        StdErr   = ($stderr -join "`n").Trim()
    }
}

function ConvertFrom-JsonText {
    <# JSON to hashtables, keeping ISO dates as strings so re-serialized facts match the source. #>
    [CmdletBinding()]
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Text)
    $jsonArgs = @{ AsHashtable = $true; Depth = 100; NoEnumerate = $true }
    if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey('DateKind')) { $jsonArgs.DateKind = 'String' }
    return , ($Text | ConvertFrom-Json @jsonArgs)
}

function Get-AzJson {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string[]]$ArgumentList)
    $r = Invoke-NativeCommand -FilePath 'az' -ArgumentList ($ArgumentList + @('--output', 'json', '--only-show-errors'))
    if ($r.ExitCode -ne 0 -or -not $r.StdOut) { return $null }
    try { return , (ConvertFrom-JsonText $r.StdOut) } catch { return $null }
}

function Get-AzdEnvironment {
    <#
    .SYNOPSIS
        Values of an existing azd environment. Never creates one: `azd env get-values` without an
        existing environment silently creates one named after the folder.
    #>
    [CmdletBinding()]
    [OutputType([hashtable])]
    param(
        [string]$Environment,
        [string]$Cwd
    )
    $cwdArgs = if ($Cwd) { @('--cwd', $Cwd) } else { @() }
    $list = Invoke-NativeCommand -FilePath 'azd' -ArgumentList (@('env', 'list', '--output', 'json') + $cwdArgs)
    if ($list.ExitCode -ne 0) { throw "Couldn't list azd environments$(if ($Cwd) { " in $Cwd" }): $($list.StdErr)" }
    $envs = @(ConvertFrom-JsonText $list.StdOut)
    $selected = if ($Environment) { $envs | Where-Object { $_.Name -eq $Environment } } else { $envs | Where-Object { $_.IsDefault } }
    $selected = @($selected) | Select-Object -First 1
    if (-not $selected) {
        $which = if ($Environment) { "azd environment '$Environment'" } else { 'A default azd environment' }
        throw "$which doesn't exist$(if ($Cwd) { " in $Cwd" })."
    }
    $values = Invoke-NativeCommand -FilePath 'azd' -ArgumentList (@('env', 'get-values', '--output', 'json', '--environment', $selected.Name) + $cwdArgs)
    if ($values.ExitCode -ne 0) { throw "Couldn't read azd environment '$($selected.Name)': $($values.StdErr)" }
    return (ConvertFrom-JsonText $values.StdOut)
}

function Get-PythonCommand {
    <# Python 3.11 or later, as an array: executable then leading arguments. #>
    [CmdletBinding()]
    [OutputType([string[]])]
    param()
    $candidates = @(
        , @((Join-Path $script:RepoRoot '.venv/Scripts/python.exe'))
        , @((Join-Path $script:RepoRoot '.venv/bin/python'))
        , @('py', '-3.11')
        , @('python3')
        , @('python')
    )
    foreach ($c in $candidates) {
        $exe = $c[0]
        if (-not ((Test-Path $exe) -or (Get-Command $exe -ErrorAction SilentlyContinue))) { continue }
        $leading = @($c | Select-Object -Skip 1)
        $r = Invoke-NativeCommand -FilePath $exe -ArgumentList ($leading + @('-c', 'import sys; print(sys.version_info >= (3, 11))'))
        if ($r.ExitCode -eq 0 -and $r.StdOut -eq 'True') { return , $c }
    }
    throw 'Python 3.11 or later is required (BUILD-SPEC Appendix A).'
}

function Get-FoundryAgentList {
    <#
    .SYNOPSIS
        GET {endpoint}/agents?api-version=v1 with a Foundry token. Returns @{ reachable; items;
        message }. Never prints or returns the token.
    #>
    [CmdletBinding()]
    [OutputType([hashtable])]
    param([Parameter(Mandatory)][string]$Endpoint)
    $Endpoint = $Endpoint.TrimEnd('/')
    $token = Invoke-NativeCommand -FilePath 'az' -ArgumentList @('account', 'get-access-token', '--scope', 'https://ai.azure.com/.default', '--query', 'accessToken', '--output', 'tsv')
    if ($token.ExitCode -ne 0) { return @{ reachable = $false; message = "Couldn't get a Foundry token: $($token.StdErr)" } }
    try {
        $response = Invoke-WebRequest -Uri "$Endpoint/agents?api-version=v1" -Headers @{ Authorization = "Bearer $($token.StdOut)" } -TimeoutSec 20 -SkipHttpErrorCheck
    } catch {
        return @{ reachable = $false; message = "$script:NotInVnetMessage. Couldn't connect to the project endpoint ($($_.Exception.GetType().Name))" }
    } finally {
        Remove-Variable token -ErrorAction SilentlyContinue
    }
    if ($response.StatusCode -eq 403 -and $response.Content -match 'Public access is disabled') {
        return @{ reachable = $false; message = "$script:NotInVnetMessage. The project endpoint is private" }
    }
    if ($response.StatusCode -ge 400) {
        return @{ reachable = $false; message = "Listing agents returned HTTP $($response.StatusCode)" }
    }
    # versions.latest.definition is confirmed live on GET /agents/{name} (scripts/20-ensure-agent.py,
    # M5); kind matches the companion's scripts/60-direct-control-calls.py. VERIFY: paging on the
    # cloud list endpoint. Learn's Foundry Local agents reference shows the list object
    # {data, first_id, last_id, has_more}; the Microsoft Foundry REST reference doesn't say.
    $body = ConvertFrom-JsonText $response.Content
    $items = foreach ($a in @($body['data'])) {
        $latest = if ($a['versions']) { $a['versions']['latest'] } else { $null }
        $definition = if ($latest -and $latest['definition']) { $latest['definition'] } else { @{} }
        @{ name = [string]$a['name']; kind = [string]$definition['kind']; model = [string]$definition['model'] }
    }
    if ($body['has_more']) { Write-Warning 'The agent list has more pages; only the first page was read.' }
    return @{ reachable = $true; items = @($items) }
}

Export-ModuleMember -Function Get-NotInVnetMessage, Invoke-NativeCommand, ConvertFrom-JsonText, Get-AzJson, Get-AzdEnvironment, Get-PythonCommand, Get-FoundryAgentList

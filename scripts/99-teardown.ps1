#Requires -Version 7.0
<#
.SYNOPSIS
    Ledger-driven, ownership-aware teardown (-WhatIf, -Force); never deletes the resource group or a reused parent.
.NOTES
    Placeholder. Milestone: M10 (BUILD-SPEC section 14). Runs anywhere; deleting a created agent needs the VNet.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

throw 'Not implemented yet: milestone M10 (BUILD-SPEC section 14).'

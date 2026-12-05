# Demo runbook

Milestones M6 and M10 complete this runbook from BUILD-SPEC section 12 (portal steps, smoke tests
S1–S4, tests T1–T8 and the `99-teardown.ps1 -WhatIf` output).

## 1. Prerequisites and discovery (anywhere)

```powershell
./scripts/00-check-prereqs.ps1            # add -SkipPowerPlatform until pac is set up
./scripts/01-discover.ps1                 # rerun from the jump box to include the agent row
```

- `00-check-prereqs.ps1` fails if a resource provider isn't registered (`Microsoft.PowerPlatform`
  and `Microsoft.ApiManagement` included). Registering one is a subscription-owner action:
  `az provider register --namespace <namespace>`.
- `01-discover.ps1` prints the reuse table and writes azd values and
  `.azure/<env>/reuse-ledger.json`. If it stops, it names the row and what to set; nothing is
  written. See [reuse-and-ownership.md](reuse-and-ownership.md).
- From a laptop, the **Foundry agent** row is skipped with "Run this from inside the VNet (jump
  box, VPN or ExpressRoute)". Rerun on the jump box to resolve `TARGET_AGENT_NAME`; if the
  project has more than one prompt agent, set `TARGET_AGENT_NAME` first.

## 2. Power Platform network and enterprise policy (anywhere)

Before the first `azd provision`:

- `Microsoft.PowerPlatform` must be registered in the subscription (`00-check-prereqs.ps1` fails
  otherwise; registering is a subscription-owner action).
- `azd provision` refuses to start until `01-discover.ps1` has written the reuse ledger.

```powershell
azd provision                                         # operator go-ahead required
./scripts/15-enterprise-policy.ps1                    # read-only: shows the policy and subnets
./scripts/15-enterprise-policy.ps1 -Link              # Power Platform admin; typed confirmation
./scripts/15-enterprise-policy.ps1 -Diagnose          # after the link settles (up to 30 minutes)
```

What `azd provision` creates (path A, reusing the companion's internal-mode APIM):

| Resource | Notes |
|---|---|
| Two VNets, `ppVnet1Prefix` in `ppRegion1` and `ppVnet2Prefix` in `ppRegion2` | Tagged `azd-env-name` |
| One `/27` subnet per VNet, delegated to `Microsoft.PowerPlatform/enterprisePolicies` | 27 usable addresses (Learn sizing: 25–30 per production environment) |
| One NSG per subnet | Outbound 443 to the APIM private IP and to `AzureActiveDirectory`; deny other outbound to the virtual network ranges |
| Peerings with the gateway VNet, both directions | The gateway side is a ledger child on the reused VNet |
| Links from the APIM private DNS zone to both VNets | Ledger children on the reused zone, tagged |
| Enterprise policy, kind `NetworkInjection`, location `powerPlatformGeo` | Not linked to any environment |

The postprovision hook prints each child it records in `.azure/<env>/reuse-ledger.json`.

**Linking (manual, Power Platform admin).** Linking changes networking for **every** supported
connector and plug-in in the environment and can cause up to 30 minutes of instability. Use a
dedicated demo environment. `-Link` prints that warning in red, asks for the environment ID to be
typed, never replaces another linked policy, and records the link in the ledger. If the admin who
links isn't the one who provisioned, grant them Reader on the policy first. If the admin links in
the admin center instead (Security > Data and privacy > Azure Virtual Network policies), the
ledger has no record of the link; unlink it before teardown all the same.

**Check (S1, V3).** `-Diagnose` runs `Test-DnsResolution` and `Test-NetworkConnectivity` (443) to
`APIM_GATEWAY_HOST` from the delegated subnet in each region. Pass: the host resolves to
`APIM_PRIVATE_IP` and TCP 443 connects in both regions.

**Unlinking** (before teardown): `./scripts/15-enterprise-policy.ps1 -Unlink`, same warning and
confirmation. The delegated subnets can't be deleted while the policy is linked.

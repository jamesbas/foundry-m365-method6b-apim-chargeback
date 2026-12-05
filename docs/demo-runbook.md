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

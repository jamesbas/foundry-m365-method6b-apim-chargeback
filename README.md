# Foundry agents in Microsoft 365 Copilot and Teams through Copilot Studio and a private APIM (Method 6B)

Users in Microsoft 365 Copilot and Teams talk to a Copilot Studio agent that calls a **private**
Foundry agent through a **private APIM** over Power Platform virtual network support. APIM
validates each user's token, enforces per-user token limits and logs user-level usage for
showback and chargeback. No part of the path is reachable from the public internet.

This repo is the sibling of the Method 2 companion repo,
[foundry-m365-chargeback](https://github.com/jamesbas/foundry-m365-chargeback). It discovers the
Azure resources the companion created, reuses them, and creates only what's missing.

> **Status:** M6 (Copilot Studio) is built but paused until a Power Platform environment exists in this subscription's tenant; M7's Foundry trace join (C4) is confirmed; M8's KQL functions price and attribute the gateway traffic; M9 adds the workbook, probes, findings report and cost-center export. The full README follows
> [docs/BUILD-SPEC.md](docs/BUILD-SPEC.md) Appendix B in milestone M10.

**Teardown order:** tear down this repo first, then the companion repo
([docs/reuse-and-ownership.md](docs/reuse-and-ownership.md)).

## Quick start (so far)

1. Point the azd environment at the existing resource group and the companion repo:
   `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_LOCATION`, `COMPANION_REPO_PATH` and
   `COMPANION_ENV_NAME` (`azd env set`).
2. `./scripts/00-check-prereqs.ps1` (add `-SkipPowerPlatform` until the pac CLI and
   `POWER_PLATFORM_ENVIRONMENT_ID` are set up).
3. `./scripts/01-discover.ps1`, from the jump box to include the Foundry agent. Review the reuse
   table.
4. `azd provision` (with the operator's go-ahead): the Power Platform delegated VNets in both
   regions, peerings with the gateway VNet, APIM DNS zone links and the enterprise policy.
5. A Power Platform admin links the policy: `./scripts/15-enterprise-policy.ps1 -Link` (expect up
   to 30 minutes of connection instability in that environment), then runs `-Diagnose`.
6. `./scripts/05-entra-apps.ps1` (Entra apps), then rerun `01-discover.ps1` and `azd provision`
   for the role assignments ([runbook section 4](docs/demo-runbook.md)).
7. On the jump box: `scripts/20-ensure-agent.py`, then `azd env set TARGET_AGENT_NAME <name>`,
   `azd provision` for the foundry-agent API, and smoke tests S3/S4
   ([runbook section 5](docs/demo-runbook.md)).
8. Copilot Studio: `scripts/30-build-connector.ps1 -Deploy`, build the agent once, then
   `scripts/35-import-solution.ps1 -Export` ([runbook section 6](docs/demo-runbook.md)).
9. On the jump box: `scripts/60-probe.py`. Then anywhere: `scripts/70-findings.py --probe
   out/probe-results.json` and `scripts/80-export-chargeback.py` ([runbook section 9](docs/demo-runbook.md)).

## What's automated vs manual (so far)

| Step | Automated | Manual | Notes |
|---|---|---|---|
| Choose the deployment target and companion environment | | Yes | azd values (BUILD-SPEC 6.1) |
| Check prerequisites | Yes (script 00) | Register missing resource providers | Read-only |
| Discover and decide reuse vs create | Yes (script 01) | Review the table | Jump box for the agent row |
| Provision missing resources and children on reused ones | Yes (`azd provision`) | | Anywhere. Hooks: refuses to run before discovery; records children in the ledger |
| Enterprise policy | Yes (Bicep) | A Power Platform admin links it (script 15 `-Link` or the admin center) | Up to 30 minutes of instability |
| Subnet diagnostics from both delegated subnets | Yes (script 15 `-Diagnose`) | | After the link |
| Make APIM private (paths B, C) | Yes (`azd provision`, script 10) | Typed confirmation after the consumer check | Path A: already private, nothing to do |
| Gateway smoke tests S1, S2 | Yes (script 25) | | S1 on the jump box, S2 outside the VNet |
| Entra apps (gateway, connector) and app assignments | Yes (script 05) | Admin consent on the connector app; the connector secret (M6) | Anywhere. Needs Application Administrator or similar |
| Role assignments | Yes (`azd provision`, `modules/rbac.bicep`) | | Only the ones discovery finds missing |
| Target agent | Yes (script 20: reuse, or create a prompt agent) | Set `TARGET_AGENT_NAME` on the laptop if run on the jump box | Inside the VNet |
| foundry-agent API, policy and logging on APIM | Yes (`azd provision`) | | Reuses the APIM's loggers and diagnostic settings |
| Gateway smoke tests S3, S4 | Yes (script 25) | | Inside the VNet, as an operator assigned to the gateway app |
| Custom connector | Yes (script 30: render, create or update in the solution) | Create the solution once; paste the connector secret; copy the redirect URL to azd | Needs `POWER_PLATFORM_ENVIRONMENT_ID` and `pac auth create` |
| Copilot Studio agent and Ask Foundry topic | Yes after the first build (script 35 imports; `-Export` unpacks into the repo) | Build it once in Copilot Studio; publish to Teams and Microsoft 365 Copilot; share | [copilot-studio/README.md](copilot-studio/README.md) |
| KQL functions (`fn6b_*`) | Yes (`azd provision`) | | Fixture tests: `python tests/kql/run_kql_tests.py` ([runbook section 8](docs/demo-runbook.md)) |
| Chargeback workbook | Yes (`azd provision`) | | New workbook on the reused workspace; `--workbook` checks its queries ([runbook section 9](docs/demo-runbook.md)) |
| Probes T3, T6, T8 | Yes (script 60) | Get a gateway token for each extra test user | Inside the VNet |
| Findings report (T1-T8, V1-V10) | Yes (script 70) | Review `out/findings.md` | Anywhere, about 15 minutes after the probes |
| Cost-center export | Yes (script 80) | | Anywhere. No user IDs in the CSV |

## License

[MIT](LICENSE)

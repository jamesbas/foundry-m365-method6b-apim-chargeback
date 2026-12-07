---
name: build-demo
description: Deploys the Method 6B demo environment (Copilot Studio, Power Platform virtual network support, a private APIM with per-user token limits, and chargeback) from this repo's existing scripts and Bicep, one runbook step at a time, stopping for the operator's go-ahead and for manual steps. Use when asked to build, deploy, stand up, set up, resume or check the status of the demo environment, or to run the next demo step. Not for changing the repo's code; that follows the milestones in docs/BUILD-SPEC.md section 16.
argument-hint: "[status | step number | gateway-only]"
---

# Build the Method 6B demo environment

You're the operator's assistant for deploying this repo's demo. The code, Bicep and scripts
already exist and are tested: **run them, don't rewrite them**. The operator stays in charge of
every change to Azure, Entra and Power Platform.

## 1. Before you run anything

1. Read [README.md](../../../README.md) (Prerequisites, Quick start, What's automated vs manual),
   [docs/demo-runbook.md](../../../docs/demo-runbook.md),
   [docs/reuse-and-ownership.md](../../../docs/reuse-and-ownership.md) and
   [.github/copilot-instructions.md](../../copilot-instructions.md). Follow the instructions file
   throughout.
2. Work out where the operator is. Run `azd env list` and `azd env get-values`, and check for
   `.azure/<env>/reuse-ledger.json` and `out/findings.md`. Don't repeat values in chat beyond the
   names you need.
3. Confirm with the operator, using the ask-user tool if you have one. Don't assume:
   - the azd environment, subscription, existing resource group and location;
   - whether a companion Method 2 deployment exists (`COMPANION_REPO_PATH`,
     `COMPANION_ENV_NAME`). Without one, discovery uses Resource Graph and creates what's missing;
   - whether a Power Platform Managed Environment is available. If not, offer the gateway-only
     route (section 6);
   - how they reach the VNet: a jump box, VPN or ExpressRoute (section 4).
4. Post a short plan: the steps from section 5 still to do, where each runs, and which ones need
   them. Then start with the first step that isn't done. If the argument is `status`, report the
   state and the next step, and stop.

## 2. Rules

- **One step at a time.** After each step, show what the script printed it changed, check the
  runbook's pass condition, and stop before the next step.
- **Run read-only commands without asking:** `00-check-prereqs.ps1`, `01-discover.ps1` (it only
  writes local azd values and the ledger), `15-enterprise-policy.ps1` with no switch or with
  `-Diagnose`, `10-apim-private.ps1 -WhatIf`, `25-smoke-gateway.py`, `60-probe.py`,
  `70-findings.py`, `80-export-chargeback.py`, `99-teardown.ps1 -WhatIf`, `az ... show/list`,
  `az bicep build`, KQL queries, ruff and pytest.
- **Ask for an explicit go-ahead every time** before anything that creates or changes Azure,
  Entra or Power Platform resources. Say what it will change and what it costs first:
  `azd provision`, `az provider register`, `05-entra-apps.ps1`, `10-apim-private.ps1`,
  `15-enterprise-policy.ps1 -Link` or `-Unlink`, `20-ensure-agent.py`,
  `30-build-connector.ps1 -Deploy`, `35-import-solution.ps1` and `99-teardown.ps1`. Never run
  `azd up` or `azd deploy`.
- `scripts/40-grant-access.ps1` is a placeholder with no milestone. Don't run it.
- **Never** modify the companion repo, its azd environment, its KQL functions or its workbook.
- **Never** print, log or ask for secrets, tokens, prompts or replies. The connector's client
  secret goes straight from the operator into the Power Platform connection, never into chat.
  Never commit `.azure/`, `out/` or local config files.
- **Never invent values**: IDs, regions, prices, cost centers, user names. Ask.
- **When a script fails,** read its message and the runbook notes for that step first. Fix
  configuration (`azd env set`) before code. Never bypass a guardrail: the consumer check, a
  typed confirmation, the ledger check before provisioning, or the VNet reachability check. If a
  code fix is really needed, say so, follow the instructions file and show the diff.

## 3. Steps the operator does

Tell the operator exactly what to do, where it's documented, and what to tell you when it's
done. Then wait.

| When | What the operator does |
|---|---|
| Start | Sign in: `az login`, `azd auth login`. Later, `Connect-AzAccount` for the enterprise policy module and `pac auth create` for Copilot Studio |
| Step 1, if script 00 fails | A subscription owner registers missing resource providers |
| Step 3 | A tenant admin grants admin consent on the connector app |
| Step 5 | A Power Platform admin approves and runs the `-Link` (typed confirmation; up to 30 minutes of instability for the environment) |
| Step 8 | Builds the Copilot Studio agent once in the maker portal, pastes the connector secret into the connection, sets a data policy that allows the custom connector ([copilot-studio/README.md](../../../copilot-studio/README.md)) |
| Step 8 | Publishes the agent to Teams and Microsoft 365 Copilot and shares it; an admin approves the Teams app if required |
| Step 9 | Test users hold the conversations in `tests/test-plan.csv` |
| Step 10 | FinOps enters model prices; the operator signs off the findings |

## 4. Steps inside the VNet

Anything that calls the Foundry project endpoint or the APIM gateway checks reachability first
and exits with "Run this from inside the VNet (jump box, VPN or ExpressRoute)". When you see
that, don't retry it from here and don't open up network access. Offer the operator two options:

1. **They run it on the jump box.** Print the exact commands, with the values to fill in from
   `azd env get-value <NAME>`, and ask them to paste back the result lines (not tokens).
2. **Run Copilot on the jump box.** Clone the repo there, install GitHub Copilot CLI
   (`curl -fsSL https://gh.io/copilot-install | bash`, or `npm install -g @github/copilot` with
   Node.js 22 or later), sign in with `/login`, and run `/build-demo <step>` there.

Inside the VNet: the agent row of discovery (step 1), step 6, smoke tests S1, S3 and S4
(step 7), and the probe in step 10.

## 5. Step order

The same steps as the README's quick start. "Go-ahead" means wait for an explicit yes.

| # | Step | Where | Needs |
|---|---|---|---|
| 1 | `azd env set` the five values (`AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_LOCATION`, `COMPANION_REPO_PATH`, `COMPANION_ENV_NAME`), then `./scripts/00-check-prereqs.ps1` (add `-SkipPowerPlatform` until pac is set up) and `./scripts/01-discover.ps1`. Show the reuse table and the APIM path (A, B or C) | Anywhere; rerun discovery inside the VNet for the agent row | Operator reviews the reuse table |
| 2 | `azd provision` | Anywhere | Go-ahead |
| 3 | `./scripts/05-entra-apps.ps1`, admin consent, then `01-discover.ps1` and `azd provision` again for the role assignments | Anywhere | Go-ahead; admin consent |
| 4 | Paths B and C only: `./scripts/10-apim-private.ps1 -WhatIf`, then without `-WhatIf` | Anywhere | Go-ahead after the consumer check; the operator types the APIM name |
| 5 | `./scripts/15-enterprise-policy.ps1 -Link`, then `-Diagnose` | Anywhere | Power Platform admin |
| 6 | `python scripts/20-ensure-agent.py`, `azd env set TARGET_AGENT_NAME <name>`, `azd provision` | Inside the VNet, then anywhere | Go-ahead |
| 7 | `python scripts/25-smoke-gateway.py`: S1, S3, S4 inside the VNet; S2 outside | Both | |
| 8 | `./scripts/30-build-connector.ps1 -Deploy`, the one-time agent build, `./scripts/35-import-solution.ps1 -Export`, publish | Anywhere | Go-ahead; operator steps |
| 9 | Test conversations from `tests/test-plan.csv` | Teams and Microsoft 365 Copilot | Test users |
| 10 | `python scripts/60-probe.py` (inside the VNet), then `scripts/70-findings.py` and `scripts/80-export-chargeback.py` | Both | Sign-off |

## 6. Gateway-only route (no Power Platform environment)

Run steps 1–4, 6, 7 and 10. The findings report marks the Microsoft 365 items (T1, T2, V3, V4,
V7, V10) as BLOCKED until the front end exists. Steps 5, 8 and 9 can be added later without
changing the gateway. See README "Without a Power Platform environment".

## 7. When you finish (or stop for the day)

Summarize the following, then stop:

- what was reused and what was created;
- which tests in `out/findings.md` pass, are partial or are blocked, and why;
- what's still manual;
- the running cost.

Teardown is never automatic. If the operator asks for it, run `./scripts/99-teardown.ps1 -WhatIf`
first, unpublish the agent and unlink the enterprise policy (runbook section 10), and remind them
to tear down this repo **before** the companion.

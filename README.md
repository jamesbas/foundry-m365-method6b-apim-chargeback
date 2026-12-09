![Method 6B: private path, verified users, per-user limits](docs/images/banner.jpg)

# Foundry agents in Microsoft 365 Copilot and Teams through Copilot Studio and a private APIM (Method 6B)

Microsoft 365 Copilot and Teams can only call agent endpoints on the public internet, so a
private Foundry project can't publish to them directly. Method 6B keeps the whole path private
**and** puts a gateway in front of the agent. Users talk to a Copilot Studio agent. Its custom
connector calls run in a Power Platform delegated subnet and reach a **private APIM**, which:

- validates each user's Entra token;
- enforces a **per-user token limit**;
- logs user-level usage for showback and chargeback;
- calls the private Foundry agent as its own managed identity.

Nothing on the path is reachable from the public internet.

![Method 6B: observability and chargeback](docs/images/method-06b-observability-chargeback.png)

*Target architecture for a customer, shown as Contoso. This demo builds the path and capture points
C2–C4, with these differences:*
- *C1 (Copilot Studio events to Application Insights) is dropped (Q3): Copilot Studio can't send to
  the private, Entra-only Application Insights.*
- *The demo reuses the companion's internal-mode APIM (path A), not a Standard v2 APIM with an
  inbound private endpoint. Paths B and C are supported and were checked with a throwaway Standard v2
  deployment.*
- *The phase 2 AI gateway (C5) isn't built.*
- *The Agents usage report (C6) is an optional manual import.*

The path as this demo builds it:

```mermaid
flowchart LR
  U["Teams / Microsoft 365 Copilot"] --> CS["Copilot Studio agent<br/>(Managed Environment)"]
  CS --> CC["Custom connector<br/>user's Entra token"]
  CC -- "delegated subnets<br/>(eastus + westus)" --> APIM["Private APIM<br/>validate token, per-user token limit,<br/>gateway + LLM logs"]
  APIM -- "managed identity,<br/>private endpoint" --> AG["Private Foundry agent"]
  APIM -. "logs" .-> LAW[("Log Analytics<br/>fn6b_* functions, workbook")]
  AG -. "traces" .-> LAW
```

*Created by this repo: the delegated VNets and enterprise policy, the APIM API, policy and
logging, the KQL functions, the workbook and two Entra apps. Reused from the Method 2 companion
repo: the Foundry account, project, models and agent, the workspace, Application Insights, DNS
zones, the jump box and its APIM.* The full diagrams are in
[docs/architecture.md](docs/architecture.md).

## Method 2 vs Method 6B

This repo is the sibling of the Method 2 companion repo,
[foundry-m365-chargeback](https://github.com/jamesbas/foundry-m365-chargeback). Read its
[why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md)
for the full comparison.

| | Method 2 (companion) | Method 6B (this repo) |
|---|---|---|
| Front end | Foundry's REST publishing to Microsoft 365 | A Copilot Studio agent with a custom connector |
| Gateway in front of the agent | None | Private APIM |
| Observability, showback and chargeback | Yes, it's the companion's main purpose: Purview audit, Foundry traces and hosted-agent spans in one workspace, a workbook and a monthly export | Yes: gateway and LLM logs joined to Foundry traces, a workbook and a monthly export |
| Per-user attribution | From telemetry: exact for hosted agents (the agent stamps the user), approximate for prompt agents (time-window join) unless Foundry's traces record the user; every row labeled with its method and confidence | From the token APIM validated, exact for every agent type (`GatewayJwt`, `Exact`) |
| Per-user enforcement (token limits, throttling) | No | Yes (`llm-token-limit` keyed on the user) |
| Extra cost and moving parts | None | Copilot Studio capacity, premium connector, Managed Environment, delegated subnets in two regions, an environment-wide network policy |

Choose Method 2 by default; it already gives you observability, showback and per-user
chargeback. Choose Method 6B when you need per-user quotas or throttling, a user identity
verified at a gateway, or exact per-user chargeback for prompt agents.

## What the demo proves, and what it doesn't

| # | Goal | Status in this build (`out/findings.md`) |
|---|---|---|
| G1 | Nothing is publicly reachable | Proved: S1, S2 (path A, internal-mode APIM) |
| G2 | Copilot Studio reaches the private APIM over Power Platform VNet support | **Proved** in a demo tenant: APIM resolves and connects from both delegated subnets (V3), and real Copilot Studio calls from the test pane, Teams and Microsoft 365 Copilot Chat arrived from a delegated subnet with the user's validated `oid` (V10). One user only (T1 partial) |
| G3 | The user's identity is verified at the gateway | Proved: S3, S4; every gateway row carries the validated `oid` |
| G4 | Per-user enforcement | Proved for one user: 429 with `Retry-After` at the limit (T3 partial; needs a second test user) |
| G5 | Exact per-user chargeback | Proved: priced, attributed rows; gateway tokens match Foundry traces (T4, V1, V2) |
| G6 | Reuse the companion's estate | Proved: discovery reused 19 resources and created only the rest |
| G7 | Method 2 and Method 6B side by side | Proved: the workbook's Method 2 vs 6B tab |

**Not in scope:**

- **Replacing Method 2.** It stays the default.
- **Native publishing from Foundry.** Users reach the Copilot Studio agent, not a
  Foundry-published one.
- **Copilot Studio's "Add Foundry agent" connected agent, or A2A (Method 7).** Alternatives to
  watch.
- **An agent flow with "HTTP with Microsoft Entra ID (preauthorized)" (option A).** It calls
  with one shared identity, so it gives showback only. This repo uses a per-user OAuth custom
  connector instead.
- **The AI gateway on the agent's model calls (C5, Phase 2).** A disabled flag only.
- **Production hardening.** Out of scope: multi-region APIM, customer-managed keys, private
  Log Analytics query access, and Power Platform data loss prevention design.

## Reuse and ownership

`scripts/01-discover.ps1` finds each resource in this order: an azd override, then the
companion's azd environment (read-only), then Azure Resource Graph. If nothing is found, it
marks the resource **create**. It checks each found resource's fitness, writes the decisions
to azd values, and writes a reuse ledger (`.azure/<env>/reuse-ledger.json`). Every child this
repo later adds to a reused resource goes into the ledger, so teardown removes exactly those.

The reuse table from this demo's run (path A):

| Resource | Decision | Source |
|---|---|---|
| Resource group | reused (not owned) | azd override |
| Foundry account, project, model deployments | reused | companion |
| Foundry agent | reused | previous run (verified from the jump box) |
| Foundry VNet, jump box and Bastion | reused | companion |
| Foundry private DNS zones (3) | reused | Resource Graph |
| Log Analytics, Application Insights, private link scope | reused | companion |
| API Management (Developer, internal VNet mode) | reused | companion |
| Gateway VNet and APIM private DNS zone | reused | Resource Graph |
| Reference tables (`ModelPricing_CL`, `UserDirectory_CL`, `AgentsUsageReport_CL`), `fn_*` functions | reused | Resource Graph |
| Test user group | reused (not owned) | companion |
| Power Platform VNets, enterprise policy, peerings, APIM logging, workbook | create | new |
| Role: APIM identity → Foundry Agent Consumer | create | new |
| Entra apps (gateway, connector) | this repo | Entra |

**Teardown order: tear down this repo first, then the companion.** The companion's teardown
deletes the Foundry account, workspace and APIM this repo depends on. See
[docs/reuse-and-ownership.md](docs/reuse-and-ownership.md).

## Prerequisites

- **Azure:** Owner, or Contributor plus User Access Administrator, on the resource group.
  Registered providers `Microsoft.PowerPlatform` and `Microsoft.ApiManagement` (script 00 checks
  them). The companion repo provisioned through its M3, and through its M12 to reuse its APIM.
- **Entra:** Application Administrator (or similar) for the two app registrations, and a tenant
  admin for consent on the connector app.
- **Power Platform:** a dedicated **Managed Environment** with Dataverse, in the region whose
  Azure pair matches the delegated VNets (default United States: eastus + westus), **in the same
  Entra tenant as the Azure subscription**, whose data policies allow custom connectors. A Power
  Platform admin links the enterprise policy. To try the Copilot Studio side first, without Azure,
  use the mock connector ([copilot-studio/README.md](copilot-studio/README.md#try-it-with-the-mock-no-azure)).
- **Licenses:** a Copilot Studio licence (or trial), the premium connector entitlement, and
  Microsoft 365 Copilot or Teams for the test users. The Copilot Studio included with Microsoft 365
  Copilot can't call custom connectors.
- **Test users:** at least two, in the test user group, assigned to the gateway app.
- **Tools:** PowerShell 7, Python 3.11, Azure CLI with Bicep, azd, and the pac CLI (pinned in
  script 00) for the Copilot Studio steps.
- **Network:** a jump box, VPN or ExpressRoute into the VNet for the steps marked "inside the
  VNet".

### Without a Power Platform environment

The gateway and chargeback layer stands on its own. Run steps 1–4, 6, 7 and 10 of the quick
start: discovery, provisioning, Entra apps, the target agent, smoke tests, probes, findings and
export. Then call the gateway from inside the VNet with a user token for the gateway app.
`scripts/60-probe.py` does exactly that. You get the private APIM, per-user token limits,
attributed chargeback, the workbook and the reconciliation against Foundry traces.

The findings report marks the Microsoft 365 items (T1, T2, V3, V4, V7, V10) as BLOCKED until
the front end exists; it counts calls from the delegated subnets as Copilot Studio traffic. Add
the front end later without changing the gateway: steps 5, 8 and 9.

The Copilot Studio side can be built and tested on its own, too, with the mock connector and no
Azure ([copilot-studio/README.md](copilot-studio/README.md#try-it-with-the-mock-no-azure)). In
December 2026 that proved the topic, the multi-turn response ID and the token-limit message in a
demo tenant; `copilot-studio/solution-mock/` holds the exported result. It doesn't prove the
private network path, per-user sign-in or attribution.

## Quick start

| # | Step | Where |
|---|---|---|
| 1 | Point azd at the resource group and the companion: `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_LOCATION`, `COMPANION_REPO_PATH`, `COMPANION_ENV_NAME` (`azd env set`). Then `./scripts/00-check-prereqs.ps1` and `./scripts/01-discover.ps1`; review the reuse table | Anywhere; rerun discovery inside the VNet for the agent row |
| 2 | `azd provision`: creates only what discovery marked create, plus children on reused resources | Anywhere |
| 3 | `./scripts/05-entra-apps.ps1`, admin consent on the connector app, then `01-discover.ps1` and `azd provision` again for the role assignments | Anywhere |
| 4 | Paths B and C only: `./scripts/10-apim-private.ps1` | Anywhere |
| 5 | A Power Platform admin runs `./scripts/15-enterprise-policy.ps1 -Link`, then `-Diagnose` (up to 30 minutes of instability) | Anywhere |
| 6 | `python scripts/20-ensure-agent.py`, `azd env set TARGET_AGENT_NAME <name>`, `azd provision` | Inside the VNet, then anywhere |
| 7 | `python scripts/25-smoke-gateway.py`: S1, S3, S4 inside the VNet; S2 outside | Both |
| 8 | `./scripts/30-build-connector.ps1 -Deploy`, build the Copilot Studio agent once, `./scripts/35-import-solution.ps1 -Export`; paste the connector secret; publish to Teams and Microsoft 365 Copilot | Anywhere |
| 9 | Test users follow `tests/test-plan.csv` | Teams and Microsoft 365 Copilot |
| 10 | `python scripts/60-probe.py` (inside the VNet), then `scripts/70-findings.py` and `scripts/80-export-chargeback.py` | Both |

Step-by-step detail, with what each step changes: [docs/demo-runbook.md](docs/demo-runbook.md).
Presenting it? [docs/how-to-demo.md](docs/how-to-demo.md) has the talk track: a 5-minute
version, a 20–30 minute main track and optional deep dives.

## Build it with GitHub Copilot

Instead of running the quick start by hand, you can let GitHub Copilot run it for you. The repo
includes an agent skill, [.github/skills/build-demo](.github/skills/build-demo/SKILL.md). It
runs the existing scripts and Bicep in the runbook's order, one step at a time; it doesn't write
new infrastructure. It works in VS Code chat (agent mode) and in GitHub Copilot CLI.

1. Meet the [prerequisites](#prerequisites): the roles, licences, Power Platform environment and
   tools are the same either way.
2. Open the cloned repo in VS Code or start `copilot` in its folder, and sign in with `az login`
   and `azd auth login`.
3. In chat, type `/build-demo`. Add `status` to see where you are, a step number to run one step,
   or `gateway-only` if you don't have a Power Platform environment yet.

What Copilot does and doesn't do:

- It confirms the target with you, posts a plan, and stops after each step to show what changed.
- It runs read-only checks (prerequisites, discovery, smoke tests, probes, findings) on its own,
  but **asks for your go-ahead before every change** to Azure, Entra or Power Platform:
  `azd provision`, the Entra apps, making APIM private, linking the enterprise policy, the agent,
  the connector and teardown.
- It hands back to you for what only a person can do: sign-ins, admin consent, the Power Platform
  admin's policy link, building the Copilot Studio agent once, pasting the connector secret into
  the connection, publishing to Teams and Microsoft 365 Copilot, the test conversations and
  model prices. It never asks for secrets or tokens in chat.
- **Steps inside the VNet:** Copilot on your laptop can't reach the private endpoints. When a
  script says "Run this from inside the VNet", Copilot gives you the commands to run on the jump
  box, or you can install Copilot CLI on the jump box and run `/build-demo` there.

## What's automated vs manual

| Step | Automated | Manual | Notes |
|---|---|---|---|
| Choose the deployment target and companion environment | | Yes | azd values (BUILD-SPEC 6.1) |
| Check prerequisites | Yes (script 00) | Register missing resource providers | Read-only |
| Discover and decide reuse vs create | Yes (script 01) | Review the table | Jump box for the agent row |
| Provision missing resources and children on reused ones | Yes (`azd provision`) | | Anywhere. Hooks refuse to run before discovery and record children in the ledger |
| Entra apps (gateway, connector) and app assignments | Yes (script 05) | Admin consent on the connector app | Needs Application Administrator or similar |
| Role assignments | Yes (`azd provision`, `modules/rbac.bicep`) | | Only the ones discovery finds missing |
| Make APIM private (paths B, C) | Yes (script 10) | Typed confirmation after the consumer check | Path A: already private |
| Enterprise policy | Yes (Bicep creates it; script 15 links it) | A Power Platform admin runs the link | Up to 30 minutes of instability |
| Subnet diagnostics from both delegated subnets | Yes (script 15 `-Diagnose`) | | After the link |
| Target agent | Yes (script 20: reuse, or create a prompt agent) | | Inside the VNet |
| `foundry-agent` API, policy and logging on APIM | Yes (`azd provision`) | | Reuses the APIM's loggers and diagnostic settings |
| Gateway smoke tests S1–S4 | Yes (script 25) | | S1, S3, S4 inside the VNet; S2 outside |
| Custom connector and Copilot Studio solution | Yes (scripts 30, 35; script 30 creates the solution; script 35 swaps tenant values for `{{tokens}}` on export and back on import) | Build the agent once (classic orchestration, Ask Foundry, On Error, Conversational boosting redirect); paste the connector secret; a data policy that allows the custom connector | Needs `POWER_PLATFORM_ENVIRONMENT_ID` and `pac auth create` |
| Publish the agent to Teams and Microsoft 365 Copilot | | Yes, and share it (**Show to my teammates and shared users**) | Maker portal and Microsoft 365 admin center ([copilot-studio/README.md](copilot-studio/README.md)) |
| Test conversations | | Yes | `tests/test-plan.csv` |
| KQL functions and workbook | Yes (`azd provision`) | | Fixture and workbook query tests: `tests/kql/run_kql_tests.py` |
| Probes, findings, export | Yes (scripts 60, 70, 80) | Review and sign off | Probes inside the VNet |
| Model prices and cost centers | Reused from the companion | FinOps enters prices | No default prices |
| Teardown | Yes (script 99) | Unpublish, remove the connector, unlink the policy | Created resources and children only; reused resources stay |
| Phase 2 AI gateway on the agent's model calls (C5) | No (`enableModelGateway` deploys nothing) | Optional, by hand | [docs/model-gateway.md](docs/model-gateway.md) |

## Capture points

| # | Source | Workspace table | In this demo | Holds the user? | Method 2 equivalent |
|---|---|---|---|---|---|
| C1 | Copilot Studio custom events | `AppEvents` | No: dropped (Q3). Copilot Studio can't send to the private, Entra-only Application Insights (V7), and a relaxed one was declined | Yes | None |
| C2 | APIM gateway log and trace | `ApiManagementGatewayLogs` | Yes | Yes, from the validated token | None |
| C3 | APIM LLM log | `ApiManagementGatewayLlmLog` | Yes (message logging off) | Through C2 (`CorrelationId`) | C5 |
| C4 | Foundry server-side traces | `AppDependencies`, `AppRequests` | Yes (reused) | Through the response ID | C3 |
| C5 | AI gateway on the agent's model calls | — | No (flag only; [guide](docs/model-gateway.md)) | No | — |
| C6 | Copilot Agents usage report | `AgentsUsageReport_CL` | Optional (manual) | Adoption only | C2 |

## Per-user enforcement

The policy ([apim/policies/foundry-agent.xml](apim/policies/foundry-agent.xml)) applies
`llm-token-limit` with the validated `oid` as the counter key and
`estimate-prompt-tokens="false"`, so it counts the tokens Foundry actually reports. Streaming is
rejected, because streamed calls are always estimated. The call that crosses the limit still
completes. Later calls from that user get **429** with `Retry-After` until the window resets.
Other users aren't affected.

Change the limits and reprovision:

```powershell
azd env set TOKENS_PER_MINUTE_PER_USER 5000      # default 2000
azd env set TOKEN_QUOTA_PER_USER 200000          # optional; 0 = no quota
azd env set TOKEN_QUOTA_PERIOD Daily
azd provision                                    # works while the policy is linked (runbook section 2)
```

A quota breach isn't a 429. Learn ("Limit large language model API token usage"): "When a
specified quota is exceeded, the caller receives a 403 Forbidden response status code." Checked
on the gateway in December 2026 with a 500-token hourly quota: the third call got **403** with
`Retry-After` and the body `{"statusCode": 403, "message": "Token quota is exceeded. Try again in
24 seconds."}`. `ApiManagementGatewayLogs` records `LastErrorReason = OpenAITokenQuotaExceeded`
for it (`OpenAITokenLimitExceeded` for the 429s), so `fn6b_GatewayCalls` flags it as
`IsQuotaExceeded`, separate from `IsThrottled`, and the workbook counts both. Other 403s, such as a
Foundry role denial in userPassthrough mode, aren't flagged.

In Copilot Studio, the On Error system topic tells the user they've reached their token limit
(429) or used their quota (403)
([copilot-studio/topics/on-error.yaml](copilot-studio/topics/on-error.yaml)). A connector call
that gets an HTTP error doesn't return to the "Ask Foundry" topic; Copilot Studio runs On Error.
Both branches were checked with the real gateway in December 2026:

- **429:** Copilot Studio retries three times before giving up, so one blocked message shows as
  three 429 rows (`IsThrottled`) in `fn6b_GatewayCalls`. Count blocked messages, not rows, when
  you read T3.
- **403:** Copilot Studio reports it as `ConnectorAuthorizationError`, "The connection may need to
  be reauthorized", and drops the gateway's message. The topic replaces that with the quota
  message. It isn't retried: one 403 row per message.

## Chargeback

- `fn6b_GatewayCalls` reads the user and agent from the gateway trace.
- `fn6b_GatewayTokens` reads tokens from the LLM log, or from the policy's usage trace as a
  fallback.
- `fn6b_Usage` joins the two on `CorrelationId`, and joins Foundry runs on the response ID.
- `fn6b_Chargeback` prices tokens from `ModelPricing_CL`, adds department and cost center from
  `UserDirectory_CL`, and labels every row `AttributionMethod = GatewayJwt`, `Confidence = Exact`.
- `fn6b_Reconciliation` checks gateway token counts against Foundry's traces per response.

The workbook, "Method 6B chargeback (<environment>)", has six tabs:

- **Overview:** calls, users, tokens and cost by day; 429s and quota 403s by user.
- **Per-user chargeback:** by user, cost center, agent and model.
- **Enforcement:** tokens left and 429s over time.
- **Reconciliation:** gateway vs Foundry token counts.
- **Method 2 vs 6B:** shown when the companion's `fn_Chargeback` exists.
- **Export:** cost-center level, no user IDs.

`scripts/80-export-chargeback.py` writes the same cost-center CSV and checks its totals.
Reconcile monthly against Cost Management, as in the companion.

## Phase 2: an AI gateway on the agent's model calls (C5)

This repo's APIM is the **front door**: it sees each user's call to the agent and the tokens
Foundry reports for the whole response. A second gateway position sits **behind** the agent,
on the model calls it makes. Foundry calls this "bring your own model": a model connection of
category `ApiManagement` or `ModelGateway`, and an agent whose model is
`<connection-name>/<model-name>`. That gateway (C5) can limit and meter each model call
inside tool loops, balance load across deployments and apply content safety.

It isn't built here. `enableModelGateway` is `false` by default, and provisioning with it off
creates nothing new. Even with it on, the stub deploys nothing; it points to the guide. Its
limits:

- **No user.** The caller is the Foundry project's managed identity, so per-user limits and
  chargeback stay at the front door.
- **Users only through correlation** with the agent's response in Foundry traces.
- **Prompt agents only.**
- **Unsupported features:** Foundry IQ knowledge bases, agent memory, guardrails and some
  tools (Grounding with Bing, image generation, computer use).
- **Harder networking.** Connected-model calls come from the managed Agent Service inference
  plane, which must be able to reach the gateway.

[docs/model-gateway.md](docs/model-gateway.md) has the three gateway positions, setup steps and
how C5 rows stay out of the per-user chargeback.

## Costs and teardown

**Cost drivers** (no prices in this repo):

- APIM: the companion's Developer APIM if reused (no SLA), or a Standard v2 on path C.
- VNet peering traffic.
- Copilot Studio capacity and the premium connector.
- Log Analytics ingestion for gateway and LLM logs.

Reuse avoids a second Foundry account, jump box, Bastion and workspace. The delegated VNets
are free. Deallocate the jump box between sessions.

**Teardown:** do the manual steps (unpublish the agent, remove the connector, unlink the
policy), then `./scripts/99-teardown.ps1 -WhatIf` and `./scripts/99-teardown.ps1`. It removes
only this environment's children and created resources (ledger entries, and resources tagged
with both this environment and `demo = foundry-m365-method6b`). It verifies the result and never
touches the resource group or a reused resource. The runbook's
[section 10](docs/demo-runbook.md#10-teardown-build-spec-14-anywhere-the-created-agent-step-inside-the-vnet)
shows the `-WhatIf` output.

## Known limitations, open questions and VERIFY items

**Validation results** (`python scripts/70-findings.py`, December 2026):

| Result | Items |
|---|---|
| PASS | T4, T6, T7, T8, V1, V2, V5, V9 (all 20 ledger children survived a full companion `azd provision`) |
| PARTIAL | T3 (the test group has one user), V6 (`userPassthrough` works at the gateway with a user's `https://ai.azure.com` token and group RBAC; a Copilot Studio connector token isn't tested) |
| RECORDED | T5 (gateway and Foundry counts match; a tool-using call still to check) |
| BLOCKED | T1, T2, V3, V4, V7, V10: no Power Platform environment in the subscription's tenant yet |
| N/A | V8 (path A only) |

**Second run, in a demo tenant** (December 2026; companion and this repo deployed fresh, plus a
sandbox Managed Environment with pay-as-you-go billing, the linked policy, the connector and its
OAuth settings): S1–S4 PASS; T4, T6, T7, T8, V1, V2, V3, V5 PASS. T3 NOT RUN (the probe stayed
under the per-minute limit and the tenant had no second token). V9 PARTIAL (the companion wasn't
reprovisioned there). Then the agent was built, published and used by one user from the test
pane, Teams and Microsoft 365 Copilot Chat (no Copilot licence; pay-as-you-go):

- **V10 PASS:** every call came from a delegated subnet.
- **T1 PARTIAL:** every call carried the user's validated `oid`; there's only one user.
- **T2, V4 checked by hand:** Teams and Copilot Chat each showed a **Connect to continue** card on
  first use.
- **V7 FAIL (expected, accepted):** no Copilot Studio events reached the companion's Entra-only,
  private-ingestion Application Insights, and C1 was dropped rather than relaxing it (Q3).

Plain questions only reached the gateway after the agent was switched to classic orchestration
and Conversational boosting was redirected to Ask Foundry; before that, Copilot Studio answered
them itself (runbook section 6).

V6 ran by setting `GATEWAY_AUTH_MODE=userPassthrough`, rerunning discovery and `azd provision`,
calling from the jump box, then switching back. In each mode the gateway rejected the other mode's
token with 401 (runbook section 9).

**Open questions (BUILD-SPEC 19), as answered for this demo:**

- **Q1:** `gatewayAudience`.
- **Q2:** path A, the companion's Developer APIM. Production would use Standard v2 or Premium v2.
- **Q3:** drop C1. Copilot Studio can't send to the companion's Application Insights (local auth
  and public ingestion disabled; V7 FAIL), and a dedicated one would need public, key-based
  ingestion: an exception to the demo's security posture for telemetry chargeback doesn't use. The
  gateway log (C2) already carries the validated user for every call. See the runbook's
  [section 7](docs/demo-runbook.md#7-telemetry-copilot-studio-events-c1-and-foundry-traces-c4-build-spec-78).
- **Q4:** operators and FinOps only.
- **Q5:** United States, eastus + westus.

**Limitations:**

- The enterprise policy can only be linked to a Power Platform environment in the **same
  tenant** as its Azure subscription.
- Linking it changes networking for every supported connector in that environment, so use a
  dedicated one.
- **Admin roles.** Learn's VNet support setup needs a **Managed Environment** and the **Power
  Platform administrator** role, and so does Copilot Studio billing. The Copilot Studio trial
  can't publish agents (Learn: "you can't publish the agent"), so publishing needs a licence,
  prepaid Copilot Credits or a pay-as-you-go plan. Admin consent on the connector app needs an
  Entra role such as Cloud Application Administrator. In December 2026 a second tenant was tried
  with an account that was Owner on its subscription but only Global Reader in Entra: the Azure
  side would have deployed, but none of the front-end steps could.
- `scripts/40-grant-access.ps1` is a placeholder. BUILD-SPEC assigns it no milestone.
- Data-plane steps need a runner inside the VNet. CI doesn't run them.

**VERIFY items still open** (none of them affects the gateway, chargeback or the Copilot Studio
front end as documented):

- `AppEvents` property names in `fn6b_StudioEvents`, only if you turn C1 on (it's dropped, Q3).
- Which Application Insights setting (local auth or private ingestion) blocks Copilot Studio;
  not tested because Q3 declined the dedicated resource.
- The field that joins a model-gateway (C5) row to an agent response (phase 2, not built).

Resolved in December 2026 with the real gateway in a demo tenant: both On Error branches (429 and
the quota 403, which Copilot Studio reports as `ConnectorAuthorizationError`); `mode: Invoker` is
End user credentials; `https://ai.azure.com` belongs to the first-party Azure Machine Learning
Services app (`user_impersonation`), which `scripts/05-entra-apps.ps1` now also finds by app ID;
and the Default Solution route when a new solution isn't in the agent's Solution list.

Each one is marked `VERIFY` where it's used. Resolved in December 2026 and recorded where they're
used: the `userPassthrough` token audience and scope, v2 outbound subnet delegation and size,
Power Platform delegated subnet sizing, how data policies classify custom connectors, the
`largeLanguageModel` diagnostic setting, the quota 403 (body and `LastErrorReason`), agent-list
paging, and paths B and C (a throwaway Standard v2 deployment of `modules/apim-new.bicep` with the
private endpoint module took `virtualNetworkType: External` plus the subnet and the
`publicNetworkAccess` PATCH, and the resource provider accepted `PremiumV2` on 2024-05-01).

## License

[MIT](LICENSE)

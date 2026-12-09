# Demo runbook

The operator's steps for BUILD-SPEC section 12, milestone by milestone, with what each step
changes and where it must run. Steps marked **inside the VNet** run on the jump box (or over
VPN or ExpressRoute); everything else runs anywhere. The README's automated-vs-manual table
summarizes the same steps. To have GitHub Copilot run these steps with you, type `/build-demo`
in chat (README, "Build it with GitHub Copilot"). To present the finished demo, see
[how-to-demo.md](how-to-demo.md).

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
| One `/27` subnet per VNet, delegated to `Microsoft.PowerPlatform/enterprisePolicies` | Fits one sandbox or developer environment. Learn plans 25–30 IPs per production environment plus 5 reserved, so set `PP_SUBNET_PREFIX_LENGTH=26` before the first provision for production; changing the range after delegation needs Microsoft Support |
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
`APIM_PRIVATE_IP` and TCP 443 connects in both regions. It writes the result to
`out/v3-diagnose.json`, which `70-findings.py` reads for V3. The first call after linking can
return 503 ("Container Allocation Successful ... Please re-try") while the delegated container
starts; rerun after a minute.

**The module (checked December 2026).**

- `Microsoft.PowerPlatform.EnterprisePolicies` 0.21.0 is listed on the PowerShell Gallery, but its
  package download returned 404 from both `Install-Module` and `Install-PSResource`. The same
  version is a Microsoft-signed zip on the project's GitHub release
  (`github.com/microsoft/PowerPlatform-EnterprisePolicies/releases/tag/0.21.0`); extract it to
  `<user modules>/Microsoft.PowerPlatform.EnterprisePolicies/0.21.0`.
- On import it requires these exact Az PowerShell module versions and prompts to install them, so
  install them first: Az.Accounts 5.3.0, Az.Resources 8.1.1, Az.KeyVault 6.4.0, Az.Network 7.22.0.
- It signs in with the Az PowerShell context (`Connect-AzAccount -Tenant <tenant>`), not the Azure
  CLI.
- `Get-EnvironmentRegion` returns the environment's Azure region (for example `westus`), not its
  Power Platform region. `-Link` compares it with `PP_REGION1` and `PP_REGION2`.

**Result in a demo tenant (December 2026).** In a tenant with a Power Platform admin, `-Link`
linked the policy to a new sandbox Managed Environment, and `-Diagnose` passed from both delegated
subnets (containers in the `ppVnet1Prefix` and `ppVnet2Prefix` ranges): V3 PASS.

**Unlinking** (before teardown): `./scripts/15-enterprise-policy.ps1 -Unlink`, same warning and
confirmation. The delegated subnets can't be deleted while the policy is linked.

**Reprovisioning while linked.** Power Platform rejects any update to a linked policy:
`azd provision` failed with `EnterprisePolicyUpdateNotAllowed` ("Please unlink these environments
... to perform update") in December 2026, even with nothing to change. So `-Link` sets
`ENTERPRISE_POLICY_LINKED=true` in azd (discovery sets it from the ledger too) and
`main.bicepparam` then leaves the policy out of the deployment; `-Unlink` sets it back to `false`.
With that, changing the token limits and rerunning `azd provision` worked with the policy linked.
To change the policy itself (for example its subnets), unlink, provision, then link again. If the
admin linked in the admin center, run `-Link` once anyway: it sees the existing link, records it
and sets the flag without changing anything.

## 3. Private APIM (BUILD-SPEC 7.4)

Discovery picks the path and writes `APIM_PATH`:

| Path | When | What M3 does |
|---|---|---|
| A | An internal-mode APIM was found (the companion's M12 APIM) | Nothing in Azure. It's already private |
| B | A v2 APIM with outbound VNet integration was found | `azd provision` creates the gateway VNet (here) and an inbound private endpoint; then `10-apim-private.ps1` |
| C | No APIM was found (`APIM_PUBLISHER_EMAIL` required) | `azd provision` creates the gateway VNet, a Standard v2 APIM with outbound integration, peering with the Foundry VNet, Foundry DNS zone links and the private endpoint; then `10-apim-private.ps1` |

Classic tiers can only be path A: Learn doesn't support an inbound private endpoint on a classic
instance injected into a VNet, and outside a VNet a classic gateway can't reach the private
Foundry endpoint.

Paths B and C, after `azd provision`:

```powershell
./scripts/10-apim-private.ps1 -WhatIf     # consumer check only: APIs, products, subscriptions, 30 days of callers
./scripts/10-apim-private.ps1             # type the APIM name; path B records the before value in the ledger
```

### Smoke tests S1 and S2

**S2, outside the VNet** (a laptop off VPN). Pass: the host doesn't resolve publicly, TCP 443
doesn't connect, or HTTPS answers 403.

```powershell
python scripts/25-smoke-gateway.py --tests S2
```

**S1, on the jump box.** Connect as in the companion's runbook (Azure portal: the VM in
`JUMPBOX_VM_NAME` > **Connect > Bastion**, SSH private key). The script needs only Python, so
no azd sign-in is needed on the jump box:

```bash
git clone https://github.com/<owner>/foundry-m365-method6b-apim-chargeback.git && cd foundry-m365-method6b-apim-chargeback
python3 scripts/25-smoke-gateway.py --tests S1 --host <APIM_GATEWAY_HOST> --expected <APIM_PRIVATE_IP>
```

Get both values on your laptop with `azd env get-value APIM_GATEWAY_HOST` and
`azd env get-value APIM_PRIVATE_IP` (an IP for path A, the private endpoint subnet for paths B
and C). Pass: the host resolves only to that private address.

**S1 from the delegated subnets** needs the enterprise policy linked:
`./scripts/15-enterprise-policy.ps1 -Diagnose` (section 2).

## 4. Identity and RBAC (BUILD-SPEC 7.7, 7.9) (anywhere)

`GATEWAY_AUTH_MODE` is `gatewayAudience` (default) or `userPassthrough`. Add the operators who
run smoke tests and read chargeback data, then create the Entra apps:

```powershell
azd env set OPERATOR_PRINCIPAL_IDS '["<operator object ID>"]'
./scripts/05-entra-apps.ps1 -WhatIf
./scripts/05-entra-apps.ps1
```

The script needs an Entra role that can create apps and app role assignments (for example
Application Administrator). It creates or updates:

- `<prefix>-6b-gateway`: Application ID URI `api://<appId>`, v2 access tokens, scope
  `Agent.Invoke`, **assignment required**, with the test user group and the operators assigned.
  Azure CLI is preauthorized for `Agent.Invoke`, so assigned operators can get a token for smoke
  tests. Assigning a group needs Microsoft Entra ID P1 or P2; without it the script warns and
  you assign test users individually.
- `<prefix>-6b-connector`: a delegated permission to `Agent.Invoke`, and the connector's redirect
  URI once `CONNECTOR_REDIRECT_URI` is set (after M6). No secret.

It writes `ENTRA_GATEWAY_APP_ID`, `ENTRA_GATEWAY_AUDIENCE` (the app ID: v2 access tokens carry it in
`aud`, not the `api://` URI), `ENTRA_GATEWAY_SCOPE`, `ENTRA_CONNECTOR_APP_ID` and `AZURE_TENANT_ID` to azd, and records the apps and assignments in the
ledger.

**Manual (a tenant admin):** grant admin consent on the connector app (Entra admin center > App
registrations > `<prefix>-6b-connector` > API permissions > Grant admin consent). The client
secret is created in M6 and pasted only into the custom connector.

Then rerun discovery and provision (with the operator's go-ahead). `modules/rbac.bicep` grants
only what's missing:

```powershell
./scripts/01-discover.ps1 -SkipAgents
azd provision
```

| Principal | Role | Scope | When |
|---|---|---|---|
| APIM's managed identity | Foundry Agent Consumer | Foundry project | `gatewayAudience` |
| APIM's managed identity | Monitoring Metrics Publisher | Application Insights | Always (skipped if the companion granted it) |
| Test user group | Foundry Agent Consumer | Foundry project | `userPassthrough` (skipped if the companion granted it) |
| `OPERATOR_PRINCIPAL_IDS` | Log Analytics Reader | Workspace | Always (skipped if already granted) |

**Check (done when for M4):**

```powershell
az account get-access-token --scope "$(azd env get-value ENTRA_GATEWAY_SCOPE)" --query expiresOn -o tsv
az role assignment list --assignee "$(azd env get-value APIM_PRINCIPAL_ID)" --scope "$(azd env get-value FOUNDRY_PROJECT_ID)" --query "[].roleDefinitionName" -o tsv
```

Pass: a token is returned (an operator who isn't assigned gets AADSTS50105) and the role list
includes Foundry Agent Consumer.

## 5. Foundry agent API and policies (BUILD-SPEC 7.5, 7.6)

**Agent (inside the VNet).** `20-ensure-agent.py` reuses `TARGET_AGENT_NAME` (or the project's
only prompt agent) and creates a prompt agent on a reused model deployment only when there's
none. It refuses a hosted agent. A created agent carries `createdBy =
foundry-m365-method6b:<environment>`, the only agent teardown will delete. Then set the values
it prints on the laptop:

```bash
python3 scripts/20-ensure-agent.py --endpoint <FOUNDRY_PROJECT_ENDPOINT> --environment <azd environment> [--agent <name>]
azd env set TARGET_AGENT_NAME <name>          # on the laptop, as the script prints
azd env set TARGET_AGENT_CREATED <true|false>
```

**Provision (anywhere, with the operator's go-ahead).** Rerun discovery, then `azd provision`.
The API is deployed once `TARGET_AGENT_NAME` and `ENTRA_GATEWAY_AUDIENCE` are set. On a reused
APIM it adds only children, all recorded in the ledger:

| Added | Notes |
|---|---|
| API `foundry-agent` (`/foundry-agent`, no subscription key) | HTTP API from `apim/openapi/foundry-agent-responses.json`; policy `apim/policies/foundry-agent.xml` |
| Named values `foundry-agent-tenant-id`, `-audience`, `-allowed-agents`, `-tpm-per-user`, `-auth-mode` | Prefixed so they can't collide with a reused APIM's named values. No secrets |
| Backend `foundry-agent-project` | The project endpoint, through Foundry's private endpoint |
| API diagnostics `applicationinsights` and `azuremonitor` | 100% sampling, 0 body bytes, LLM logs on with no prompt or completion messages |
| Diagnostic setting `foundry-m365-method6b-<env>` | Only for categories no existing setting already sends to the workspace. With the companion's APIM: `GatewayLlmLogs` only |

Loggers and the service-level `azuremonitor` diagnostic are reused when the APIM has them, and
created only when it doesn't (discovery decides).

**Smoke tests S3 and S4 (inside the VNet).** As an operator assigned to the gateway app:

```bash
python3 scripts/25-smoke-gateway.py --tests S1,S3,S4 --host <APIM_GATEWAY_HOST> \
    --expected <APIM_PRIVATE_IP> --agent <TARGET_AGENT_NAME> --scope <ENTRA_GATEWAY_SCOPE>
```

Pass: S3 returns 200 with a response id (and prints the `llm-token-limit` headers); S4 returns
401 with no token, 401 with a token for Azure Resource Manager and 404 for an agent that isn't
allowed. The scripts get tokens from `az login` (or `DefaultAzureCredential`). If you can't sign in
on the jump box (for example a tenant policy blocks device code sign-in), pass short-lived tokens
in `FOUNDRY_ACCESS_TOKEN`, `GATEWAY_ACCESS_TOKEN` and `OTHER_AUDIENCE_ACCESS_TOKEN` instead, for
example as protected parameters of a managed run command. Never put them in a file or a log.

**Check the logs (anywhere, within 15 minutes).**

```kusto
ApiManagementGatewayLogs
| where ApiId == "foundry-agent"
| project TimeGenerated, ResponseCode, CorrelationId, TraceRecords
```

The `gateway-call` trace carries `userOid` (from the validated token) and `agentName`; the
`gateway-usage` trace carries `responseId`, `model`, `inputTokens` and `outputTokens`.
`ApiManagementGatewayLlmLog` has `PromptTokens` and `CompletionTokens` for the same
`CorrelationId`.

**What M5 found (V1).** APIM has no ARM "language model API" type for an agent endpoint (the
OpenAI-compatible import is a portal flow for chat completions), so `foundry-agent` is an HTTP API.
On it, against the companion's Developer tier APIM:

- `llm-token-limit` counts actual usage from the Responses `usage` section: the headers showed
  364 tokens consumed per call and the remaining allowance falling per `userOid`.
- `ApiManagementGatewayLlmLog` gets a row per call with the model and token counts, joined to the
  gateway log on `CorrelationId`, and no message text. Rejected calls (401, 404) also get a row
  with zero tokens; the KQL in M8 filters them out.
- The outbound `gateway-usage` trace is kept as a second source and carries the response id
  that links to Foundry traces (C4). Whether the counts cover an agent's tool loops is V2 (T5).

## 6. Copilot Studio agent and connector (BUILD-SPEC 8)

Prerequisites: a Managed Environment with Dataverse in the United States region, linked to the
enterprise policy (section 2: without the link the connector can't reach the private APIM), the
pac CLI (`dotnet tool install --global Microsoft.PowerApps.CLI.Tool --version 1.48.2`; 2.x needs
the .NET 10 SDK) and a pac sign-in:

```powershell
azd env set POWER_PLATFORM_ENVIRONMENT_ID <environment ID>
pac auth create --environment <environment ID>
```

**Tenant requirement.** The environment must be in the same Microsoft Entra tenant as the Azure
subscription that holds the enterprise policy (Learn: VNet support FAQ). Check with the admin API:
an environment in another tenant returns `EnvironmentNotFound`.

**Creating the environment (checked December 2026, Power Platform admin center).**

- **New environment** asks for a **Macro Region Geography** (North America means the United
  States or Canada) and the service picks the region. `pac admin create --region` failed with
  macro-region errors, so use the admin center. Afterwards read the assigned region with the admin
  API (`properties.azureRegion` and `location`). If it lands in Canada, set `POWER_PLATFORM_GEO`,
  `PP_REGION1` and `PP_REGION2` to Canada's regions before `azd provision`.
- **Make this a Managed Environment** turns on **Add a Dataverse data store** and locks it on.
- **Pay-as-you-go with Azure** needs an enabled billing policy in the same geography. The New
  environment panel lists only policies that existed when it opened, so create the policy first.
  The Power Platform API creates one (`POST https://api.powerplatform.com/licensing/billingPolicies?api-version=2024-10-01`
  with `name`, `location`, `status` and `billingInstrument` `{subscriptionId, resourceGroup}`); the
  name must be 10–64 letters or digits. It creates a `Microsoft.PowerPlatform/accounts` resource
  in that resource group. Then select the **Dataverse** and **Copilot Studio** meters on the policy
  (**Licensing > Billing plans > Edit**); a new policy has none.
- **Security group:** the test user group. The environment's creator becomes System Administrator.

**Data policy requirement.** The environment's data loss prevention (DLP) policies must allow the
custom connector. In December 2026, a Microsoft corporate developer environment's default policy
("Personal Developer - (default)") blocked creating any connection to a custom connector. The
connector itself was created, but Copilot Studio refused the connection. A Power Platform admin
has to allow it, for example by putting the connector in the policy's Business group. Learn
("Data policies for custom connectors", checked December 2026): an environment-level policy
classifies a custom connector by name on its **Connectors** page, like a prebuilt one. A
tenant-level policy classifies custom connectors by host URL instead: **Data policies > (policy)
> Custom connectors > Add connector pattern**, for example `https://<APIM_GATEWAY_HOST>/*` as
**Business**, ordered above the closing `*` rule. A custom connector that no rule matches goes to
the policy's default group, which is **Non-Business** unless an admin chose another.

**Automated** (anywhere):

```powershell
./scripts/30-build-connector.ps1            # renders out/connector/ and validates it (read-only)
./scripts/30-build-connector.ps1 -Deploy    # creates or updates the connector in the solution
./scripts/35-import-solution.ps1 -Export    # after building the agent: export and unpack into the repo
./scripts/35-import-solution.ps1            # later: pack and import the solution (idempotent)
```

**No Azure yet?** `30-build-connector.ps1 -Mock -Deploy -PowerPlatformEnvironmentId <id>` deploys a
test-only stand-in, **Foundry Gateway 6B Mock**: the same action, no sign-in, and custom code that
answers like the gateway (429 for `#throttle`). Use it to build the agent and topic in any
environment whose data policy allows custom connectors
([copilot-studio/README.md](../copilot-studio/README.md#try-it-with-the-mock-no-azure)). Checked
in December 2026:

- The script created the solution (pac solution init, pack and import) and the mock connector.
- A second run updated it in place.
- The custom code compiled in Power Platform.

Two pac rules it surfaced now apply to both connectors: the title must be at most 30 characters
and use only letters, digits, spaces, `-` or `_`.

In a demo tenant with a Copilot Studio trial, the whole mock path then worked (December 2026):
the connector node, the multi-turn response ID, and the 429, which Copilot Studio routes to the
**On Error** system topic (`ConnectorRequestFailure`, message "...returned an HTTP error with code
429...") rather than back to the topic. `copilot-studio/topics/on-error.yaml` turns that into the
token-limit message. `35-import-solution.ps1 -Mock -Export` wrote the result to
`copilot-studio/solution-mock/`. Without the trial, the agent couldn't add the connector: its
**Add a tool** panel offered only flows. The Copilot Studio included with Microsoft 365 Copilot
doesn't allow custom connectors.

**Manual**, in this order (details in [copilot-studio/README.md](../copilot-studio/README.md)):

1. Run `30-build-connector.ps1 -Deploy`. It creates the solution `Method6BChargeback` (or `PP_SOLUTION_NAME`) if it's missing.
2. Create a client secret on `<prefix>-6b-connector` (Entra admin center > App registrations >
   Certificates & secrets) and paste it into the connector's **Security** tab. Never save it to a
   file, the repo or azd. When the portal isn't an option, Learn's `paconn` CLI sets it with the
   connector update (`paconn update ... --secret <secret>`); a command-line argument can show in
   process listings, so prefer the portal. Either way, check that the connector's **Tenant ID** is
   your tenant: the portal's edit form showed `common` while the stored connector had the tenant
   (December 2026).
3. Copy the connector's **Redirect URL**, `azd env set CONNECTOR_REDIRECT_URI <URL>`, rerun
   `./scripts/05-entra-apps.ps1`.
4. A tenant admin grants admin consent on `<prefix>-6b-connector` (section 4).
5. Build the agent (classic orchestration), the **Ask Foundry** topic, the **On Error**
   token-limit branch (`copilot-studio/topics/on-error.yaml`) and the **Conversational boosting**
   redirect (`copilot-studio/topics/conversational-boosting.yaml`) in Copilot Studio (first time
   only), with **Log conversation details** and **Log sensitive Activity properties** off.
6. Publish to Teams and Microsoft 365 Copilot, share with the test user group (**Availability
   options > Show to my teammates and shared users**); a Teams admin approves the app if your
   tenant requires it.
7. A test user chats in Teams and selects **Allow** on the **Connect to continue** card (first use).

**Check (done when for M6):** the user gets the Foundry agent's answer in Teams, and the call shows
up with that user's object ID:

```kusto
fn6b_GatewayCalls(ago(1h), now())
| project TimeGenerated, UserOid, AgentName, ResponseCode, ResponseId, CallerIpAddress
```

`CallerIpAddress` should be an address in a delegated subnet (`10.251.0.0/27` or `10.252.0.0/27`),
which shows the call came through Power Platform virtual network support (V10).

**Result in a demo tenant (December 2026), one user (the tenant admin):**

- **Test pane, Teams and Microsoft 365 Copilot Chat** all answered through the gateway. Each call
  came from `10.252.0.4` or `10.252.0.5` (the westus delegated subnet) with the validated user's
  object ID (V10 PASS, T1 PARTIAL). Copilot Chat worked without a Microsoft 365 Copilot licence,
  billed to the environment's pay-as-you-go plan (T2 partial).
- Follow-up questions kept context in Teams (`previous_response_id`).
- **Sign-in UX (V4):** Teams and Copilot Chat each showed a **Connect to continue** card on first
  use; **Allow** was enough because the user already had a connection from the test pane.
- **Orchestration matters.** Before the agent was switched to classic orchestration and the
  Conversational boosting redirect was added, plain questions in Teams and Copilot Chat were
  answered from the model's general knowledge and never reached the gateway: no throttling and no
  chargeback for those answers. Check `fn6b_GatewayCalls` after every channel test.
- The first connector call after linking the environment returned HTTP 503 from Power Platform
  and never reached APIM; the retry worked.
- The agent's Teams link said "This app cannot be found" until the agent was shared with
  **Show to my teammates and shared users**.

`System.User.Id` in Copilot Studio is the token's `sub` claim, not the Entra object ID, so
Copilot Studio events (C1) join gateway calls on the response ID, which both record.

## 7. Telemetry: Copilot Studio events (C1) and Foundry traces (C4) (BUILD-SPEC 7.8)

**C4 (done, anywhere).** Foundry's server-side traces are on from the companion repo. Every gateway
call's response ID has its Foundry span, read through the companion's `fn_FoundrySpans()`
(read-only; it labels these spans `C3` in the companion's own numbering):

```kusto
fn6b_GatewayCalls(ago(1d), now())
| where isnotempty(ResponseId)
| join kind=leftouter (fn_FoundrySpans() | summarize InTok = sum(InputTokens), OutTok = sum(OutputTokens), Models = make_set(Model) by ResponseId) on ResponseId
```

Checked in December 2026 for five calls to `demo-prompt-agent`: one span each, model
`gpt-4.1-2025-04-14`, and the same token counts as the gateway (361 in, 3 out). That's the first
V2 data point; agents that call tools are tested in T5.

**C1 (V7 FAIL against the companion's Application Insights).** In a demo tenant (December 2026)
the agent was connected (**Settings > Advanced > Application Insights**) to the companion's
Application Insights, which has local auth disabled and public ingestion disabled. Four Ask Foundry
calls after the setting was saved and published, from the test pane, Teams and Copilot Chat,
reached the gateway, but no `foundry.call.*` event (or any other Copilot Studio telemetry) reached
`AppEvents` within 15 minutes. Copilot Studio sends with a connection string from the Microsoft
service, so the likely cause is that this Application Insights accepts neither. Which of the two
settings blocks it wasn't tested: that needs the dedicated resource Q3 declined.

**Decision (Q3, December 2026): C1 is dropped; no dedicated Application Insights.** BUILD-SPEC
7.8 step 2 would create an `appi-<prefix>-studio` with public ingestion and/or local auth enabled,
the only place the repo would relax "no public access, Entra auth only". The operator declined it
because:

- Chargeback doesn't need C1. Every gateway call (C2) carries the user's object ID from the token
  APIM validated, and C3 and C4 add tokens and model per response ID. C1 only adds Copilot
  Studio's side of the conversation (its `System.User.Id` is the `sub` claim, not the object ID),
  so it would join on the response ID and add no attribution.
- An Application Insights that accepts public, key-based ingestion is an exception to the
  demo's security posture, for telemetry the demo doesn't use.

So V7 stays FAIL in `out/findings.md`. That's the expected result, not a defect. `fn6b_StudioEvents`
and the workbook stay empty. The topic's **Log custom event** nodes are harmless and can stay; to
remove the setting, clear the agent's **Application Insights** connection string. To revisit, follow
BUILD-SPEC 7.8 step 2 and record the exception in `docs/reuse-and-ownership.md`.

## 8. KQL functions (BUILD-SPEC 10)

`azd provision` saves every function in `kql/functions.json` in the reused workspace as `fn6b_*`
(never touching the companion's `fn_*`). Each one has a `datatable()` fixture test in `tests/kql/`
that runs against fixtures only, with the repo's copy of the functions inlined:

```powershell
python tests/kql/run_kql_tests.py            # fixture tests (Log Analytics Reader on the workspace)
python tests/kql/run_kql_tests.py --smoke    # call each deployed function over the last 7 days
```

| Function | Returns |
|---|---|
| `fn6b_GatewayCalls` | One row per foundry-agent call: user (from the validated token), agent, response ID, status, caller IP |
| `fn6b_GatewayTokens` | Tokens per call from `ApiManagementGatewayLlmLog`, else the policy's usage trace |
| `fn6b_StudioEvents` | Copilot Studio `foundry.call.*` events, test canvas excluded (empty: C1 is dropped, Q3) |
| `fn6b_AgentRuns` | Foundry model calls and per-model tokens per response ID (the companion's `fn_FoundrySpans()`) |
| `fn6b_Usage` | Calls joined to tokens (`CorrelationId`) and Foundry runs (`ResponseId`) |
| `fn6b_Chargeback` | Cost by day, user, cost center, agent and model, with `AttributionMethod` and `Confidence` |
| `fn6b_Reconciliation` | Gateway vs Foundry token counts per response (V2): `Match`, `Differs`, `NoFoundrySpan` |

```kusto
fn6b_Chargeback(ago(7d), now())
```

Checked in December 2026 on the M5 smoke traffic: one row per day, user and model, priced from the
companion's `ModelPricing_CL`, `GatewayJwt` / `Exact`, cost center `unassigned` because
`UserDirectory_CL` is empty (the companion's script 50 loads it). All five calls reconciled as
`Match`.

## 9. Workbook, probes, findings and export (BUILD-SPEC 11, 12.4, 17)

**Workbook.** `azd provision` deploys `workbooks/method6b-chargeback.workbook.json` as a new shared
workbook, "Method 6B chargeback (<environment>)", on the reused workspace (`WORKBOOK_ID`). It never
edits the companion's workbook. Tabs: Overview, Per-user chargeback, Enforcement (429s and the
tokens left when each call was admitted), Reconciliation, Method 2 vs 6B (shown only when
discovery finds the companion's `fn_Chargeback`) and Export. Check every
workbook query against the workspace with:

```powershell
python tests/kql/run_kql_tests.py --workbook
```

**Probes (inside the VNet).** `scripts/60-probe.py` sends gateway calls as one or more users and
records only user object IDs, status codes, response IDs and timings (no tokens, prompts or
replies):

- T3 throttling: calls the first user until APIM returns 429 (`--throttle-calls`, default 12),
  then checks the other users still get through.
- T6 multi-turn: a follow-up call with `previous_response_id` must recall a neutral fact from the
  first call.
- T8 sampling: the exact call log, so the findings script can check every call reached the logs.

```bash
python3 scripts/60-probe.py --host <APIM_GATEWAY_HOST> --agent <TARGET_AGENT_NAME> \
  --scope <ENTRA_GATEWAY_SCOPE> --out out/probe-results.json
```

The first user's token comes from `DefaultAzureCredential` or `GATEWAY_ACCESS_TOKEN`; more users
come from `GATEWAY_ACCESS_TOKEN_2`, `_3` and so on. Copy `out/probe-results.json` back to the
laptop. Wait about 60 seconds between runs so the per-user token window resets.

**Findings (anywhere).** After about 15 minutes of ingestion:

```powershell
python scripts/70-findings.py --probe out/probe-results.json
```

It also reads `out/v3-diagnose.json` from `15-enterprise-policy.ps1 -Diagnose` when it was written
for the same azd environment (`--diagnose <file>` to choose another). If user 1 never reaches the
per-user limit (short replies stay under it), T3 is `NOT RUN` with that reason: rerun the probe
with a higher `--throttle-calls`, or lower `TOKENS_PER_MINUTE_PER_USER` and reprovision.

It writes `out/findings.md` and `out/findings.json` with a result for every T and V item
(BUILD-SPEC 12.4, 17): `PASS`, `FAIL`, `PARTIAL`, `RECORDED` (a measurement with no pass mark, such as T5),
`BLOCKED` (a prerequisite is missing, such as the Copilot Studio agent), `NOT RUN` or `N/A`, each
with its evidence.

**Export (anywhere).** `python scripts/80-export-chargeback.py --month 2026-12` writes
`out/chargeback-costcenter-<month>.csv` per cost center, department, agent and model, with no user
IDs, and exits 1 if the totals don't match `fn6b_Chargeback`.

Checked in December 2026: the workbook showed per-user cost and the probe's 429s. User 1 got a 429
with `Retry-After` once its allowance ran out, and multi-turn recall passed. T3 was only partly
checked because there was one test user.

**V6, `userPassthrough` (optional).** Run it from a `gatewayAudience` deployment, then switch back:

```powershell
azd env set GATEWAY_AUTH_MODE userPassthrough
./scripts/01-discover.ps1 -SkipAgents     # grants the test group Foundry Agent Consumer if needed
azd provision
# jump box: S3, S4 and the probe with --scope https://ai.azure.com/.default
azd env set GATEWAY_AUTH_MODE gatewayAudience
./scripts/01-discover.ps1 -SkipAgents
azd provision
# jump box: S3, S4 with ENTRA_GATEWAY_SCOPE again
```

Checked in December 2026:
- In `userPassthrough` mode, S3 returned 200 with the operator's `https://ai.azure.com` token
  (Foundry Agent Consumer came from the test group, which the companion had already granted).
- S4 returned 401 for no token, for an Azure Resource Manager token and for a gateway-app token.
- The probe's multi-turn check passed, and the per-user 429 still fired, keyed on the `oid`.
- Back in `gatewayAudience` mode, S1, S3 and S4 passed and an `https://ai.azure.com` token got 401.
- The findings report records V6 as PARTIAL from the gateway logs' `authMode`. A Copilot Studio
  connector token isn't tested.

**V9, companion re-provision.** Run the companion's `azd provision` (add `--no-state` if azd
reports no changes) after this repo's, then rerun the findings: V9 is PASS when the companion's
last successful provision is later than this repo's and every ledger child still exists. Checked
in December 2026 against a full companion provision, with no change to this repo's peerings, DNS
links, API, policy, named values, backend, loggers or diagnostics. APIM added a named value for
the companion's logger. The companion run first stopped on its jump box: the OS disk had been
changed to `Standard_LRS`, and a VM can't change its disk type through `azd provision`. Setting the
disk back to the template's `StandardSSD_LRS` while the VM was deallocated fixed it.

## 10. Teardown (BUILD-SPEC 14) (anywhere; the created-agent step inside the VNet)

Tear down **this repo first**, then the companion. First the manual steps: unpublish or delete
the Copilot Studio agent, remove the custom connector and its connections, and have a Power
Platform admin unlink the policy with `./scripts/15-enterprise-policy.ps1 -Unlink`. Then:

```powershell
./scripts/99-teardown.ps1 -WhatIf      # the plan; changes nothing
./scripts/99-teardown.ps1              # type the environment name to confirm
```

Options: `-Force` (no prompts), `-KeepEntraApps`, `-RestoreApimPublicAccess` (path B),
`-TimeoutMinutes`. The rules are in [reuse-and-ownership.md](reuse-and-ownership.md#teardown-scripts99-teardownps1).

`-WhatIf` on this demo in December 2026 (path A; names replaced with placeholders):

```text
Teardown of azd environment <env> (resource group <resource-group> is never deleted).

Manual steps first (BUILD-SPEC 14 step 1):
  1. Unpublish or delete the Copilot Studio agent (Teams and Microsoft 365 Copilot channels).
  2. Remove the custom connector and its connections from the Power Platform environment.
  3. A Power Platform admin unlinks the enterprise policy: ./scripts/15-enterprise-policy.ps1 -Unlink
     (subnets can't be deleted while linked; expect up to 30 minutes of instability).

Children to remove from reused resources, in this order (20)
  [roleAssignment] Foundry Agent Consumer on <foundry-account>/<foundry-project>
  [diagnosticSetting] foundry-m365-method6b-<env>
  [apimApi] <apim>/foundry-agent
  [apimBackend] <apim>/foundry-agent-project
  [apimNamedValue] <apim>/foundry-agent-auth-mode
  [apimNamedValue] <apim>/foundry-agent-tpm-per-user
  [apimNamedValue] <apim>/foundry-agent-allowed-agents
  [apimNamedValue] <apim>/foundry-agent-audience
  [apimNamedValue] <apim>/foundry-agent-tenant-id
  [savedSearch] <workspace>/fn6b_Reconciliation
  [savedSearch] <workspace>/fn6b_Chargeback
  [savedSearch] <workspace>/fn6b_Usage
  [savedSearch] <workspace>/fn6b_AgentRuns
  [savedSearch] <workspace>/fn6b_StudioEvents
  [savedSearch] <workspace>/fn6b_GatewayTokens
  [savedSearch] <workspace>/fn6b_GatewayCalls
  [privateDnsZoneLink] <apim>.azure-api.net/link-vnet-fm6b-pp2-westus-<token>
  [privateDnsZoneLink] <apim>.azure-api.net/link-vnet-fm6b-pp1-eastus-<token>
  [vnetPeering] <jumpbox-vnet>/to-vnet-fm6b-pp2-westus-<token>
  [vnetPeering] <jumpbox-vnet>/to-vnet-fm6b-pp1-eastus-<token>

Created resources to delete, in this order (6)
  [microsoft.insights/workbooks] <workbook-guid>
  [microsoft.powerplatform/enterprisepolicies] ep-fm6b-6b-<token>
  [microsoft.network/virtualnetworks] vnet-fm6b-pp1-eastus-<token>
  [microsoft.network/virtualnetworks] vnet-fm6b-pp2-westus-<token>
  [microsoft.network/networksecuritygroups] nsg-fm6b-pp1-eastus-<token>
  [microsoft.network/networksecuritygroups] nsg-fm6b-pp2-westus-<token>

Entra app registrations to delete (their 2 app role assignments go with them) (2)
  fm6b-6b-gateway (app ID <app-id>)
  fm6b-6b-connector (app ID <app-id>)

Held back (0)
  (none)

Local files with user IDs to delete (1)
  out\probe-results.json

Left alone (reused or not owned; never deleted) (23)
  Resource group: <resource-group> (not owned)
  Foundry account: <foundry-account> (reused)
  Foundry project: <foundry-project> (reused)
  Foundry agent: demo-prompt-agent (reused)
  Model deployments: gpt-4.1,gpt-6.2-sol (reused)
  Foundry VNet and pe-subnet: <foundry-vnet> (reused)
  Private DNS zone privatelink.services.ai.azure.com: privatelink.services.ai.azure.com (reused)
  Private DNS zone privatelink.cognitiveservices.azure.com: privatelink.cognitiveservices.azure.com (reused)
  Private DNS zone privatelink.openai.azure.com: privatelink.openai.azure.com (reused)
  Jump box, Bastion and jump box VNet: <jumpbox> (reused)
  Log Analytics workspace: <workspace> (reused)
  Application Insights: <app-insights> (reused)
  Azure Monitor private link scope: <private-link-scope> (reused)
  API Management: <apim> (reused)
  Gateway VNet (APIM): <jumpbox-vnet> (reused)
  APIM private DNS zone: <apim>.azure-api.net (reused)
  Reference table ModelPricing_CL: ModelPricing_CL (reused)
  Reference table UserDirectory_CL: UserDirectory_CL (reused)
  Reference table AgentsUsageReport_CL: AgentsUsageReport_CL (reused)
  Companion KQL functions (fn_*): 10 functions (reused)
  Test user group: <group-object-id> (not owned)
  Role: APIM identity -> Monitoring Metrics Publisher (App Insights) (not owned)
  Role: operators -> Log Analytics Reader (workspace) (not owned)

What if: nothing was changed. Run without -WhatIf to tear down.
```

Log Analytics Reader for the operators and Monitoring Metrics Publisher for APIM's identity
already existed (the companion granted them), so they're listed as not owned and left alone. The policy wasn't
linked to a Power Platform environment, so nothing was held back.

## 11. Phase 2: AI gateway on the agent's model calls (optional, BUILD-SPEC 7.10)

Nothing to run. `enableModelGateway` stays `false`, and provisioning with it off creates
nothing new. Checked with `azd provision --preview` in December 2026: no creates, and the same
two VNet "Modify" lines (`privateEndpointVNetPolicies` and the peering list, what-if noise on
the delegated VNets) as before M11. Setting it to `true` still deploys nothing; the
`MODEL_GATEWAY_STATUS` output points to [model-gateway.md](model-gateway.md), which covers the
manual setup and its limits.

# Build spec: Foundry agents in Microsoft 365 Copilot and Teams through Copilot Studio and a private APIM (Method 6B), with per-user enforcement and chargeback

| | |
|---|---|
| **Purpose** | Give GitHub Copilot in VS Code everything it needs to build a demo repo as Infrastructure as Code. The repo shows Method 6B: users in Microsoft 365 Copilot and Teams talk to a Copilot Studio agent, which calls a **private** Foundry agent through a **private APIM** over Power Platform virtual network support. APIM validates each user's token, enforces per-user token limits, and logs user-level usage for showback and chargeback. No part of the path is reachable from the public internet. |
| **Audience** | The builder (platform engineer), GitHub Copilot (agent mode), and the organization's platform, Power Platform and FinOps teams (demo viewers) |
| **Companion repo** | [jamesbas/foundry-m365-chargeback](https://github.com/jamesbas/foundry-m365-chargeback) (Method 2: REST API publishing with no APIM in front of the agent). This repo is its **sibling**. It discovers the Azure resources the companion repo created and reuses them, and creates only what's missing (Section 4). |
| **Companion document** | *Publishing Microsoft Foundry agents to Microsoft 365 Copilot and Teams: options for a private Foundry deployment*, sections "Method 6" and "Method 6B: private APIM for observability and chargeback". A public summary of all the methods is the companion repo's [why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md), which explains when Method 6B is the right choice |
| **Style references** | The companion repo's `docs/BUILD-SPEC.md` (structure, milestone prompts, VERIFY discipline, teardown rules) and [aionic/APIM-Demo](https://github.com/aionic/APIM-Demo) (APIM policies, workbook, smoke and teardown scripts) |
| **Suggested repo name** | `foundry-m365-method6b-apim-chargeback` |
| **Version** | 1.0 (draft). Every Azure resource the companion repo created is discovered first and reused; this repo never creates a resource group and never deletes a resource it didn't create |

---

## 0. How to use this spec with GitHub Copilot

1. Create an empty GitHub repo. Copy this file to `docs/BUILD-SPEC.md` in that repo.
2. Create `.github/copilot-instructions.md` from Appendix A. Copilot reads it on every request.
3. In VS Code, install: GitHub Copilot and Copilot Chat, GitHub Copilot for Azure, Bicep, Azure Developer CLI, Python, PowerShell, a Kusto (KQL) language extension, and the Power Platform Tools extension (it brings the `pac` CLI).
4. Build **one milestone at a time** with Copilot in agent mode (Section 16). Each milestone has a ready-to-paste prompt and a "done when" check. Review every diff before you accept it.
5. **VERIFY markers.** Anything marked **VERIFY** is a detail that wasn't confirmed in Microsoft documentation when this spec was written (an API version, a policy attribute, a Copilot Studio variable, a log column). Copilot must check it against current docs or the installed tool. If it can't confirm the detail, it leaves a `# VERIFY:` comment (or `// VERIFY:` in Bicep and KQL, `<!-- VERIFY: -->` in policy XML) and uses an obvious placeholder. It never invents a value.
6. **Reuse first.** Before any milestone creates an Azure resource, it checks whether the companion repo (or anything else in the target resource group) already has it. If it exists, use it. If it doesn't, create it. Section 4 lists every resource, how to find it and who owns it. Never create a second Foundry account, Log Analytics workspace, Application Insights or APIM when a usable one exists.
7. Where to run commands:
   - **Anywhere** (laptop or CI): discovery against Azure Resource Manager and Resource Graph, `azd provision`, Bicep, Entra app registration, Log Analytics queries, and `pac` CLI commands against the Power Platform environment (Power Platform admin APIs are public).
   - **From inside the network only** (the companion's jump box, VPN or ExpressRoute): anything that calls the Foundry project endpoint (listing and creating agents) and anything that calls the APIM gateway directly (gateway smoke tests), because both are private. Reuse the companion's jump box: its VNet is already peered with the Foundry VNet.
   - **Admin portals (manual):** linking the enterprise policy to the Power Platform environment (Power Platform admin), publishing the Copilot Studio agent to Teams and Microsoft 365 Copilot, and approving it in the Microsoft 365 admin center.
8. **Deployment target.** The demo deploys into an **existing resource group**, by default the same one the companion repo uses (Section 6.1). `infra/main.bicep` is resource-group scoped. No file in the repo contains a subscription ID, resource group name or tenant ID. Teardown never deletes the resource group, and never deletes or reverts a reused resource without explicit confirmation (Section 14).
9. **Optional Phase 2.** An AI gateway on the Foundry agent's own model calls (C5) is off by default (`enableModelGateway = false`) and isn't needed for the core demo (M0–M10).

---

## 1. What the demo proves

### Why this demo exists

Microsoft 365 Copilot and Teams can only call agent endpoints that are routable over the public internet, so a Foundry project with public network access disabled can't publish from the portal. Method 2 (the companion repo) solves that with Foundry's own REST publishing path, but it leaves no place for a gateway **in front of the agent**. Per-user *tracking* works without one; per-user *enforcement* (token quotas and throttling) and a *gateway-verified* user identity don't. Method 6B keeps the whole path private and puts APIM back in front of the agent: Copilot Studio is the Microsoft 365 front end, Power Platform virtual network support carries its connector calls into a delegated subnet, and a private APIM validates the user's token, applies a per-user token limit and logs usage before it forwards the call to the private Foundry agent.

The trade-off is real and the demo must show it: Method 6B adds a second orchestrator (Copilot Studio) and Copilot Studio capacity costs, needs a Managed Environment and delegated subnets in **both** Azure regions of the Power Platform region, and changes the network for every connector in that environment. The companion's [why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md) has the full comparison and decision guide.

### Goals

| # | Goal | Proof in the demo |
|---|---|---|
| G1 | Nothing is publicly reachable | Foundry `publicNetworkAccess = Disabled`; APIM reachable only privately (internal VNet mode or inbound private endpoint with public access disabled); no public IP, DNAT or reverse proxy |
| G2 | Copilot Studio reaches the private APIM over Power Platform virtual network support | An enterprise policy (subnet injection) with delegated subnets in both Azure regions of the Power Platform region, linked to a Managed Environment; the connector call arrives at APIM from a delegated subnet address |
| G3 | The end user's identity is verified at the gateway | APIM `validate-jwt` accepts the user's Entra token from the custom connector and extracts the `oid` claim |
| G4 | Per-user enforcement | `llm-token-limit` with `counter-key` = the user's `oid` returns 429 to one user while other users keep working (test T3) |
| G5 | Exact per-user chargeback | Gateway logs (C2) carry the user's `oid`; LLM logs (C3) carry tokens and model; KQL joins them on `CorrelationId`, prices the tokens and labels every row `AttributionMethod = GatewayJwt`, `Confidence = Exact` |
| G6 | Reuse the companion's Azure estate | The same Foundry account, project, model deployments, agent, Log Analytics workspace, Application Insights, private DNS zones, jump box and (when present) APIM serve both demos. A discovery report lists what was reused and what was created |
| G7 | Side-by-side comparison with Method 2 | The workbook shows Method 6B rows next to the companion's Method 2 chargeback rows for the same agent and users when both demos run in the same workspace |

### Non-goals (state these in the README)

- **Replacing Method 2.** Method 2 stays the default for private projects. Method 6B is for agents that need per-user quotas or throttling, exact per-user chargeback for prompt agents, or a gateway-verified identity.
- **Native publishing from Foundry.** Users reach the Copilot Studio agent, not a Foundry-published agent. The Foundry agent isn't published to Microsoft 365 by this repo.
- **Copilot Studio's "Add Foundry agent" connected agent, or A2A** (Method 7). Out of scope; mention them in the README as alternatives to watch.
- **Option A (agent flow with "HTTP with Microsoft Entra ID (preauthorized)")**. It uses a shared identity, so it gives showback only. The README explains why the demo uses a per-user OAuth custom connector instead.
- **C5, the AI gateway on the agent's model calls** (Phase 2). Feature flag only, off by default (Section 7.10).
- **Production hardening:** multi-region APIM, customer-managed keys, private Log Analytics query access, Power Platform data loss prevention design.

---

## 2. Architecture

```mermaid
flowchart LR
  subgraph M365["Microsoft 365 tenant"]
    U["Test users"] --> CH["Teams / Microsoft 365 Copilot"]
    AUR["Copilot Agents usage report<br/>C6 (manual, adoption only)"]
  end
  subgraph PP["Power Platform (Managed Environment)"]
    CS["Copilot Studio agent<br/>C1 custom events"]
    CC["Custom connector<br/>Entra OAuth, end-user credentials"]
  end
  CH --> CS
  CS --> CC
  subgraph AZ["Azure subscription (existing resource group)"]
    subgraph PPNET["Power Platform delegated VNets (created here)"]
      DS1["Delegated subnet<br/>region 1 (for example eastus)"]
      DS2["Delegated subnet<br/>region 2 (for example westus)"]
    end
    subgraph GWNET["Gateway network (reused when present)"]
      APIM["APIM (private)<br/>validate-jwt, trace, llm-token-limit<br/>C2 gateway log, C3 LLM log"]
      JB["Jump box (reused)"]
    end
    subgraph FDY["Foundry account, PNA disabled (reused)"]
      PE["Private endpoint"]
      AG["Foundry agent (reused)<br/>Responses endpoint"]
      MD[("Model deployments (reused)")]
    end
    AI[("Application Insights (reused)")]
    LAW[("Log Analytics (reused)<br/>fn6b_* KQL functions")]
    WB["Method 6B workbook (created here)"]
    GW2["Phase 2 AI gateway (optional, C5)"]
  end
  CC -- "API call through the delegated subnet<br/>(sign-in traffic doesn't use the VNet)" --> DS1
  CC -.-> DS2
  DS1 -- "peering + private DNS" --> APIM
  DS2 -. "peering + private DNS" .-> APIM
  APIM -- "private endpoint" --> PE --> AG
  AG --> MD
  AG -. "optional" .-> GW2 -.-> MD
  CS -. "C1" .-> AI
  APIM -. "C2 / C3" .-> LAW
  AG -. "C4 server-side traces" .-> AI
  AI --> LAW
  LAW --> WB
  JB -- "smoke tests" --> APIM
```

**One turn, end to end**

```mermaid
sequenceDiagram
  autonumber
  participant U as User (Teams or M365 Copilot)
  participant S as Copilot Studio agent
  participant K as Custom connector (delegated subnet)
  participant G as Private APIM
  participant F as Foundry agent (private endpoint)
  participant M as Model
  participant T as App Insights / Log Analytics
  U->>S: Message
  S-->>T: C1 custom event (user oid, conversation ID; no text)
  S->>K: Invoke tool with the user's connection (OAuth sign-in on first use)
  K->>G: POST /foundry-agent/... with the user's Entra token (over the VNet)
  G->>G: validate-jwt, userOid = oid claim, trace, llm-token-limit (counter-key = userOid)
  G->>F: Forward (Responses API) through the Foundry private endpoint
  F->>M: Model call(s), including tool loops
  F-->>T: C4 server-side spans (response ID, tokens)
  F->>G: Response (id, usage, output)
  G-->>T: C2 gateway log (CorrelationId, userOid) + C3 LLM log (tokens, model)
  G->>K: Response
  K->>S: Output text and response ID
  S-->>T: C1 custom event (response ID)
  S->>U: Reply
```

### The request path, step by step

1. A user in Microsoft 365 Copilot or Teams talks to the Copilot Studio agent, which lives in a **Managed Environment**.
2. The agent calls a **custom connector** tool. The connector uses Microsoft Entra ID OAuth 2.0 with the **end user's credentials**. Sign-in and token traffic don't transit the linked VNet; only the API call does.
3. Power Platform runs the connector call in a **delegated subnet** in the organization's VNet (enterprise policy of kind subnet injection).
4. The call reaches APIM privately: an inbound private endpoint with public network access disabled (Standard v2 or Premium v2), or an APIM in internal VNet mode (classic tiers). The companion repo's optional M12 APIM is internal mode.
5. APIM validates the JWT, stores the user's `oid`, writes a `trace` record, applies `llm-token-limit` keyed on the `oid`, and forwards the call to the Foundry agent's Responses endpoint through Foundry's private endpoint.
6. The Foundry agent calls its models.
7. (Phase 2, optional) The agent's model calls go through an AI gateway (C5). That gateway sees the project's managed identity, not the user, so it links to users only through the response ID.

### Capture points in this demo

The numbering follows the companion document's Method 6B section. It is **not** the same as the companion repo's Method 2 numbering; Section 9.1 maps the two.

| # | Source | In the demo? | How it's built | Holds the user? |
|---|---|---|---|---|
| C1 | Copilot Studio telemetry to Application Insights (`AppEvents`) | **Yes** | Agent setting (Application Insights connection string) plus a "Log custom event" node around each Foundry call with the user ID, conversation ID and response ID. "Log conversation details" stays **off** (it also logs message text) | Yes |
| C2 | APIM gateway log and `trace` policy (`ApiManagementGatewayLogs`, Application Insights) | **Yes** | Diagnostic setting (resource-specific tables) plus the `trace` record with `userOid`. 100% sampling | Yes (from the validated token) |
| C3 | APIM LLM log (`ApiManagementGatewayLlmLog`) | **Yes** | Diagnostic setting category for LLM logs; prompt and completion **message logging off**. Joins to C2 on `CorrelationId` | Through C2 |
| C4 | Foundry server-side tracing (`AppDependencies`, `AppRequests`) | **Yes** (reused) | Already on from the companion repo's project connection to Application Insights | No; joins through the response ID |
| C5 | Phase 2 AI gateway on the agent's model calls | No (flag only) | `enableModelGateway = false` | No; the caller is the project's managed identity |
| C6 | Microsoft 365 admin center Copilot Agents usage report | Optional | Manual CSV export; reuse the companion's `AgentsUsageReport_CL` import if it exists | Adoption only |

---

## 3. Facts the build depends on

| Fact | Source | Status |
|---|---|---|
| APIM supports an inbound private endpoint on Developer, Basic, Standard, Standard v2, Premium and Premium v2. Public network access can be disabled **only after** a private endpoint exists, **only on an existing instance** (not during deployment), and only when the instance uses a private endpoint rather than another networking configuration. | [Connect privately to API Management by using an inbound private endpoint](https://learn.microsoft.com/en-us/azure/api-management/private-endpoint) | Confirmed |
| An APIM in internal VNet mode (classic tiers) has no public gateway endpoint; clients reach it through the VNet and private DNS. The companion repo's M12 APIM is Developer tier in internal mode in the jump box VNet, with a private DNS zone named after the gateway host. | Companion `docs/BUILD-SPEC.md` 6.10 | Confirmed (companion) |
| `llm-token-limit` requires `counter-key`, `estimate-prompt-tokens`, and either `tokens-per-minute` or `token-quota` with `token-quota-period`. With `estimate-prompt-tokens="false"` it uses actual usage from the response's `usage` section; the request that crosses the limit still reaches the backend and later requests are blocked. With `stream: true` tokens are always estimated. It runs on classic, v2, self-hosted and workspace gateways. | [Limit large language model API token usage](https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy) | Confirmed |
| `ApiManagementGatewayLlmLog` holds `PromptTokens`, `CompletionTokens`, `ModelName`, `DeploymentName`, `OperationName`, `RequestId`, and `CorrelationId`, which matches the same field in `ApiManagementGatewayLogs`. Prompt and completion messages are logged only if you turn that on; this demo keeps it off. | [ApiManagementGatewayLlmLog](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewayllmlog), [Log token usage, prompts, and completions](https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-llm-logs) | Confirmed |
| LLM logging, `llm-token-limit` and token metrics apply to APIs that APIM treats as language model APIs (imported from Foundry, or as an OpenAI-compatible LLM API). Whether a **Foundry agent's** Responses endpoint, imported as an OpenAI-compatible Responses API, produces LLM log rows and token counts, and whether those counts cover the agent's tool loops | [Import a Microsoft Foundry API](https://learn.microsoft.com/en-us/azure/api-management/azure-ai-foundry-api), [Import a language model API](https://learn.microsoft.com/en-us/azure/api-management/openai-compatible-llm-api) | **VERIFY** (V1, V2) |
| An agent's Responses endpoint is `POST {projectEndpoint}/agents/{agentName}/endpoint/protocols/openai/responses?api-version=v1`. The companion repo calls it from the jump box with a token for `https://ai.azure.com/.default`. | Companion `scripts/60-direct-control-calls.py` | Confirmed (companion) |
| **Foundry Agent Consumer** (role definition ID `eed3b665-ab3a-47b6-8f48-c9382fb1dad6`) is the least-privilege role to invoke an agent endpoint. | Companion `scripts/40-grant-agent-access.ps1`; [Configure agent endpoint authorization](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/configure-agent-endpoint-authorization) | Confirmed |
| Power Platform VNet support uses subnet delegation and an enterprise policy. VNets must be in the Azure regions associated with the Power Platform region; where a geography has two regions (United States: **eastus** and **westus**) you need **two VNets in different regions**, for production and non-production environments alike. | [Set up virtual network support for Power Platform](https://learn.microsoft.com/en-us/power-platform/admin/vnet-support-setup-configure), [VNet support overview](https://learn.microsoft.com/en-us/power-platform/admin/vnet-support-overview) | Confirmed |
| Enabling or disabling subnet delegation can cause **up to 30 minutes** of unavailability or instability while connections initialize, and the policy applies to every supported workload in the environment, not only this connector. | Same | Confirmed |
| The `Microsoft.PowerPlatform.EnterprisePolicies` PowerShell module creates the policy (`New-SubnetInjectionEnterprisePolicy`, with `VirtualNetworkId2` and `SubnetName2` for paired regions). | [New-SubnetInjectionEnterprisePolicy](https://learn.microsoft.com/en-us/powershell/module/microsoft.powerplatform.enterprisepolicies/new-subnetinjectionenterprisepolicy) | Confirmed. The Bicep resource type, API version and the delegation service name (`Microsoft.PowerPlatform/enterprisePolicies`): **VERIFY** |
| Size each delegated subnet for the environment: the companion document uses about 25–30 addresses per production environment. | Companion document; Power Platform VNet guidance | **VERIFY** current sizing on Learn |
| OAuth and token requests from the custom connector don't transit the linked VNet; only the API calls do. | [Use Virtual Network support for agent calls to private endpoints](https://learn.microsoft.com/en-us/microsoft-copilot-studio/admin-network-isolation-vnet) | Confirmed (companion document). Re-check on Learn |
| Copilot Studio sends telemetry to Application Insights from a connection string in the agent's settings. "Log conversation details" includes user ID, user name **and message text**. Events land in `customEvents` (workspace table `AppEvents`); `designMode` separates test-canvas traffic. | [Agent-level telemetry with Application Insights](https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-bot-framework-composer-capture-telemetry) | Confirmed. Whether Copilot Studio can send to an Application Insights with **local auth disabled** and **private-only ingestion** (the companion's settings): **VERIFY** (V7) |
| Metric dimensions are capped (APIM custom metrics: 100 unique values per dimension; Azure Monitor custom metrics: a limited number of time series), and data beyond the caps is dropped. Never put a user ID in a metric dimension; put it in the `trace` record and logs. | [emit-metric policy](https://learn.microsoft.com/en-us/azure/api-management/emit-metric-policy); companion `docs/BUILD-SPEC.md` 6.10 | Confirmed |
| APIM can authenticate to Foundry with its managed identity (`authentication-managed-identity`, or a backend with managed identity credentials). | [Authenticate and authorize access to LLM APIs](https://learn.microsoft.com/en-us/azure/api-management/api-management-authenticate-authorize-ai-apis) | Confirmed. The resource for agent endpoints is `https://ai.azure.com` (companion scripts) |
| azd can deploy into an existing resource group with `targetScope = 'resourceGroup'` and `AZURE_RESOURCE_GROUP` set (beta). | [Resource group scoped deployments](https://learn.microsoft.com/en-us/azure/developer/azure-developer-cli/resource-group-scoped-deployments) | Confirmed |

---

## 4. Reuse first: the companion repo and discovery

This repo is designed to run **next to** the Method 2 companion repo in the same subscription and, by default, the same resource group. The companion repo built the expensive and slow parts (a private Foundry account created with VNet injection, model deployments, a jump box, observability with a private link scope, and optionally an internal-mode APIM). Method 6B needs all of them. **Find them first; create only what's missing.**

### 4.1 Discovery order

`scripts/01-discover.ps1` resolves every resource in Section 4.2 in this order and stops at the first hit:

1. **An explicit value in this repo's azd environment** (for example `FOUNDRY_ACCOUNT_NAME`). An operator override always wins.
2. **The companion repo's azd environment.** If `COMPANION_REPO_PATH` and `COMPANION_ENV_NAME` are set, run `azd env get-values --cwd <path> --environment <name>` and read the companion's outputs (`FOUNDRY_ACCOUNT_NAME`, `FOUNDRY_PROJECT_NAME`, `FOUNDRY_PROJECT_ENDPOINT`, `FOUNDRY_MODEL_DEPLOYMENT_NAMES`, `VNET_ID`, `PE_SUBNET_ID`, `LOG_ANALYTICS_WORKSPACE_ID`, `APPLICATIONINSIGHTS_ID`, `APPLICATIONINSIGHTS_NAME`, `APIM_NAME`, `JUMPBOX_VM_NAME`, `JUMPBOX_VNET_ID`, `BASTION_NAME`, `PRIVATE_LINK_SCOPE_ID`). Read values only; never write to the companion's environment.
3. **Azure Resource Graph** in `AZURE_RESOURCE_GROUP` (and `COMPANION_RESOURCE_GROUP` if it differs): first resources tagged `demo = foundry-m365-publish-chargeback`, then any resource of the right type. Use `az graph query`.
4. **Nothing found:** mark the resource **create** and let Bicep create it (tagged with this repo's `azd-env-name`).

**Rules**
- If a step finds **more than one** candidate (two Foundry accounts, two APIM instances), stop and list them. Ask the operator to set the explicit value. Never pick one silently.
- A found resource must pass a **fitness check** before it's reused (Section 4.2, "Reuse only if"). If it fails, stop and explain; don't create a parallel resource without the operator's say-so (`-AllowCreateOnUnfit`).
- Write every result to azd environment values (`REUSE_<RESOURCE>=true|false` plus the name and ID) and to the **reuse ledger** (Section 4.3), then print a table: resource, decision (reuse / create / changed), source (override / companion / Resource Graph / new), ID.
- Discovery is read-only and idempotent. Rerunning it with no changes in Azure produces the same ledger.
- Discovery of **agents** calls the Foundry data plane, so it runs from inside the VNet. When run elsewhere, skip that row with the standard message and let M5 resolve it.

### 4.2 Resource reuse matrix

| Resource | Discover with | Reuse only if | If missing, create | Owner after M1 |
|---|---|---|---|---|
| Resource group | `AZURE_RESOURCE_GROUP` | It exists and the operator has Owner, or Contributor + User Access Administrator | **Never create.** Stop | Not owned (never deleted) |
| Foundry account | companion `FOUNDRY_ACCOUNT_NAME`; Resource Graph `microsoft.cognitiveservices/accounts` kind `AIServices` | `publicNetworkAccess = Disabled`, has a private endpoint, network-injected agent subnet | Vendor foundry-samples template 19 exactly as the companion repo does (its Section 6.1) | Reused (companion) |
| Foundry project | companion `FOUNDRY_PROJECT_NAME`; child of the account | Has an Application Insights connection | Created with the account | Reused |
| Model deployments | companion `FOUNDRY_MODEL_DEPLOYMENT_NAMES`; `az cognitiveservices account deployment list` | The deployment the agent uses exists and has capacity | `modules/model-deployments.bicep` for any name in `requiredModelDeployments` that's missing | Reused, or created per deployment |
| Foundry agent | Data plane: list agents (from the VNet) | A prompt agent exists (default: the companion's prompt agent, `targetAgentName`) | `scripts/20-ensure-agent.py` creates a prompt agent on the reused model deployment | Reused, or created |
| Foundry VNet, `pe-subnet` | companion `VNET_ID`, `PE_SUBNET_ID` | Exists | Created with the Foundry account | Reused (never add subnets to it; the template rewrites its subnet list on every provision) |
| Private DNS zones for Foundry (`privatelink.services.ai.azure.com`, `privatelink.cognitiveservices.azure.com`, `privatelink.openai.azure.com`) | Resource Graph `microsoft.network/privatednszones` in the resource group | Each zone holds the Foundry private endpoint records | Created with the Foundry account | Reused. **Virtual network links to the new delegated VNets are created and owned here** |
| Jump box, Bastion, jump box VNet | companion `JUMPBOX_VM_NAME`, `BASTION_NAME`, `JUMPBOX_VNET_ID` | VNet is peered to the Foundry VNet | Optional `modules/jumpbox.bicep` (copy the companion's module) when `deployJumpbox = true` | Reused |
| Log Analytics workspace | companion `LOG_ANALYTICS_WORKSPACE_ID` | Exists; query access open | `modules/observability.bicep` | Reused |
| Application Insights (workspace-based) | companion `APPLICATIONINSIGHTS_ID` | Linked to the workspace | `modules/observability.bicep` | Reused for APIM's logger. For C1 see V7 and Section 7.8 |
| Azure Monitor private link scope | companion `PRIVATE_LINK_SCOPE_ID` | Exists | Created with observability | Reused (never change its access modes) |
| APIM | override `APIM_NAME`; companion `APIM_NAME`; Resource Graph `microsoft.apimanagement/service` | One of the **APIM decision tree** paths in Section 7.4 applies | Standard v2 with an inbound private endpoint (Section 7.4, path C) | Reused or created. **APIs, named values, backends, loggers, diagnostics and private endpoints added by this repo are owned here** |
| Reference tables `ModelPricing_CL`, `UserDirectory_CL`, `AgentsUsageReport_CL` | Workspace tables | Schema matches the companion's | `modules/custom-tables.bicep` (same schemas) | Reused (read-only), or created |
| Companion KQL functions (`fn_*`) and workbook | Saved searches and workbooks in the resource group | n/a | n/a | **Never modified.** This repo adds `fn6b_*` functions and its own workbook |
| Test user group | companion `TEST_USER_GROUP_ID` or override | Group exists in the tenant | Operator creates it (manual) | Not owned |
| Power Platform delegated VNets and subnets | `az graph query` for subnets delegated to Power Platform in the resource group | Both Azure regions of the Power Platform region are covered | `modules/pp-network.bicep` (two VNets, one per region) | Created |
| Power Platform enterprise policy | Resource Graph `microsoft.powerplatform/enterprisepolicies` | Kind is subnet injection and it references the delegated subnets above | `modules/pp-enterprise-policy.bicep` or `scripts/15-enterprise-policy.ps1` | Created (linking it to the environment is manual) |
| VNet peerings | Peerings on the delegated VNets and the gateway VNet | n/a | `modules/pp-network.bicep` | Created |
| Entra app registrations (gateway audience, connector client) | `az ad app list --display-name` | Display name matches `<namePrefix>-6b-*` | `scripts/05-entra-apps.ps1` | Created |
| Workbook `Method 6B chargeback` | n/a | n/a | `modules/workbook.bicep` | Created |

### 4.3 The reuse ledger and ownership

- `scripts/01-discover.ps1` writes `.azure/<env>/reuse-ledger.json` (git-ignored with the rest of `.azure/`). For each resource it records `resourceId`, `decision` (`reused` or `created`), `source`, and, for reused resources, a **before snapshot** of every property this repo may change (for APIM: `publicNetworkAccess`, the list of API IDs, private endpoint connections, loggers and diagnostics).
- Every script and module that adds a **child** to a reused parent appends an entry: APIM APIs, operations, policies, named values, backends, loggers and diagnostics; APIM private endpoints; DNS zone VNet links; VNet peerings on reused VNets; role assignments on reused scopes. Children that support tags also get this repo's `azd-env-name` tag. APIM APIs and VNet peerings can't be tagged, which is why the ledger exists.
- **Never change tags on a reused resource.** Adding this repo's `azd-env-name` to the companion's Foundry account would make this repo's teardown delete it, and would hide it from the companion's teardown.
- **Never change a reused resource's existing settings** except the ones listed in Section 4.4, and only through a script that records the before value in the ledger first.

### 4.4 Allowed changes to reused resources

| Reused resource | Allowed change | Guard |
|---|---|---|
| Foundry account and project | None at the control plane. Role assignments for APIM's managed identity (Foundry Agent Consumer at project scope) | Ledger entry per role assignment |
| APIM | Add API `foundry-agent`, its operations and policy, named values, a backend, an Application Insights logger, API diagnostics, diagnostic settings for gateway and LLM logs, and (path B only) an inbound private endpoint and `publicNetworkAccess = Disabled` | Path B: `scripts/10-apim-private.ps1` runs the **consumer check** first (Section 7.4) and asks for confirmation |
| Private DNS zones | Add VNet links to the delegated VNets; add an APIM zone record only if the zone is created here | Ledger entry per link |
| Foundry VNet and jump box VNet | Add peerings to the delegated VNets (both directions) | Ledger entry per peering. **VERIFY** that a later `azd provision` of the companion repo doesn't remove peerings it didn't declare (V9) |
| Log Analytics workspace | Add `fn6b_*` saved functions; create missing reference tables | Never alter companion tables or functions |
| Application Insights | Nothing. APIM's logger only writes to it | n/a |

### 4.5 Running both repos

- **Order.** Provision the companion repo first (through its M3 at least, plus M12 if you want to reuse its APIM). Then run this repo's M1 discovery.
- **Teardown order.** Tear down **this repo first.** The companion's teardown deletes everything tagged with its environment, including the Foundry account, workspace and APIM this repo depends on. This repo's teardown removes only its own resources and children (Section 14). Both READMEs must say this.
- **Cost.** Reuse means no second Foundry account, Standard-setup dependencies, Bastion, jump box or workspace. The new cost is the delegated VNets (free), peering traffic, APIM if path C creates one, Copilot Studio capacity, and the premium connector entitlement.

---

## 5. Repository layout

```text
.
├── .github/
│   ├── copilot-instructions.md
│   ├── skills/build-demo/SKILL.md  # /build-demo: runs the demo runbook with GitHub Copilot
│   └── workflows/validate.yml
├── azure.yaml                      # infra only; no services
├── infra/
│   ├── main.bicep                  # targetScope = 'resourceGroup'; existing refs + create-if-missing modules
│   ├── main.bicepparam
│   └── modules/
│       ├── existing-refs.bicep     # outputs for reused resources (names, IDs, endpoints)
│       ├── model-deployments.bicep # only for missing deployments
│       ├── observability.bicep     # only when no workspace/App Insights was found
│       ├── custom-tables.bicep     # only for missing reference tables
│       ├── pp-network.bicep        # two VNets, delegated subnets, NSGs, peerings, DNS links
│       ├── pp-enterprise-policy.bicep
│       ├── apim-new.bicep          # path C: Standard v2 + outbound VNet integration
│       ├── apim-private-endpoint.bicep # path B and C: inbound PE + DNS zone group
│       ├── apim-foundry-agent-api.bicep # API, operations, backend, named values, policy
│       ├── apim-logging.bicep      # App Insights logger, azuremonitor logger, diagnostics, diag settings
│       ├── rbac.bicep              # APIM MI -> Foundry Agent Consumer; operators
│       ├── kql-functions.bicep     # fn6b_* saved functions
│       ├── workbook.bicep
│       └── model-gateway.bicep     # Phase 2 stub (enableModelGateway)
├── apim/
│   ├── policies/foundry-agent.xml
│   └── openapi/foundry-agent-responses.json
├── copilot-studio/
│   ├── connector/apiDefinition.swagger.json   # generated from a template with the APIM host
│   ├── connector/apiProperties.json
│   ├── solution/                              # unpacked solution (pac solution unpack)
│   └── README.md                              # topic design and the C1 custom event
├── kql/
│   ├── fn6b_GatewayCalls.kql
│   ├── fn6b_GatewayTokens.kql
│   ├── fn6b_StudioEvents.kql
│   ├── fn6b_AgentRuns.kql
│   ├── fn6b_Usage.kql
│   ├── fn6b_Chargeback.kql
│   └── fn6b_Reconciliation.kql
├── tests/
│   ├── kql/*.kql                   # datatable() fixtures
│   ├── test_discovery.py
│   ├── test_policy_xml.py
│   └── test-plan.csv
├── scripts/
│   ├── lib/                        # shared helpers (azd env, ledger, VNet reachability check)
│   ├── 00-check-prereqs.ps1
│   ├── 01-discover.ps1
│   ├── 05-entra-apps.ps1
│   ├── 10-apim-private.ps1
│   ├── 15-enterprise-policy.ps1
│   ├── 20-ensure-agent.py
│   ├── 25-smoke-gateway.py
│   ├── 30-build-connector.ps1
│   ├── 35-import-solution.ps1
│   ├── 40-grant-access.ps1
│   ├── 60-probe.py
│   ├── 70-findings.py
│   ├── 80-export-chargeback.py
│   └── 99-teardown.ps1
├── workbooks/method6b-chargeback.workbook.json
├── env/
│   ├── demo.bicepparam.example
│   └── test-users.json.example
├── docs/
│   ├── BUILD-SPEC.md               # this file
│   ├── architecture.md
│   ├── demo-runbook.md
│   ├── how-to-demo.md              # presenter's talk track: 5-minute, main track, deep dives
│   ├── reuse-and-ownership.md
│   └── images/
├── README.md
└── LICENSE
```

---

## 6. Configuration

All parameters live in `infra/main.bicepparam` (with `env/demo.bicepparam` as a local override) and are mirrored into azd environment values. Discovery (M1) fills most of them.

| Parameter | Default | Notes |
|---|---|---|
| `environmentName` | `readEnvironmentVariable('AZURE_ENV_NAME')` | Used in the `azd-env-name` tag. Must differ from the companion's environment name |
| `location` | `readEnvironmentVariable('AZURE_LOCATION')` | Region for resources created here that aren't region-pinned. Default: the Foundry account's region |
| `namePrefix` | `fm6b` | Short prefix for created resources |
| `companionResourceGroup` | `''` (same as `AZURE_RESOURCE_GROUP`) | Set only when the companion's resources live in another resource group of the same subscription. Modules that add children to reused resources then deploy with `scope: resourceGroup(companionResourceGroup)` |
| `foundryAccountName`, `foundryProjectName` | from discovery | Empty means create (template 19) |
| `requiredModelDeployments` | from discovery (the target agent's model) | Missing ones are created with the companion's model parameters |
| `targetAgentName` | from discovery | The Foundry agent the gateway fronts |
| `apimName` | from discovery | Empty means path C (create) |
| `apimPath` | from discovery: `A`, `B` or `C` | Section 7.4. Never set by hand unless discovery is wrong |
| `apimSku` | `StandardV2` | Path C only. `PremiumV2` if the organization requires VNet injection. **VERIFY** the SKU names in the APIM API version used |
| `apimPublisherEmail` | `readEnvironmentVariable('APIM_PUBLISHER_EMAIL', '')` | Path C only |
| `apimOutboundSubnetPrefix` | `''` (auto) | Path C only: subnet for Standard v2 outbound VNet integration, in a VNet that can reach the Foundry private endpoint. **VERIFY** the delegation (`Microsoft.Web/serverFarms`) and minimum size |
| `powerPlatformGeo` | `unitedstates` | Power Platform region of the environment. Drives the region pair |
| `ppRegion1`, `ppRegion2` | `eastus`, `westus` | Must match the Power Platform region's Azure regions (Section 3). Validate with `Get-EnvironmentRegion` from the subnet diagnostics module |
| `ppVnet1Prefix`, `ppVnet2Prefix` | `10.251.0.0/24`, `10.252.0.0/24` | Must not overlap the Foundry VNet, the jump box VNet or each other (discovery checks) |
| `ppSubnetPrefixLength` | `27` | Delegated subnet size; see the sizing fact in Section 3 (**VERIFY**) |
| `gatewayAuthMode` | `gatewayAudience` | `gatewayAudience`: the connector gets a token for `api://<gateway-app>`; APIM validates it and calls Foundry with its managed identity. `userPassthrough`: the connector gets a token for `https://ai.azure.com`; APIM validates it and forwards it, and Foundry enforces Agent Consumer per user (V6). See open question Q1 |
| `tokensPerMinutePerUser` | `2000` | `llm-token-limit` rate per `oid`. Low on purpose so test T3 can trip it |
| `tokenQuotaPerUser`, `tokenQuotaPeriod` | `0`, `Daily` | `0` disables the quota attributes |
| `testUserGroupId` | from discovery | Group granted access to the Copilot Studio agent and, in `userPassthrough` mode, Foundry Agent Consumer |
| `operatorPrincipalIds` | `[]` | Operators who read logs and run scripts |
| `deployJumpbox` | `false` | `true` only when discovery finds no jump box and there's no VPN or ExpressRoute |
| `enableModelGateway` | `false` | Phase 2 stub (C5) |
| `logRetentionDays` | inherited | Only used if the workspace is created here |

Never commit `env/demo.bicepparam`, `env/test-users.json`, `.azure/`, tokens, connection strings or the reuse ledger.

### 6.1 Deployment target: an existing resource group

Same rules as the companion repo's Section 5.1:

| azd environment value | Notes |
|---|---|
| `AZURE_SUBSCRIPTION_ID` | The GUID only |
| `AZURE_RESOURCE_GROUP` | Must exist. Default: the companion's resource group |
| `AZURE_LOCATION` | Default: the Foundry account's region |
| `COMPANION_REPO_PATH`, `COMPANION_ENV_NAME` | Optional. Path to a local clone of the companion repo and its azd environment name, for discovery step 2 |
| `POWER_PLATFORM_ENVIRONMENT_ID` | The Managed Environment that hosts the Copilot Studio agent. Not a secret, but environment-specific: keep it out of the repo |

- `infra/main.bicep` uses `targetScope = 'resourceGroup'`, declares no resource group, and builds names with `var resourceToken = toLower(uniqueString(resourceGroup().id, environmentName, 'method6b'))` so names never collide with the companion's.
- `var tags = { 'azd-env-name': environmentName, demo: 'foundry-m365-method6b' }` goes on every resource **this repo creates**, never on reused ones.
- `00-check-prereqs.ps1` repeats the companion's deployment-target checks (resource group exists, operator rights, tenant, Azure Policy assignments) and adds: `Microsoft.PowerPlatform` and `Microsoft.ApiManagement` resource providers registered; the `pac` CLI and the `Microsoft.PowerPlatform.EnterprisePolicies` module installed; the operator can see the Power Platform environment (`pac admin list`), and it is a Managed Environment (**VERIFY** the property to check).

---

## 7. Infrastructure (Bicep, deployed with `azd provision`)

### 7.1 `main.bicep` composition

- Reused resources are referenced with `existing` (in `modules/existing-refs.bicep`) so their names, IDs and endpoints become outputs. Created resources are modules behind a condition from discovery: `module observability 'modules/observability.bicep' = if (empty(logAnalyticsWorkspaceId)) { ... }`.
- Modules that add children to a reused parent (APIM API, DNS links, peerings, role assignments) are always deployed, scoped to the parent's resource group, and declared incremental. They never redeclare the parent with properties; they use `existing` for it.
- If discovery decided to **create** the Foundry account, `main.bicep` calls the vendored template 19 exactly as the companion does (vendor it into `infra/foundry/` with `SOURCE.md`). This is the slow path and should be rare.
- Outputs: every name and ID a script needs (`APIM_NAME`, `APIM_GATEWAY_HOST`, `APIM_PATH`, `FOUNDRY_PROJECT_ENDPOINT`, `TARGET_AGENT_NAME`, `PP_VNET1_ID`, `PP_SUBNET1_ID`, `PP_VNET2_ID`, `PP_SUBNET2_ID`, `ENTERPRISE_POLICY_ID`, `LOG_ANALYTICS_WORKSPACE_ID`, `APPLICATIONINSIGHTS_ID`, `WORKBOOK_ID`). Never output secrets or connection strings.

### 7.2 Power Platform network (`modules/pp-network.bicep`)

| Item | Setting |
|---|---|
| VNets | Two, one in `ppRegion1` and one in `ppRegion2`, address spaces `ppVnet1Prefix` and `ppVnet2Prefix`. Created here, tagged |
| Delegated subnets | One per VNet, delegated to `Microsoft.PowerPlatform/enterprisePolicies` (**VERIFY** the service name), with an NSG. Nothing else may be deployed in them |
| NSG | Outbound 443 to the APIM private IP (or private endpoint IP) and to `AzureActiveDirectory`; deny other outbound to the VNet ranges. **VERIFY** any service tags Power Platform VNet support requires |
| Peering | Each delegated VNet peers with the **gateway VNet** (where APIM's private IP or private endpoint lives: the companion's jump box VNet for path A, the Foundry VNet or a new PE VNet for paths B and C). Both directions; `allowForwardedTraffic: false`, `useRemoteGateways: false`. Peering to the Foundry VNet is needed only if a component in the delegated subnet must reach Foundry directly, which Method 6B doesn't need |
| DNS | Link the APIM private DNS zone (path A: `<apim-name>.azure-api.net`; paths B and C: `privatelink.azure-api.net`, **VERIFY** the zone name for the APIM gateway private endpoint) to both delegated VNets. If the organization uses custom DNS on the VNets, document the conditional forwarder instead |
| Address checks | `01-discover.ps1` lists every VNet address space in the subscription that peers with the gateway VNet and fails on overlap |

### 7.3 Enterprise policy (`modules/pp-enterprise-policy.bicep`, `scripts/15-enterprise-policy.ps1`)

- Create a Power Platform enterprise policy of the subnet-injection kind that references both delegated subnets, in the Power Platform geography (`powerPlatformGeo`). Prefer Bicep if the resource type is documented (**VERIFY** `Microsoft.PowerPlatform/enterprisePolicies` kind, API version and property names); otherwise use `New-SubnetInjectionEnterprisePolicy` with `-VirtualNetworkId2` and `-SubnetName2` from the script and record the policy ID in azd.
- **Linking the policy to the environment is a manual Power Platform admin step** (or `scripts/15-enterprise-policy.ps1 -Link`, run by a Power Platform admin; **VERIFY** the cmdlet). The script warns, in red, that linking changes networking for **every** supported connector in the environment and can cause up to 30 minutes of connection instability, and asks for the environment name to confirm.
- Use a **dedicated demo environment**. Never link the policy to an environment that other makers use without their owner's sign-off.
- The script also runs the Power Platform subnet diagnostics module (`Get-EnvironmentRegion`, connectivity and DNS tests from the delegated subnet to the APIM host) and prints the result (**VERIFY** cmdlet names).

### 7.4 APIM: reuse, harden or create

`01-discover.ps1` picks exactly one path and writes it to `APIM_PATH`:

| Path | When | What the build does | What it never does |
|---|---|---|---|
| **A: reuse an internal-mode APIM** | An APIM was found with `virtualNetworkType = Internal` (the companion's M12 APIM is this case) | Reuse as is. It's already private. Add the `foundry-agent` API, logging and role assignments (7.5, 7.6). Peer the delegated VNets with its VNet and link its private DNS zone (7.2). Confirm the APIM VNet resolves the Foundry private endpoint (the companion's jump box VNet already links the Foundry zones) | Change its SKU, VNet mode or NSG |
| **B: harden a reused public APIM** | An APIM was found with no VNet mode and `publicNetworkAccess = Enabled`, on a tier that supports an inbound private endpoint | Add an inbound private endpoint (`apim-private-endpoint.bicep`) in a subnet the delegated VNets can reach, with a private DNS zone group. Then `scripts/10-apim-private.ps1` runs the **consumer check** and, only with confirmation, sets `publicNetworkAccess = Disabled`. Outbound: the instance must already reach the Foundry private endpoint (outbound VNet integration on v2, or VNet mode on classic); if it can't, stop and explain | Disable public access without the consumer check, or during the same deployment that creates the private endpoint (Learn: only after the endpoint exists, on an existing instance) |
| **C: create** | No APIM found | `apim-new.bicep`: `apimSku` (Standard v2 by default), system-assigned identity, outbound VNet integration into `apimOutboundSubnetPrefix`, then the inbound private endpoint, then `10-apim-private.ps1` disables public access (no consumers yet, so the check passes) | Use Developer tier for anything beyond the demo |

**Consumer check** (`10-apim-private.ps1`, path B):
1. List every API, product and subscription on the instance other than this repo's.
2. Query `ApiManagementGatewayLogs` (or the APIM `Requests` metrics if no logs) for the last 30 days, grouped by API and caller IP. Flag callers that aren't from private ranges.
3. Print the list and require the operator to type the APIM name to continue. `-WhatIf` lists only.
4. Record `publicNetworkAccess` before the change in the ledger so teardown can offer to restore it.

**Premium v2 with VNet injection** is the alternative when policy requires the gateway itself to sit in the VNet. Document it; don't build it.

### 7.5 The Foundry agent API (`modules/apim-foundry-agent-api.bicep`, `apim/policies/foundry-agent.xml`)

| Item | Setting |
|---|---|
| API | `foundry-agent`, path `/foundry-agent`, protocols HTTPS, **subscription key not required** (identity comes from the JWT). Imported from `apim/openapi/foundry-agent-responses.json`, one operation `createResponse`: `POST /agents/{agentName}/responses`. Import it as an OpenAI-compatible Responses LLM API if APIM supports that for a non-model endpoint, so LLM logs and `llm-token-limit` work (**VERIFY**, V1). Otherwise import as an HTTP API and use the outbound fallback below |
| Backend | `foundry-project`, URL `{FOUNDRY_PROJECT_ENDPOINT}`. The policy rewrites the path to `/agents/{agentName}/endpoint/protocols/openai/responses` and adds `api-version=v1` |
| Allowed agents | Named value `allowed-agents` (comma-separated). The policy returns 404 for any other agent name, so the gateway can't be used to call arbitrary agents in the project |
| Named values | `tenant-id`, `gateway-audience`, `allowed-agents`, `tpm-per-user`. No secrets |
| Request shape | Non-streaming only (`stream` forced to `false` or rejected), so token counts are actual, not estimated (Section 3) |

**Policy sketch (validate before use; every attribute is checked against Learn in M5):**

```xml
<policies>
  <inbound>
    <base />
    <validate-jwt header-name="Authorization" failed-validation-httpcode="401" require-scheme="Bearer">
      <openid-config url="https://login.microsoftonline.com/{{tenant-id}}/v2.0/.well-known/openid-configuration" />
      <audiences>
        <audience>{{gateway-audience}}</audience>   <!-- api://<gateway-app> or https://ai.azure.com (gatewayAuthMode) -->
      </audiences>
      <issuers>
        <issuer>https://login.microsoftonline.com/{{tenant-id}}/v2.0</issuer>  <!-- VERIFY: v1 vs v2 issuer for the token the connector gets -->
      </issuers>
    </validate-jwt>
    <set-variable name="userOid" value="@(context.Request.Headers.GetValueOrDefault("Authorization","").AsJwt()?.Claims.GetValueOrDefault("oid", "unknown"))" />
    <set-variable name="agentName" value="@(context.Request.MatchedParameters["agentName"])" />
    <!-- 404 unless agentName is in {{allowed-agents}} -->
    <trace source="chargeback" severity="information">
      <message>gateway-call</message>
      <metadata name="userOid" value="@((string)context.Variables["userOid"])" />
      <metadata name="agentName" value="@((string)context.Variables["agentName"])" />
    </trace>
    <llm-token-limit counter-key="@((string)context.Variables["userOid"])"
                     tokens-per-minute="{{tpm-per-user}}"
                     estimate-prompt-tokens="false"
                     remaining-tokens-header-name="x-ratelimit-remaining-tokens" />  <!-- VERIFY attribute name -->
    <!-- gatewayAudience: authentication-managed-identity resource="https://ai.azure.com" and replace Authorization -->
    <!-- userPassthrough: forward the caller's Authorization header unchanged -->
    <set-backend-service backend-id="foundry-project" />
    <rewrite-uri template="@("/agents/" + (string)context.Variables["agentName"] + "/endpoint/protocols/openai/responses?api-version=v1")" copy-unmatched-params="false" />
  </inbound>
  <outbound>
    <base />
    <!-- Fallback when C3 has no rows (V1): read id and usage from the JSON body (preserveContent: true)
         and write a second trace record: responseId, inputTokens, outputTokens, model. Never log output text. -->
  </outbound>
  <on-error><base /></on-error>
</policies>
```

Rules learned in the companion repo's M12: a `trace` metadata value must never be empty (an empty value fails the request with HTTP 500), so default every value (`unknown`). Keep the user ID out of `emit-metric` dimensions.

### 7.6 APIM logging (`modules/apim-logging.bicep`)

Reuse the companion's pattern from its Section 6.10:
- Application Insights logger with the connection string and `identityClientId: 'SystemAssigned'`; APIM's identity gets **Monitoring Metrics Publisher** on the reused Application Insights. If the APIM was reused and already has this logger (path A), reuse it.
- The built-in `azuremonitor` logger and an `azuremonitor` diagnostic (ARM doesn't create them; without them no gateway rows arrive).
- API-level diagnostics for `foundry-agent`: **100% sampling**, verbosity information, W3C correlation, **0 body bytes**, and LLM logging on with **prompt and completion message logging off** (**VERIFY** the diagnostic property names for LLM logging in the APIM API version).
- A diagnostic setting on the APIM instance to the reused workspace, resource-specific mode, with the gateway log and LLM log categories. If the reused APIM already has a diagnostic setting to that workspace with those categories, reuse it; never replace a companion diagnostic setting.

### 7.7 Entra apps and identity (`scripts/05-entra-apps.ps1`)

| App | Purpose | Settings |
|---|---|---|
| `<namePrefix>-6b-gateway` | Audience for `gatewayAudience` mode | Application ID URI `api://<appId>`; a delegated scope `Agent.Invoke`; `accessTokenAcceptedVersion = 2`; **assignment required** with the test user group assigned, so only those users get tokens |
| `<namePrefix>-6b-connector` | OAuth client for the Copilot Studio custom connector | Redirect URI from the connector (Power Platform gives one per connector; **VERIFY** the current global redirect URI format); delegated permission to the gateway app's `Agent.Invoke` (or to `https://ai.azure.com` `user_impersonation` in `userPassthrough` mode, **VERIFY** the permission name); a client secret **or** certificate stored only in the connector (the one place a secret is unavoidable; never in the repo, outputs or azd) |

- `gatewayAudience`: grant APIM's managed identity **Foundry Agent Consumer** at project scope (`modules/rbac.bicep`). Users never get Foundry roles; access is controlled by app assignment on the gateway app.
- `userPassthrough`: grant the test user group **Foundry Agent Consumer** (reuse the companion's assignment if it exists). APIM's identity needs no Foundry role.
- Admin consent for the connector app is a manual tenant admin step.

### 7.8 Copilot Studio telemetry target (C1)

The companion's Application Insights has local auth disabled and private-only ingestion. Copilot Studio authenticates to Application Insights with a connection string and sends from the Microsoft service, so it may not be accepted (V7). Resolve it in M7, in this order:
1. Point Copilot Studio at the reused Application Insights and test. If events arrive, done.
2. If not, create `appi-<namePrefix>-studio` (workspace-based, **same workspace**, tagged) used **only** for Copilot Studio events, with the minimum exception the test shows is needed (public ingestion and/or local auth). Record it as an accepted exception in `docs/reuse-and-ownership.md` and the README. This is the only place the repo may relax "no local auth", and only with the operator's sign-off (open question Q3).
3. If neither is acceptable, drop C1. Chargeback doesn't depend on it (C2 and C3 carry the user and tokens); C1 only adds conversation-level context.

### 7.9 RBAC summary (`modules/rbac.bicep`)

| Principal | Role | Scope | Mode |
|---|---|---|---|
| APIM system-assigned identity | Foundry Agent Consumer | Foundry project | `gatewayAudience` |
| APIM system-assigned identity | Monitoring Metrics Publisher | Reused Application Insights | Always |
| Test user group | Foundry Agent Consumer | Foundry project | `userPassthrough` |
| `operatorPrincipalIds` | Log Analytics Reader | Workspace | Always (skip if the companion already granted it) |

Every role assignment gets the description `foundry-m365-method6b:<environmentName>` and a ledger entry. Role definition IDs are read from `az role definition list`, except Foundry Agent Consumer, whose ID is confirmed in Section 3.

### 7.10 Phase 2 AI gateway on the agent's model calls (optional, `enableModelGateway`)

Off by default. When on, document (don't build) the Foundry "bring your own model" / AI gateway connection so the agent's model calls go through a gateway (C5). State its limits from the companion document: the caller is the project's managed identity, so there's no user identity; it links to users only through the response ID; some Foundry features (Foundry IQ, memory, guardrails) may not work through it (**VERIFY** current status); and the networking is harder. The companion's [why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md) explains the three gateway positions.

---

## 8. Copilot Studio agent and custom connector

### 8.1 Environment

- A **Managed Environment** in the Power Platform region whose Azure regions match `ppRegion1` and `ppRegion2`, with Dataverse.
- Linked to the enterprise policy (Section 7.3).
- Premium connector entitlement for the test users (custom connectors are premium).
- Data loss prevention policy: allow the custom connector in the business group. **VERIFY** the environment's existing DLP policies with `pac admin` and report them; never change a tenant DLP policy from this repo.

### 8.2 Custom connector (`copilot-studio/connector/`, `scripts/30-build-connector.ps1`)

- Swagger 2.0 definition generated from a template: host = the APIM gateway host (`APIM_GATEWAY_HOST`), base path `/foundry-agent`, scheme HTTPS, one action `InvokeAgent` (`POST /agents/{agentName}/responses`) with body `{ input, previous_response_id }` and response `{ id, output_text, usage }`. Keep `agentName` an internal constant so makers can't change it.
- Security: OAuth 2.0, identity provider Microsoft Entra ID, client ID of `<namePrefix>-6b-connector`, resource URL = the gateway app's ID URI (or `https://ai.azure.com` in `userPassthrough` mode), "end-user credentials" (each user signs in on first use).
- The script validates the definition (`paconn validate` or `pac connector`, **VERIFY** the current tool) and packs it into the solution. It never writes the client secret to disk; the operator pastes it into the connector in the maker portal (manual).

### 8.3 Agent and topic (`copilot-studio/solution/`)

- A Copilot Studio agent `Contoso Foundry Assistant (6B)`, authentication "Authenticate with Microsoft", generative orchestration off for the demo topic so the call path is deterministic.
- Topic `Ask Foundry`:
  1. Take the user's message.
  2. **Log custom event** `foundry.call.start`: `userId = System.User.Id` (**VERIFY** it is the Entra object ID), `conversationId = System.Conversation.Id`, `agentName`. **No message text.**
  3. Call `InvokeAgent` with `input` and `previous_response_id = Global.FoundryResponseId`.
  4. Store the returned `id` in `Global.FoundryResponseId` so the next turn continues the Foundry conversation.
  5. **Log custom event** `foundry.call.end`: the same IDs plus `responseId` and the HTTP status. On 429, tell the user they've hit their token limit and when to retry.
  6. Send `output_text` to the user.
- Settings: Application Insights connection string (Section 7.8), **"Log conversation details" off**, **"Log sensitive Activity properties" off**.
- Channels: Teams and Microsoft 365 Copilot (manual publish), shared with the test user group.
- `scripts/35-import-solution.ps1` imports the solution with `pac solution import` into `POWER_PLATFORM_ENVIRONMENT_ID`. It's idempotent (upgrade if present) and prints what changed.

---

## 9. Data model in Log Analytics

### 9.1 Where each capture point lands, and how it maps to the companion

| 6B capture point | Workspace table | Join key | Companion (Method 2) equivalent |
|---|---|---|---|
| C1 Copilot Studio events | `AppEvents` (`Name` starts with `foundry.call.`; IDs in `Properties`) | `conversationId`, `responseId` | None (Method 2 has no Copilot Studio). Closest: C1 Purview audit |
| C2 APIM gateway log + trace | `ApiManagementGatewayLogs` (`CorrelationId`, `TraceRecords`, `CallerIpAddress`, `ApiId`, `ResponseCode`) | `CorrelationId` | None (Method 2 has no front door) |
| C3 APIM LLM log | `ApiManagementGatewayLlmLog` | `CorrelationId` | C5 if an AI gateway existed |
| C4 Foundry traces | `AppDependencies`, `AppRequests` (reuse the companion's `fn_FoundrySpans()` read-only) | `gen_ai.response.id` | C3 (same data, same function) |
| C6 Agents usage report | `AgentsUsageReport_CL` (reused) | Agent, date | C2 |

### 9.2 Reference data

Reuse the companion's `ModelPricing_CL` and `UserDirectory_CL` when they exist (read-only; the companion's script 50 loads them). Prices are entered by FinOps; the repo ships no prices. If the tables don't exist, create them with the companion's schemas and a loader script that accepts the same CSV format.

### 9.3 Retention and access

Inherit the workspace's retention. `ApiManagementGatewayLogs` and `AppEvents` now carry user object IDs: apply the companion's table-level access guidance (its Section 13) to them.

---

## 10. KQL functions and attribution logic

All functions are saved as `fn6b_*` in the reused workspace so they never collide with the companion's `fn_*` functions. Each file starts with a header comment (purpose, inputs, output columns, capture points) and has a `datatable()` fixture test in `tests/kql/`. Use workspace table names only.

| Function | Purpose |
|---|---|
| `fn6b_GatewayCalls(start, end)` | One row per `foundry-agent` call from `ApiManagementGatewayLogs`: `CorrelationId`, `TimeGenerated`, `UserOid` and `AgentName` parsed from `TraceRecords` (**VERIFY** the JSON shape in M8), `ResponseCode`, `CallerIpAddress`, `IsThrottled` (429) |
| `fn6b_GatewayTokens(start, end)` | `ApiManagementGatewayLlmLog` summarized per `CorrelationId`: `PromptTokens`, `CompletionTokens`, `ModelName`, `DeploymentName`. Falls back to the outbound trace record (7.5) when the table has no row for a call |
| `fn6b_StudioEvents(start, end)` | `AppEvents` for `foundry.call.*`, excluding `designMode == "True"` |
| `fn6b_AgentRuns(start, end)` | Foundry spans per response ID, built on the companion's `fn_FoundrySpans()` when present, with per-model token totals |
| `fn6b_Usage(start, end)` | `fn6b_GatewayCalls` ⋈ `fn6b_GatewayTokens` on `CorrelationId`, plus the response ID where available |
| `fn6b_Chargeback(start, end)` | `fn6b_Usage` priced with `ModelPricing_CL` and enriched with `UserDirectory_CL` (department, cost center). Every row carries `AttributionMethod = "GatewayJwt"` and `Confidence = "Exact"`; rows without a user (should be none) get `AttributionMethod = "Unattributed"`, `Confidence = "None"` |
| `fn6b_Reconciliation(start, end)` | Compares gateway token totals (C3) to Foundry span totals (C4) per response ID and flags differences above a threshold. This is how the demo answers whether gateway counts cover the agent's tool loops (V2) |

**Pricing rule.** Price by the model in C4 when the agent made calls to more than one model in a response and C3 reports only one; otherwise price by C3's `ModelName`. Document the rule in the function header.

---

## 11. Workbook and cost model

`workbooks/method6b-chargeback.workbook.json`, deployed as a new workbook (never edit the companion's):

1. **Overview:** calls, users, tokens and cost by day; throttled calls (429) by user.
2. **Per-user chargeback:** user, department, cost center, agent, model, tokens, cost, `AttributionMethod`, `Confidence`.
3. **Enforcement:** remaining-token header values and 429s over time, per user (from C2).
4. **Reconciliation:** C3 vs C4 token totals (V2).
5. **Method 2 vs Method 6B (optional tab):** if the companion's `fn_Chargeback` exists in the workspace, show both for the same agent and period, side by side, with their attribution labels.
6. **Export:** cost-center-level table for FinOps (no user IDs).

Prices come only from `ModelPricing_CL`. Reconcile monthly with Cost Management actuals (manual), as in the companion.

---

## 12. Demo runbook and test plan

### 12.1 Before you start

- The companion repo is provisioned (at least through its M3; through M12 to reuse its APIM), or you accept that M1 will create the missing pieces.
- A dedicated Power Platform Managed Environment in the right region, and a Power Platform admin available for the policy link.
- Test users with Microsoft 365 Copilot or Teams, the premium connector entitlement, and membership in the test user group.
- A tenant admin available for consent on the connector app.

### 12.2 Steps

1. `00-check-prereqs.ps1`, then `01-discover.ps1` (from the jump box to include agents). Review the reuse table.
2. `azd provision` (anywhere). Creates only what discovery marked **create**, plus children on reused resources.
3. `05-entra-apps.ps1`, then admin consent (manual).
4. Path B or C: `10-apim-private.ps1`.
5. `15-enterprise-policy.ps1`; a Power Platform admin links the policy (manual; expect up to 30 minutes of instability).
6. `20-ensure-agent.py` (jump box).
7. `25-smoke-gateway.py` (jump box): tests S1–S4.
8. `30-build-connector.ps1`, `35-import-solution.ps1`; paste the connector secret, publish to Teams and Microsoft 365 Copilot, approve (manual).
9. Test users follow `tests/test-plan.csv`.
10. `60-probe.py`, `70-findings.py`, `80-export-chargeback.py`.

### 12.3 Smoke tests (`scripts/25-smoke-gateway.py`, from the jump box)

| # | Test | Pass |
|---|---|---|
| S1 | The APIM gateway host resolves to a private IP from the jump box, and from both delegated subnets (Power Platform subnet diagnostics) | Private IPs only |
| S2 | The APIM gateway host does **not** answer from the internet (laptop off VPN) | Connection fails or 403 |
| S3 | A call with an operator's token for the gateway audience returns 200 and a Foundry response | 200 with `id` |
| S4 | A call with no token, a token for another audience, or an agent name not in `allowed-agents` | 401 / 401 / 404 |

### 12.4 Attribution and enforcement tests

| # | Test | Pass |
|---|---|---|
| T1 | Two test users each chat in Teams; `fn6b_GatewayCalls` shows each call with the right `UserOid` | Exact match to the users' Entra object IDs |
| T2 | The same in Microsoft 365 Copilot; record the first-run sign-in experience in both clients | Calls attributed; sign-in UX recorded |
| T3 | User A exceeds `tokensPerMinutePerUser`; user B keeps working | A gets 429 and the agent's limit message; B gets 200 |
| T4 | `fn6b_Usage` joins every C2 call to a C3 row on `CorrelationId` | 100% joined, or the outbound fallback covers the rest |
| T5 | `fn6b_Reconciliation` for an agent that uses a tool | Difference recorded (V2) |
| T6 | Multi-turn conversation keeps context through `previous_response_id` | The second answer uses the first turn |
| T7 | No message text in `AppEvents`, `ApiManagementGatewayLogs` or `ApiManagementGatewayLlmLog` | Zero rows with prompt or reply text |
| T8 | Sampling: gateway rows equal the number of calls made by `60-probe.py` | Counts match |

---

## 13. Security and privacy

- **User IDs are personal data.** They land in `ApiManagementGatewayLogs.TraceRecords` and `AppEvents`. Use table-level access, share the cost-center export with wide audiences, and decide who can read traces before go-live (open question Q4).
- **No content.** APIM LLM message logging is off; API diagnostics log 0 body bytes; Copilot Studio "Log conversation details" and "Log sensitive Activity properties" are off; the outbound fallback reads `usage` and `id` only. Foundry traces keep the companion's content filter.
- **Identity at the gateway is for both authorization and attribution.** In Method 6B the validated token *is* an authorization decision (APIM rejects invalid tokens and unassigned users). The `oid` used for chargeback comes only from the validated token, never from a header the caller can set.
- **The agent allow-list** stops the gateway from being used to reach other agents in the project.
- **One secret.** The connector's client secret (or certificate) lives only in the Power Platform connection. Prefer a certificate; rotate it; document the owner.
- **The enterprise policy is environment-wide.** Linking it changes networking for every supported connector in that environment. Use a dedicated environment for the demo.
- **Reused resources.** This repo never weakens a reused resource. Path B *strengthens* APIM (private endpoint, then public access off) and only after a consumer check. Never change the companion's Foundry, workspace or private link scope settings.
- **Supply chain.** Pin Python packages, the `pac` CLI version and PowerShell module versions; enable Dependabot and secret scanning.

---

## 14. Cost and cleanup

**Cost drivers** (no prices in the repo): APIM (path C, or the companion's APIM if reused; Developer tier has no SLA), VNet peering traffic, Copilot Studio capacity (messages), premium connector licensing, Log Analytics ingestion for gateway and LLM logs. Reuse avoids a second Foundry account, Standard-setup dependencies, jump box, Bastion and workspace.

**`scripts/99-teardown.ps1`** (ownership-aware; never deletes the resource group; supports `-WhatIf` and `-Force`)
1. **Manual first:** unpublish or delete the Copilot Studio agent, remove the custom connector and its connections, and have a Power Platform admin **unlink the enterprise policy** from the environment (subnets can't be deleted while linked; expect the same up to 30 minutes of instability).
2. **Read the reuse ledger.** Build two lists: resources this environment created (tag `azd-env-name = <this env>` plus ledger `created` entries) and changes made to reused resources (ledger child entries). Show both, plus the reused resources that will be **left alone**. Confirm by typing the environment name.
3. **Remove children from reused resources**, in reverse order of creation: role assignments, APIM diagnostics, loggers it added, the `foundry-agent` API, backend and named values, DNS zone VNet links, VNet peerings on reused VNets.
4. **APIM public access (path B only).** If the ledger shows this repo disabled public access, ask separately whether to restore the recorded value. Default is **leave it private**; then delete the private endpoint only if the operator chose to restore public access, because a private-only APIM with no endpoint is unreachable.
5. **Delete created resources** in dependency order: workbook, `fn6b_*` functions, created reference tables, enterprise policy, delegated VNets (after unlink), created APIM (path C, then purge the soft-deleted service), the Copilot Studio Application Insights (if created), created model deployments, created agent (data plane, from the VNet).
6. **Entra apps:** delete `<namePrefix>-6b-gateway` and `<namePrefix>-6b-connector` after confirmation.
7. **Verify:** rerun discovery; report anything created that remains, and every reused resource with its current state compared with the ledger's before snapshot. Exit non-zero if a created resource remains.
8. Delete local `out/` files that contain user IDs.

---

## 15. Continuous integration (`.github/workflows/validate.yml`)

| Job | Checks |
|---|---|
| bicep | `az bicep build --file infra/main.bicep`; `az bicep lint`; build each module |
| python | `ruff check`, `ruff format --check`, `pytest tests` (discovery decision table, ledger round trip, connector template rendering, policy XML parse) |
| powershell | PSScriptAnalyzer on `scripts/*.ps1` |
| content | Workbook JSON parses; policy XML parses; swagger validates; every `kql/fn6b_*.kql` has a header comment; no `TODO` without `VERIFY`; gitleaks; **a check that no file contains the companion's resource names or any subscription, tenant or resource group ID** |

Data-plane and gateway steps need a self-hosted runner inside the VNet. Document it; don't build it.

---

## 16. Milestones with GitHub Copilot prompts

Run each prompt in Copilot Chat **agent mode** with `docs/BUILD-SPEC.md` and `.github/copilot-instructions.md` in the repo. Commit after each milestone once its "done when" check passes. **No milestone may run `azd up`, `azd provision`, `azd deploy` or any `az ... create` without the operator's go-ahead.**

### M0: Scaffold

```text
Read docs/BUILD-SPEC.md sections 0, 4, 5 and 6. Create the folder layout from section 5 with
placeholder files, .gitignore (env/demo.bicepparam, env/test-users.json, out/, .azure/), MIT
LICENSE, azure.yaml (infra only, no services), infra/main.bicep with targetScope =
'resourceGroup', the environmentName and location parameters, the resourceToken and tags
variables from 6.1 and no resources yet, infra/main.bicepparam with every parameter from
section 6, env/*.example files, and .github/workflows/validate.yml from section 15. Never
put a subscription ID, resource group name, tenant ID or a companion resource name in any file.
```

**Done when:** the tree matches Section 5, `az bicep build` succeeds on `infra/main.bicep` with no resources, and `validate` runs green.

### M1: Discover and reuse

```text
Implement BUILD-SPEC section 4. Write scripts/00-check-prereqs.ps1 (section 6.1 checks) and
scripts/01-discover.ps1 with the discovery order in 4.1, the matrix in 4.2 (one function per
row, each with its fitness check) and the ledger in 4.3. Read the companion azd environment
read-only when COMPANION_REPO_PATH and COMPANION_ENV_NAME are set; otherwise use az graph
query. Stop on multiple candidates. Write REUSE_* values and names/IDs to azd, write
.azure/<env>/reuse-ledger.json, and print the reuse table. Pick APIM_PATH per section 7.4.
Add infra/modules/existing-refs.bicep with existing references and outputs. Unit-test the
decision logic with fixtures (no Azure calls in tests).
```

**Done when:** against the companion environment, discovery reports Foundry, project, models, workspace, Application Insights, private DNS zones, jump box and (if M12 was deployed) APIM as **reuse**, with `APIM_PATH = A`; rerunning gives an identical ledger; tests pass.

### M2: Power Platform network and enterprise policy

```text
Implement BUILD-SPEC sections 7.2 and 7.3: modules/pp-network.bicep (two VNets in ppRegion1
and ppRegion2, delegated subnets, NSGs, peerings to the gateway VNet, private DNS zone links)
and modules/pp-enterprise-policy.bicep or scripts/15-enterprise-policy.ps1. Mark the
delegation name, resource type and API version VERIFY unless confirmed on Learn. The link step
warns about the 30-minute disruption and requires typed confirmation. Record peerings and
DNS links in the reuse ledger.
```

**Done when:** after provisioning, both delegated subnets exist in the right regions, peerings show Connected, the APIM host resolves to a private IP from each delegated VNet (subnet diagnostics), and the policy exists. The link to the environment is recorded as a manual step.

### M3: Private APIM

```text
Implement BUILD-SPEC section 7.4 for all three paths, keyed on APIM_PATH: path A reuses the
internal-mode APIM untouched; path B adds an inbound private endpoint and runs
scripts/10-apim-private.ps1 (consumer check, typed confirmation, ledger before snapshot,
then publicNetworkAccess Disabled); path C creates Standard v2 with outbound VNet integration
and an inbound private endpoint. Reuse the API versions the companion uses for APIM unless a
newer one is required for v2 features, and mark that VERIFY.
```

**Done when:** smoke tests S1 and S2 pass, and for path B the ledger holds the before value of `publicNetworkAccess`.

### M4: Identity and RBAC

```text
Implement BUILD-SPEC sections 7.7 and 7.9: scripts/05-entra-apps.ps1 (gateway app with
assignment required and the test group assigned; connector app with the delegated permission;
no secrets printed or stored) and modules/rbac.bicep for the gatewayAuthMode chosen. Use the
Foundry Agent Consumer role ID from section 3. Record every assignment in the ledger.
```

**Done when:** an operator token for the gateway audience can be acquired; APIM's identity (or the test group, in `userPassthrough`) holds Foundry Agent Consumer on the project.

### M5: Foundry agent API and policies

```text
Implement BUILD-SPEC sections 7.5 and 7.6: apim/openapi/foundry-agent-responses.json,
apim/policies/foundry-agent.xml, modules/apim-foundry-agent-api.bicep and
modules/apim-logging.bicep. Check every policy element and attribute against Microsoft Learn
before writing it. Write scripts/20-ensure-agent.py (reuse the target agent or create a prompt
agent on a reused deployment; VNet reachability check first) and scripts/25-smoke-gateway.py
for S1-S4. Try importing the API as an OpenAI-compatible Responses LLM API; if that isn't
supported for an agent endpoint, use an HTTP API plus the outbound fallback and record it.
```

**Done when:** S3 and S4 pass from the jump box, and within 15 minutes `ApiManagementGatewayLogs` has the call with `userOid` in `TraceRecords` and `ApiManagementGatewayLlmLog` (or the fallback trace) has its tokens.

### M6: Copilot Studio agent and connector

```text
Implement BUILD-SPEC section 8: the connector template and scripts/30-build-connector.ps1,
the solution with the Ask Foundry topic (custom events with IDs only, previous_response_id
carried in a global variable, 429 handling), and scripts/35-import-solution.ps1 (pac solution
import, idempotent). Never write the connector secret to disk. List the manual steps
(paste secret, admin consent, publish to Teams and Microsoft 365 Copilot) in
docs/demo-runbook.md.
```

**Done when:** a test user chats in Teams, signs in to the connector once, gets an answer from the Foundry agent, and the call appears in `fn6b_GatewayCalls` with that user's object ID.

### M7: Telemetry (C1, C4) and the Copilot Studio target

```text
Implement BUILD-SPEC section 7.8: test Copilot Studio telemetry against the reused Application
Insights, and only if it fails, add the dedicated Copilot Studio Application Insights behind a
flag with the exception documented. Confirm C4 spans for the same response IDs using the
companion's fn_FoundrySpans() read-only.
```

**Done when:** `AppEvents` has `foundry.call.start` and `foundry.call.end` for a Teams turn with no message text, or the decision to drop C1 is recorded; C4 spans exist for the same response ID.

### M8: KQL functions

```text
Implement BUILD-SPEC section 10: kql/fn6b_*.kql with header comments, saved through
modules/kql-functions.bicep, and a datatable() fixture test for each in tests/kql/. Confirm
the TraceRecords JSON shape from real rows before parsing it. Every chargeback row carries
AttributionMethod and Confidence.
```

**Done when:** every fixture test passes and `fn6b_Chargeback` returns priced, attributed rows for the M6 traffic.

### M9: Workbook, probes and findings

```text
Implement BUILD-SPEC sections 11 and 12: the workbook (with the optional Method 2 comparison
tab that appears only if fn_Chargeback exists), scripts/60-probe.py (multi-user, multi-turn,
throttling), scripts/70-findings.py (T1-T8 and V1-V10 into out/findings.md) and
scripts/80-export-chargeback.py (cost-center level, no user IDs).
```

**Done when:** the workbook shows per-user cost and 429s, and the findings report records a result for every test and validation item.

### M10: Docs, teardown and polish

```text
Implement BUILD-SPEC sections 13, 14 and 18 and Appendix B: README, docs/architecture.md,
docs/reuse-and-ownership.md, docs/demo-runbook.md, and scripts/99-teardown.ps1 (ledger-driven,
created resources only, children removed from reused resources, typed confirmation, -WhatIf,
never the resource group, never a reused parent). Run the teardown with -WhatIf and paste the
output into the runbook.
```

**Done when:** `99-teardown.ps1 -WhatIf` lists only this environment's resources and children, lists the reused resources it will leave alone, and the README's automated-vs-manual table matches the scripts.

### M11: Phase 2 AI gateway (optional)

```text
Implement BUILD-SPEC section 7.10 as documentation plus the disabled enableModelGateway stub.
Don't deploy anything with the flag off.
```

**Done when:** provisioning with `enableModelGateway = false` creates nothing new, and the README explains C5 and its limits.

---

## 17. Validation items (V1–V10)

| # | What to validate | Why it matters | If it fails |
|---|---|---|---|
| V1 | APIM reads token usage from the Foundry **agent** Responses endpoint once it's imported as a Responses-compatible LLM API: `ApiManagementGatewayLlmLog` rows appear and `llm-token-limit` counts tokens | C3 and per-user enforcement depend on it | Use an HTTP API, read `usage` in an outbound policy for C3, and enforce with `rate-limit-by-key` on calls instead of tokens; record the gap |
| V2 | The agent's reported `usage` covers every model call in a tool loop | Under-counting would undercharge tool-heavy agents | Price from C4 per response ID (`fn6b_Reconciliation`) and use C3 only for attribution |
| V3 | The APIM private host name resolves and connects from **both** delegated subnets | Power Platform can run the call in either region | Fix DNS links or custom DNS forwarding; recheck NSGs and peering |
| V4 | First-run sign-in experience for the custom connector in Teams vs Microsoft 365 Copilot | The demo's user experience | Document it; consider single sign-on options in Copilot Studio (**VERIFY**) |
| V5 | Sampling is 100% for C2 and C3 and nothing drops chargeback rows; who can read traces is agreed | Chargeback must count every call | Fix diagnostics; apply table-level access |
| V6 | `userPassthrough` mode: a connector token for `https://ai.azure.com` works end to end with Foundry Agent Consumer granted to a **group** | Decides between the two identity modes | Use `gatewayAudience` |
| V7 | Copilot Studio telemetry reaches an Application Insights with local auth disabled and private-only ingestion | C1 | Section 7.8 steps 2–3 |
| V8 | No other consumer depended on the reused APIM's public endpoint (path B only) | Disabling public access would break them | Don't disable it; use path C with a new APIM instead |
| V9 | A later `azd provision` of the companion repo leaves this repo's peerings, DNS links and APIM children in place | Running both repos side by side | Re-run this repo's `azd provision` after the companion's, and document the order |
| V10 | Custom connectors in Copilot Studio agents go through the delegated subnet under the enterprise policy (not the public connector infrastructure) | The whole private path | Capture the caller IP at APIM (`CallerIpAddress` must be a delegated subnet address); raise it with Microsoft if not |

---

## 18. What's automated vs manual

| Step | Automated | Manual | Notes |
|---|---|---|---|
| Choose the deployment target (and companion environment) | | Yes | azd values in Section 6.1 |
| Discover and decide reuse vs create | Yes (script 01) | Review the table | Jump box for agent discovery |
| Provision missing resources and children on reused ones | Yes (`azd provision`) | | Anywhere |
| Entra app registrations | Yes (script 05) | Admin consent | |
| Make APIM private (paths B, C) | Yes (script 10) | Typed confirmation after the consumer check | |
| Enterprise policy | Yes (script 15 or Bicep) | Power Platform admin links it to the environment | Up to 30 minutes of instability |
| Ensure the Foundry agent | Yes (script 20) | | Jump box |
| Gateway smoke tests | Yes (script 25) | | Jump box |
| Build connector and import solution | Yes (scripts 30, 35) | Paste the connector secret | |
| Publish the Copilot Studio agent to Teams and Microsoft 365 Copilot | | Yes | Maker portal and Microsoft 365 admin center |
| Test conversations | | Yes | `tests/test-plan.csv` |
| Probes, findings, export | Yes (scripts 60, 70, 80) | Review and sign-off | |
| Model prices and cost centers | Reused from the companion | FinOps enters prices | No defaults |
| Teardown | Yes (script 99) | Unpublish, remove connector, unlink policy | Created resources only; reused resources stay |

---

## 19. Open questions (answer before M3)

| # | Question | Default in this spec |
|---|---|---|
| Q1 | Identity mode: validate a token for a dedicated gateway audience and call Foundry as APIM's identity (`gatewayAudience`), or pass the user's Foundry token through (`userPassthrough`)? | `gatewayAudience` (matches the companion document's policy sketch); test `userPassthrough` as V6 |
| Q2 | Reuse the companion's internal-mode Developer APIM (path A), or create a Standard v2 with a private endpoint (path C) to match the companion document's target design? | Path A when found, because reuse is the goal; note in the README that production uses Standard v2 or Premium v2 |
| Q3 | If Copilot Studio can't send to the private, Entra-only Application Insights, is a dedicated Copilot Studio Application Insights with a documented exception acceptable, or should C1 be dropped? | Ask; don't relax auth without sign-off |
| Q4 | Who may read user-level gateway logs and Copilot Studio events? | Operators and FinOps only |
| Q5 | Which Power Platform environment and region? The delegated VNets must be in that region's Azure pair, which may differ from the Foundry region | United States (eastus + westus) |

---

## Appendix A. `.github/copilot-instructions.md`

```markdown
# Copilot instructions

This repo is a demo of Method 6B: Microsoft 365 Copilot and Teams users reach a private
Microsoft Foundry agent through a Copilot Studio agent, Power Platform virtual network support
and a private APIM that validates the user's token, enforces per-user token limits and logs
user-level usage for chargeback. docs/BUILD-SPEC.md is the source of truth. Read the relevant
section before changing anything, and build one milestone (section 16) at a time.

## Reuse first
- Before creating any Azure resource, check section 4: discover it (azd override, companion
  azd environment, Resource Graph). If it exists and passes its fitness check, reuse it.
  Create it only if it's missing.
- Never change tags or existing settings on a reused resource, except the changes listed in
  section 4.4, and record every change and every child resource in the reuse ledger.
- Never modify the companion repo's files, azd environment, KQL functions or workbook.

## Never invent
- API versions, SDK class or method names, REST fields, policy attributes, log columns, role
  IDs, Graph permission IDs, Power Platform cmdlets, or prices. Confirm them in the installed
  tool or on Microsoft Learn.
- If you can't confirm something, write a `# VERIFY: <what and where to check>` comment (or
  `// VERIFY:` in Bicep and KQL, `<!-- VERIFY: -->` in XML) and use an obvious placeholder.

## Azure and Bicep
- One responsibility per module in infra/modules. Reuse the companion's API versions where
  the same resource type is used.
- infra/main.bicep is resource-group scoped and deploys into AZURE_RESOURCE_GROUP. Never create
  a resource group.
- Tag every resource this repo creates with azd-env-name. Never tag reused resources.
- Output every name and ID that scripts need. Never output secrets.
- Managed identity and Entra auth everywhere. The connector's OAuth client credential is the
  only secret, and it lives only in the Power Platform connection.
- Teardown deletes only what this environment created (tag plus ledger), removes the children
  it added to reused resources, and never deletes the resource group or a reused parent.

## Scripts
- Python 3.11 with type hints, ruff, pytest. PowerShell 7 with Set-StrictMode and
  $ErrorActionPreference = 'Stop'.
- Scripts are idempotent, read settings from `azd env get-values`, and print what they changed.
- Anything that calls the Foundry project endpoint or the APIM gateway must first check it is
  reachable and, if not, exit with "Run this from inside the VNet (jump box, VPN or
  ExpressRoute)".
- Use DefaultAzureCredential. The Foundry data-plane token scope is https://ai.azure.com/.default.
- Never run azd up, azd provision, azd deploy or az ... create without the operator's go-ahead.

## Telemetry and privacy
- Never log prompts, replies, headers or tokens. APIM LLM message logging and Copilot Studio
  "Log conversation details" stay off.
- The user ID used for chargeback comes only from the token APIM validated, never from a
  caller-set header. Never put a user ID in a metric dimension.

## KQL
- Use workspace table names (AppEvents, AppDependencies, AppRequests,
  ApiManagementGatewayLogs, ApiManagementGatewayLlmLog).
- Name functions fn6b_*. Every function file starts with a header comment and has a
  datatable() fixture test.
- Chargeback rows always carry AttributionMethod and Confidence.

## Docs
- Keep README's automated-vs-manual table, docs/demo-runbook.md and
  docs/reuse-and-ownership.md in step with the scripts.
```

## Appendix B. README outline

1. Title, a short "why" paragraph (per-user enforcement and a gateway-verified identity on a fully private path), the architecture diagram and a caption that says what's built and what's reused
2. Method 2 vs Method 6B: when to choose each; link to the companion repo and its `docs/why-method-2.md`
3. What the demo proves and what it doesn't (Section 1)
4. **Reuse and ownership**: how discovery works, the reuse table from a real run, and the teardown order (this repo first)
5. Prerequisites: Azure roles, Power Platform admin, Managed Environment, licenses, test users
6. Quick start (Section 12.2)
7. What's automated vs manual (Section 18)
8. Capture points C1–C6 and how they map to the companion's
9. Per-user enforcement: the policy, how to change limits, what users see on 429
10. Chargeback: the joins, attribution labels, workbook tour
11. Costs and teardown
12. Known limitations, open questions and VERIFY items
13. License

## Appendix C. Sources

**Microsoft Learn: API Management**
- [Connect privately to API Management by using an inbound private endpoint](https://learn.microsoft.com/en-us/azure/api-management/private-endpoint)
- [Use a virtual network to secure inbound or outbound traffic for API Management](https://learn.microsoft.com/en-us/azure/api-management/virtual-network-concepts)
- [Secure your Azure API Management deployment](https://learn.microsoft.com/en-us/azure/api-management/secure-api-management)
- [AI gateway in Azure API Management](https://learn.microsoft.com/en-us/azure/api-management/genai-gateway-capabilities)
- [Import a Microsoft Foundry API](https://learn.microsoft.com/en-us/azure/api-management/azure-ai-foundry-api) and [Import a language model API](https://learn.microsoft.com/en-us/azure/api-management/openai-compatible-llm-api)
- [Limit large language model API token usage (llm-token-limit)](https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy)
- [Emit metrics for consumption of large language model tokens](https://learn.microsoft.com/en-us/azure/api-management/llm-emit-token-metric-policy)
- [Log token usage, prompts, and completions for language model APIs](https://learn.microsoft.com/en-us/azure/api-management/api-management-howto-llm-logs)
- [ApiManagementGatewayLlmLog table](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apimanagementgatewayllmlog)
- [Authenticate and authorize access to LLM APIs](https://learn.microsoft.com/en-us/azure/api-management/api-management-authenticate-authorize-ai-apis)
- [Monitor API Management](https://learn.microsoft.com/en-us/azure/api-management/monitor-api-management)
- [Enforce token limits for models (Foundry)](https://learn.microsoft.com/en-us/azure/foundry/control-plane/how-to-enforce-limits-models)

**Microsoft Learn: Power Platform and Copilot Studio**
- [Microsoft Azure Virtual Network support for Power Platform](https://learn.microsoft.com/en-us/power-platform/admin/vnet-support-overview)
- [Set up virtual network support for Power Platform](https://learn.microsoft.com/en-us/power-platform/admin/vnet-support-setup-configure)
- [Virtual Network support white paper](https://learn.microsoft.com/en-us/power-platform/admin/virtual-network-support-whitepaper)
- [New-SubnetInjectionEnterprisePolicy](https://learn.microsoft.com/en-us/powershell/module/microsoft.powerplatform.enterprisepolicies/new-subnetinjectionenterprisepolicy)
- [Use Virtual Network support for agent calls to private endpoints (Copilot Studio)](https://learn.microsoft.com/en-us/microsoft-copilot-studio/admin-network-isolation-vnet)
- [Agent-level telemetry with Application Insights (Copilot Studio)](https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-bot-framework-composer-capture-telemetry)

**Microsoft Learn: Foundry and Microsoft 365**
- [Configure agent endpoint authorization](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/configure-agent-endpoint-authorization)
- [Set up private networking for Foundry Agent Service](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/virtual-networks)
- [Set up tracing for agents](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/trace-agent-setup)
- [Bring your own model to Foundry Agent Service](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/ai-gateway)
- [Microsoft Copilot Agents usage report](https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/microsoft-365-copilot-agents-new?view=o365-worldwide)
- [Resource group scoped deployments (Azure Developer CLI)](https://learn.microsoft.com/en-us/azure/developer/azure-developer-cli/resource-group-scoped-deployments)

**GitHub**
- [jamesbas/foundry-m365-chargeback](https://github.com/jamesbas/foundry-m365-chargeback) (the Method 2 companion repo this repo reuses)
- [Azure AI Landing Zones: connect Copilot Studio to a private Foundry agent](https://github.com/Azure/AI-Landing-Zones/blob/main/docs/agent-landing-zone/connect-copilot-studio.md)
- [aionic/APIM-Demo](https://github.com/aionic/APIM-Demo) (style reference)

**Companion document**
- *Publishing Microsoft Foundry agents to Microsoft 365 Copilot and Teams: options for a private Foundry deployment*: "Method 6" and "Method 6B". Public summary: the companion repo's [why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md)

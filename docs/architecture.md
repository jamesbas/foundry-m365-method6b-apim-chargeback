# Architecture

Method 6B puts a private APIM back in front of a private Foundry agent. Microsoft 365 Copilot
and Teams users reach the agent through a Copilot Studio agent. Its custom connector calls run
in a Power Platform delegated subnet, and APIM validates each user's token, limits tokens per
user and logs usage for chargeback. Nothing on the path is publicly reachable.

For the design rationale and the trade-offs against Method 2, see
[BUILD-SPEC.md](BUILD-SPEC.md) sections 1 and 2 and the companion's
[why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md).

## Two layers

The pattern has two layers. You can build and prove the first without the second.

| Layer | What it is | Needs | Proves |
|---|---|---|---|
| **Gateway and chargeback** (Azure) | Private APIM with the `foundry-agent` API: user token validation, per-user token limit, logs, `fn6b_*` KQL functions, workbook | An Azure subscription with a private Foundry project and an APIM reachable only privately | G1, G3, G4, G5, G6, G7: tests S1–S4, T3–T8, V1, V2, V5 |
| **Microsoft 365 front end** (Power Platform) | Copilot Studio agent, custom connector, enterprise policy linked to a Managed Environment, delegated subnets | A Power Platform environment **in the same Entra tenant** as the Azure subscription, and a Power Platform admin | G2 and the Teams / Microsoft 365 Copilot experience: tests T1, T2, V3, V4, V7, V10 |

Any client that can get a user token for the gateway app and reach APIM privately can use the
gateway layer: a jump box script (as in this repo's probes), an internal app, or Copilot Studio.
The front end layer adds the Microsoft 365 experience and the Power Platform network path.

## Components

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
      APIM["APIM (private)<br/>validate token, trace, llm-token-limit<br/>C2 gateway log, C3 LLM log"]
      JB["Jump box (reused)"]
    end
    subgraph FDY["Foundry account, public access disabled (reused)"]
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
  JB -- "smoke tests and probes" --> APIM
```

**Created here:** the two delegated VNets (with NSGs), the enterprise policy, VNet peerings and
DNS zone links to the gateway network, the `foundry-agent` API and its children on APIM, the
diagnostic setting for gateway and LLM logs, the role assignment for APIM's managed identity,
the `fn6b_*` functions, the workbook, and two Entra app registrations. Paths B and C also
create a gateway VNet and an APIM private endpoint; path C creates the APIM.

**Reused:** the Foundry account, project, model deployments and agent, the Log Analytics
workspace, Application Insights, private DNS zones, the jump box and (path A) the APIM. See
[reuse-and-ownership.md](reuse-and-ownership.md).

## One turn, end to end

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
  S-->>T: C1 custom event (user ID, conversation ID; no text)
  S->>K: Invoke tool with the user's connection (OAuth sign-in on first use)
  K->>G: POST /foundry-agent/agents/{name}/responses with the user's Entra token (over the VNet)
  G->>G: Validate token, userOid = oid claim, trace, llm-token-limit (counter key = userOid)
  G->>F: Forward (Responses API) as APIM's managed identity, through the Foundry private endpoint
  F->>M: Model call(s), including tool loops
  F-->>T: C4 server-side spans (response ID, tokens)
  F->>G: Response (id, usage, output)
  G-->>T: C2 gateway log (CorrelationId, userOid) + C3 LLM log (tokens, model)
  G->>K: id, status, output_text, usage
  K->>S: Output text and response ID
  S-->>T: C1 custom event (response ID)
  S->>U: Reply
```

## The gateway policy, as built

[apim/policies/foundry-agent.xml](../apim/policies/foundry-agent.xml) runs in this order:

1. **Validate the token** (`validate-azure-ad-token`) for the gateway app's audience. The user's
   `oid` comes only from this validated token, never from a header the caller can set.
2. **Allow list:** 404 for an agent name that isn't in `foundry-agent-allowed-agents`, so the
   gateway can't reach other agents in the project.
3. **No streaming:** 400 for `stream: true` (token limits need actual usage, not estimates).
4. **`gateway-call` trace** with the user's `oid`, the agent name and the identity mode.
5. **`llm-token-limit`** keyed on the `oid`, `tokens-per-minute` from
   `TOKENS_PER_MINUTE_PER_USER` (optional quota from `TOKEN_QUOTA_PER_USER`), with
   `estimate-prompt-tokens="false"`. Over the per-minute limit: 429 with `Retry-After`. Over the
   quota: 403 (Learn).
6. **Call Foundry as APIM's managed identity** (`gatewayAudience` mode, Foundry Agent Consumer
   on the project) and rewrite to
   `/agents/{agentName}/endpoint/protocols/openai/responses?api-version=v1`.
7. **On 200:** a `gateway-usage` trace (response ID, model, input and output tokens, tokens left
   when the call was admitted), then the body is reduced to `id`, `status`, `output_text` and
   `usage` (the raw Foundry response echoes the agent's instructions and tool definitions).

Validation item V1 confirmed that APIM writes `ApiManagementGatewayLlmLog` rows and that
`llm-token-limit` counts real usage on the agent's Responses endpoint, imported as an HTTP API.

## Identity modes

| Mode | Caller's token | APIM to Foundry | Status |
|---|---|---|---|
| `gatewayAudience` (default) | User token for the gateway app (`fm6b-6b-gateway`), requested by the connector app | APIM's managed identity with Foundry Agent Consumer | Built and tested |
| `userPassthrough` | User token for `https://ai.azure.com` | The user's token, passed through; the users' group needs Foundry Agent Consumer | V6 PARTIAL: works at the gateway with a user's token (December 2026); a Copilot Studio connector token isn't tested |

## Networking

| Path | APIM | How the delegated subnets reach it |
|---|---|---|
| A | The companion's Developer APIM in internal VNet mode (reused) | Peering from each delegated VNet to the jump box VNet, plus links from the APIM's private DNS zone |
| B | A reused APIM, made private: inbound private endpoint, then `publicNetworkAccess = Disabled` after a consumer check (`10-apim-private.ps1`) | Peering to a gateway VNet created here, plus links from `privatelink.azure-api.net` |
| C | A new Standard v2 APIM with an inbound private endpoint and outbound VNet integration | As path B; the gateway VNet also peers with the Foundry VNet |

Power Platform needs a delegated subnet in **both** Azure regions of its region (United States:
eastus and westus). Only the connector's API calls use the delegated subnet; its OAuth sign-in
and token traffic don't.

## Capture points and joins

| # | Source | Workspace table | Join key | Holds the user? | Method 2 equivalent |
|---|---|---|---|---|---|
| C1 | Copilot Studio custom events (dropped, Q3: Copilot Studio can't send to the private, Entra-only Application Insights and no relaxed one is created) | `AppEvents` (`foundry.call.*`) | `responseId` | Yes (`User.Id` is the `sub` claim) | None |
| C2 | APIM gateway log and trace | `ApiManagementGatewayLogs` | `CorrelationId` | Yes, from the validated token | None |
| C3 | APIM LLM log | `ApiManagementGatewayLlmLog` | `CorrelationId` | Through C2 | C5, if an AI gateway existed |
| C4 | Foundry server-side traces | `AppDependencies`, `AppRequests` (the companion's `fn_FoundrySpans()`) | Response ID | No | C3 |
| C5 | Phase 2 AI gateway on the agent's model calls ([model-gateway.md](model-gateway.md)) | Not built (`enableModelGateway = false`) | Through Foundry traces | No | — |
| C6 | Copilot Agents usage report | `AgentsUsageReport_CL` (reused) | Agent, date | Adoption only | C2 |

`fn6b_Usage` joins C2 to C3 on `CorrelationId` and to C4 on the response ID.
`fn6b_Chargeback` prices tokens from `ModelPricing_CL`, adds department and cost center from
`UserDirectory_CL`, and labels every row `AttributionMethod = GatewayJwt`, `Confidence = Exact`.
`fn6b_Reconciliation` compares C3 with C4 per response (V2). See
[demo-runbook.md](demo-runbook.md) sections 8 and 9.

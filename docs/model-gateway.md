# Phase 2: an AI gateway on the agent's model calls (C5)

Optional and **not built** by this repo (BUILD-SPEC 7.10). `enableModelGateway` is `false` by
default. With it off, `azd provision` doesn't include the `model-gateway` module at all. With it
on, the module still deploys nothing; `MODEL_GATEWAY_STATUS` points here. This page explains
what C5 adds, how you'd set it up, and its limits.

## Where it sits

APIM can sit in three places around a Foundry agent (from the companion's
[why-method-2.md](https://github.com/jamesbas/foundry-m365-chargeback/blob/main/docs/why-method-2.md)):

| Position | Governs | Sees the user? | In this repo |
|---|---|---|---|
| **In front of the agent** (front door) | Calls from users to the agent: per-user token limits, a gateway-verified identity, edge logging | Yes, from the validated token | **Built** (the `foundry-agent` API, C2 and C3) |
| **Behind the agent, on its model calls** (AI gateway, C5) | Every model call the agent makes: token metrics, per-project or per-agent limits, load balancing and failover, PTU spillover, semantic caching, content safety | **No**: the caller is the Foundry project's managed identity | Documented only (this page) |
| **Behind the agent, on its tool calls** | Calls from the agent to MCP servers and APIs | Only if the tool call carries the user | Not in scope |

The front door counts one request per agent call: the tokens Foundry reports for the whole
response. Validation item V2 checks that this total covers every model call in a tool loop
(`fn6b_Reconciliation` compares it with Foundry's traces). C5 is the only place to **enforce**
limits per model call, or to route calls across deployments.

## What it would add, and what it can't do

**Adds:**

- Token metrics and limits on each model call, inside tool loops too.
- Load balancing and failover across model deployments.
- Semantic caching and content safety.
- One policy point for every agent in the project.

**Limits** (Learn, "Bring your own model to Foundry Agent Service", checked December 2026):

- **No user identity.** The gateway sees the Foundry project's managed identity. Per-user
  enforcement stays at the front door. Learn: "Don't configure the model gateway to receive or
  forward the user's OBO token."
- **Users only through correlation.** A C5 log row can be tied to a user only by correlating
  it with the agent's response, through Foundry's traces. Learn suggests sending the project's
  and the gateway's telemetry to the same Application Insights, but "not every gateway signal
  necessarily appears in Foundry". <!-- VERIFY: which field joins a C5 gateway log row to the agent's response ID (operation ID in a shared Application Insights?) before writing a fn6b_ function for it. -->
- **Prompt agents only.** Connected models and BYOM work with Agents v2 prompt agents, which
  is what this demo uses.
- **Tools that don't work** through a connected model fail with HTTP 400: Grounding with Bing
  Search and Bing Custom Search, image generation, computer use, and agent memory search.
- **Features that don't work** with connected models: Foundry IQ knowledge bases (the Azure AI
  Search tool works), agent optimization, agent memory, synthetic data generation, guardrails,
  real-time audio, and vision decision models.
- **Harder networking.** Connected-model inference comes from the managed Agent Service
  inference plane, not the delegated agent subnet, so the gateway must be reachable from that
  plane. Learn's validated private topology is the
  [cross-region BYOM through API Management sample](https://github.com/microsoft-foundry/foundry-samples/tree/main/infrastructure/infrastructure-setup-bicep/16-private-network-standard-agent-apim-setup/extensions/byom-cross-region).
  Custom routing, peering, firewall and NSG rules are yours to configure.

## How you'd set it up (manual, not automated here)

1. **Gateway API.** Put the model deployments behind an APIM API: imported from Foundry, or
   as a language model API. Make it reachable from the Agent Service inference plane, as
   above. Add `llm-token-limit` or `llm-emit-token-metric` keyed on what the gateway can see,
   for example the agent or project, never the user.
2. **Authentication.** Prefer the project's managed identity:
   1. Enable a system- or user-assigned identity on the Foundry project.
   2. In APIM, validate its token with `validate-azure-ad-token`: the audience set in the
      Foundry connection, and the identity's application ID in `client-application-ids`.
   3. Or use an APIM subscription key.
3. **Foundry model connection.** In the Foundry portal: **Connections > Add connection > Model >
   API Management**, with the gateway's base URL only; Foundry appends the route. Or deploy
   one of the Bicep templates in the
   [foundry-samples `01-connections`](https://github.com/microsoft-foundry/foundry-samples/tree/main/infrastructure/infrastructure-setup-bicep/01-connections)
   folder:
   - category `ApiManagement` for APIM;
   - category `ModelGateway` for another gateway.
4. **Agent.** Create a prompt agent version whose model is `<connection-name>/<model-name>`,
   or point a new demo agent at it. To compare, keep the current agent on a direct deployment.
5. **Check:** the gateway's logs show the agent's model calls, and Foundry traces still show
   the response.

## How it would fit the chargeback

If C5 used the same APIM, its rows would land in the same `ApiManagementGatewayLogs` and
`ApiManagementGatewayLlmLog` tables, under a different API. They don't enter this repo's
chargeback:

- `fn6b_GatewayCalls` reads only `ApiId == "foundry-agent"`.
- `fn6b_Usage` joins tokens to those calls on `CorrelationId`.

Per-user chargeback stays exact either way. C5 would add a per-model-call view and limits
that aren't per user.

## Teardown

Nothing to remove: this repo creates no C5 resources. If you build a gateway or a Foundry model
connection by hand, remove it by hand. `99-teardown.ps1` deletes only what this environment's
ledger and tags record.

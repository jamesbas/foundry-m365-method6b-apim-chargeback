// model-gateway.bicep (BUILD-SPEC 7.10): Phase 2 stub for an AI gateway on the Foundry agent's own
// model calls (capture point C5). Documentation only, by design: this module declares no resources.
// main.bicep calls it only when enableModelGateway = true, so with the flag off (the default) it
// isn't even part of the deployment. With the flag on it deploys nothing and returns where to find
// the setup guide (docs/model-gateway.md).
//
// Why it isn't built here: the gateway would see the Foundry project's managed identity, not the
// user; it links to users only through traces; connected models don't support some Foundry features;
// and private networking needs the gateway reachable from the managed Agent Service inference plane
// (Learn: "Bring your own model to Foundry Agent Service", checked December 2026). The guide covers
// the setup (a Foundry model connection of category ApiManagement or ModelGateway) and these limits.

@description('Status for the MODEL_GATEWAY_STATUS output.')
output status string = 'documentation-only: see docs/model-gateway.md (BUILD-SPEC 7.10)'

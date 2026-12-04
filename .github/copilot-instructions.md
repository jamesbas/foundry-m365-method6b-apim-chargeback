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

# Reuse and ownership

This repo runs next to the Method 2 companion repo and reuses the Azure resources it created
(BUILD-SPEC section 4). It finds them first, creates only what's missing, and records every
child it adds to a reused resource so teardown can remove exactly those.

**Teardown order:** tear down **this repo first**, then the companion repo. The companion's
teardown deletes the Foundry account, workspace and APIM this repo depends on.

## Discovery (`scripts/01-discover.ps1`)

Run `scripts/00-check-prereqs.ps1` first. Then run `scripts/01-discover.ps1` from anywhere, or
from the jump box to include the Foundry agent row (the project endpoint is private).

Discovery is read-only against Azure, Entra and the companion repo. It resolves every row of the
reuse matrix (BUILD-SPEC 4.2) in this order and stops at the first hit:

1. An explicit value in this repo's azd environment (an operator override, for example
   `azd env set APIM_NAME <name>`).
2. The companion's azd environment, read with `azd env get-values` when `COMPANION_REPO_PATH`
   and `COMPANION_ENV_NAME` are set. Never written.
3. Azure Resource Graph in `AZURE_RESOURCE_GROUP` (and `COMPANION_RESOURCE_GROUP` if set):
   resources tagged `demo = foundry-m365-publish-chargeback` first, then any of the right type.
4. Nothing found: the row is marked **create**.

A found resource is reused only if it passes its fitness check. If a row finds more than one
candidate, a resource fails its fitness check, or the Power Platform VNet ranges overlap an
existing VNet, discovery **stops and writes nothing**. Set an override, fix the resource, or
rerun with `-AllowCreateOnUnfit` to create a new one instead.

When it doesn't stop, discovery:

- writes `REUSE_<RESOURCE>=true|false`, names, IDs and `APIM_PATH` to this repo's azd
  environment, printing every key it changes;
- writes the reuse ledger, `.azure/<env>/reuse-ledger.json` (git-ignored);
- prints the reuse table: resource, decision, source, ID.

Rerunning with no change in Azure changes nothing: same azd values, byte-identical ledger. A
value discovery wrote on an earlier run isn't treated as an operator override; change it with
`azd env set` and it becomes one.

## The reuse ledger

```json
{
  "schemaVersion": 1,
  "environmentName": "<azd environment>",
  "apimPath": "A",
  "resources": [
    {
      "key": "apim",
      "label": "API Management",
      "decision": "reused",
      "source": "companion",
      "resourceId": "/subscriptions/.../service/<name>",
      "name": "<name>",
      "owner": "reused",
      "detail": "...",
      "before": { "publicNetworkAccess": "...", "apiIds": [], "loggers": [], "diagnostics": [] }
    }
  ],
  "azdValues": { "APIM_PATH": "A" },
  "children": []
}
```

- `decision` is `reused`, `create`, `skip`, `manual` or `none`. `source` is `override`,
  `companion`, `resourceGraph`, `dataPlane`, `previousRun`, `entra`, `thisEnvironment` or `new`.
- `before` is the snapshot of every property this repo may change on a reused resource: APIM
  public network access, APIs, private endpoint connections, loggers and diagnostics; DNS zone
  VNet links; VNet peerings; `fn6b_*` functions in the workspace. It's taken on the first run
  and **never overwritten**, so teardown can compare against the state before this repo touched
  anything.
- `children` holds everything later milestones add to a reused parent. Discovery keeps these
  entries untouched. Each entry has at least `parentResourceId`, `childId`, `type` and `source`
  (what added it). A reused resource with children shows as `changed` in the reuse table.

| Child type | Added by | Parent |
|---|---|---|
| `vnetPeering` | `azd provision` (postprovision hook) | Gateway VNet (path A: the companion's jump box VNet) |
| `privateDnsZoneLink` | `azd provision` (postprovision hook) | APIM private DNS zone (path A) |
| `powerPlatformPolicyLink` | `scripts/15-enterprise-policy.ps1 -Link` (also sets `ENTERPRISE_POLICY_LINKED=true`, so `azd provision` skips the linked policy); removed by `-Unlink` | Enterprise policy (the link lives in Power Platform) |
| `apimPrivateEndpoint` | `azd provision`, path B | Reused APIM (the private endpoint itself is created here and tagged) |
| `settingChange` (`publicNetworkAccess`, with `before` and `after`) | `scripts/10-apim-private.ps1`, path B, recorded before the change | Reused APIM |
| `roleAssignment` (with `role`) | `azd provision` (postprovision hook), from `modules/rbac.bicep` | Reused Foundry project, Application Insights or workspace |
| `entraApplication` (with `displayName`, `appId`) | `scripts/05-entra-apps.ps1` | The tenant. Entra objects can't carry the `azd-env-name` tag, so the ledger (and the app tag `foundry-m365-method6b:<env>`) is how teardown finds them |
| `entraAppRoleAssignment` | `scripts/05-entra-apps.ps1` | The assigned principal (the test user group, which is not owned, or an operator) |
| `apimNamedValue`, `apimBackend`, `apimApi` | `azd provision` (postprovision hook), from `modules/apim-foundry-agent-api.bicep` | Reused APIM. The API's policy, operation and API diagnostics go with the API |
| `apimLogger`, `apimDiagnostic` | `azd provision`, from `modules/apim-logging.bicep`, only when the reused APIM lacks them | Reused APIM |
| `diagnosticSetting` | `azd provision`, from `modules/apim-logging.bicep` | Reused APIM (sends only categories no existing setting already sends to the workspace) |
| `savedSearch` | `azd provision`, from `modules/kql-functions.bicep` | Reused workspace (`fn6b_*` functions only; the companion's `fn_*` are never touched) |

Role assignments that already exist are never redeclared: ARM rejects a second assignment of the
same role to the same principal at the same scope. Discovery reads the assignments at each
target scope (including inherited ones) and writes `RBAC_*` values: `create`, `exists` (granted
by someone else, usually the companion, and left alone) or `notNeeded`. Assignments this repo
made carry the description `foundry-m365-method6b:<env>`, so later runs keep managing them.

### Changes to reused resources beyond BUILD-SPEC 4.4 (operator decision)

Paths B and C create a gateway VNet here for the APIM private endpoint (decided before M0). To
make it work, they add children that section 4.4 doesn't list. Each one is a ledger child:

| Reused resource | Child | Path | Why |
|---|---|---|---|
| Foundry VNet | Peering with the gateway VNet | C | APIM's outbound integration reaches the Foundry private endpoint |
| Foundry private DNS zones | Links to the gateway VNet | C | APIM resolves the Foundry endpoint privately |
| Jump box VNet | Peering with the gateway VNet | B, C | Smoke tests S1, S3 and S4 from the jump box |

The `privatelink.azure-api.net` zone and its link to the jump box VNet are created here, so
they aren't ledger children. Path A adds none of these.

The chargeback workbook (`WORKBOOK_ID`) is also created here, as its own resource tagged with
`azd-env-name`. It points at the reused workspace but isn't a child of it, and the companion's
workbook is never edited.

`azd provision` won't start until discovery has written the ledger (preprovision hook).

**Companion re-provision (V9).** In December 2026, a full `azd provision` of the companion, which
re-deploys its VNets and APIM, left every ledger child in place: peerings, DNS zone links, the
API with its policy, named values, backend, loggers and diagnostics. If a later companion change
ever removes one, rerun this repo's `azd provision`; `scripts/70-findings.py` reports V9 as FAIL
with the missing children.

Resources this environment created carry its `azd-env-name` tag. On a rerun, discovery reports
them as `create` with source `thisEnvironment` (so `azd provision` keeps managing them) and
leaves them out of the address overlap check; it never reuses them as someone else's.

## Who owns what

| Owner | Meaning | Teardown |
|---|---|---|
| `reused` | Found by discovery (usually the companion's) | Left alone; only this repo's children are removed |
| `this repo` | Created here, tagged `azd-env-name = <this environment>` | Deleted |
| `not owned` | The resource group, the test user group | Never deleted |

## Allowed changes to reused resources (BUILD-SPEC 4.4)

| Reused resource | What this repo may add or change |
|---|---|
| Foundry account and project | Nothing at the control plane. A Foundry Agent Consumer role assignment for APIM's managed identity |
| APIM | The `foundry-agent` API with its operation and policy, `foundry-agent-*` named values, a backend, loggers and diagnostics it lacks, a diagnostic setting for gateway and LLM logs; path B only, an inbound private endpoint and `publicNetworkAccess = Disabled` after the consumer check |
| Private DNS zones | VNet links to the delegated VNets |
| Foundry VNet and jump box VNet | Peerings with the delegated VNets (and, paths B and C, the gateway VNet) |
| Log Analytics workspace | `fn6b_*` saved functions; missing reference tables. Never the companion's tables or `fn_*` functions |
| Application Insights | Nothing; APIM's logger only writes to it. Copilot Studio (C1) can't send to it because local auth and public ingestion are off, and by decision Q3 no relaxed Copilot Studio Application Insights is created (BUILD-SPEC 7.8 step 2 isn't used) |

Tags on reused resources are never changed.

## Teardown (`scripts/99-teardown.ps1`)

Tear down **this repo first**, then the companion. Preview first:

```powershell
./scripts/99-teardown.ps1 -WhatIf
```

The script builds its plan from the ledger and from the resources in `AZURE_RESOURCE_GROUP`
tagged **both** `azd-env-name = <environment>` and `demo = foundry-m365-method6b`, so another azd
project with the same environment name is never touched. The rules are in
`scripts/lib/teardown.py` and tested in `tests/test_teardown.py`:

1. **Manual first.** Unpublish or delete the Copilot Studio agent, remove the custom connector
   and its connections, and have a Power Platform admin run
   `./scripts/15-enterprise-policy.ps1 -Unlink`. While the ledger shows a link, the enterprise
   policy, the delegated VNets and their NSGs are held back.
2. **Plan and confirm.** Shows the children it will remove, the created resources it will
   delete, what it holds back and why, the Entra apps, local files with user IDs, and every
   reused resource it leaves alone. Then asks you to type the environment name (`-Force` skips
   all prompts).
3. **Children on reused resources,** in this order: role assignments, diagnostic settings, the
   `foundry-agent` API (its operation, policy and API diagnostics go with it), APIM diagnostics
   and loggers it added, the backend, named values, `fn6b_*` functions, DNS zone links, VNet
   peerings. The API goes before the named values its policy uses. Each removal also removes
   the ledger entry.
4. **APIM public access (path B only).** Asks whether to restore the recorded value (or pass
   `-RestoreApimPublicAccess`). The default leaves APIM private and keeps everything it needs to
   stay reachable: the private endpoint, the gateway VNet and its NSGs, the
   `privatelink.azure-api.net` zone and links, and the peerings and DNS links to the gateway
   VNet. A private-only APIM with no endpoint is unreachable. If script 10 never disabled public
   access, there's nothing to keep and they're all removed.
5. **Created resources,** in dependency order: workbook, reference tables, enterprise policy,
   private endpoints, a created APIM (path C; purged after deletion), DNS zone links and zones,
   VNets, NSGs, a Copilot Studio Application Insights, model deployments. A tagged resource that
   the ledger records as reused is never deleted; it's reported as a conflict.
6. **A created agent** (`TARGET_AGENT_CREATED=true`): deleted through the Foundry data plane,
   only if its `createdBy` metadata names this environment, so this step needs the VNet. A
   reused agent is never deleted.
7. **Entra apps** (`<namePrefix>-6b-gateway`, `<namePrefix>-6b-connector`) after a separate
   confirmation, or kept with `-KeepEntraApps`. An app is deleted only if it carries the tag
   `foundry-m365-method6b:<environment>`, because script 05 adopts an existing app of the same
   name. Their app role assignments go with them. Deleted apps stay recoverable in Entra for 30
   days.
8. **Verify.** Reports anything planned that still exists, and each reused resource's state.
   For APIM, it compares public network access and the API list with the ledger's before
   snapshot. Deletes local `out/` files that contain user IDs. Exits 1 if anything planned
   remains.

It never deletes the resource group, a reused resource, or anything that neither the ledger
nor both tags mark as this environment's.

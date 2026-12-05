// kql-functions.bicep (BUILD-SPEC 10): every function in kql/functions.json saved in the reused
// workspace as a saved search with a function alias. Names start with fn6b_ so they never collide
// with the companion's fn_* functions. loadTextContent() needs a compile-time constant path, so
// each file is listed below; tests/test_kql_manifest.py keeps the list, the manifest and the files
// in step. Each saved search is a child of the reused workspace and goes in the reuse ledger.
// API version: the companion repo's.

@description('Name of the reused Log Analytics workspace.')
param logAnalyticsWorkspaceName string

@description('azd environment name, used in the saved search tags.')
param environmentName string

var manifest = loadJsonContent('../../kql/functions.json')
var queries = {
  fn6b_GatewayCalls: loadTextContent('../../kql/fn6b_GatewayCalls.kql')
  fn6b_GatewayTokens: loadTextContent('../../kql/fn6b_GatewayTokens.kql')
  fn6b_StudioEvents: loadTextContent('../../kql/fn6b_StudioEvents.kql')
  fn6b_AgentRuns: loadTextContent('../../kql/fn6b_AgentRuns.kql')
  fn6b_Usage: loadTextContent('../../kql/fn6b_Usage.kql')
  fn6b_Chargeback: loadTextContent('../../kql/fn6b_Chargeback.kql')
  fn6b_Reconciliation: loadTextContent('../../kql/fn6b_Reconciliation.kql')
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logAnalyticsWorkspaceName
}

resource functions 'Microsoft.OperationalInsights/workspaces/savedSearches@2023-09-01' = [
  for f in manifest.functions: {
    parent: workspace
    name: f.name
    properties: {
      category: 'Foundry M365 Method 6B'
      displayName: f.name
      functionAlias: f.name
      functionParameters: empty(f.parameters) ? null : f.parameters
      query: queries[f.name]
      version: 2
      tags: [
        { name: 'azd-env-name', value: environmentName }
      ]
    }
  }
]

@description('Saved searches added to the reused workspace, for the reuse ledger.')
output ledgerChildren array = [
  for f in manifest.functions: {
    childId: '${workspace.id}/savedSearches/${f.name}'
    parentResourceId: workspace.id
    type: 'savedSearch'
  }
]

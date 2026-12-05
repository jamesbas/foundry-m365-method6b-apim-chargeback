// existing-refs.bicep (BUILD-SPEC 4.2 and 7.1): `existing` references to the resources discovery
// decided to reuse, so their names, IDs and endpoints become deployment outputs. Declares nothing
// new and changes nothing. Deployed at the reused resources' resource group (main.bicep scope).
// API versions are the ones the companion repo uses for the same resource types.
// Outputs are names, IDs and endpoints only; never keys or connection strings.

@description('Reused Foundry account name.')
param foundryAccountName string

@description('Reused Foundry project name.')
param foundryProjectName string

@description('Reused Log Analytics workspace name. Empty when the workspace is created here.')
param logAnalyticsWorkspaceName string = ''

@description('Reused Application Insights name. Empty when it is created here.')
param applicationInsightsName string = ''

@description('Reused APIM name. Empty for path C (created here).')
param apimName string = ''

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: foundryAccountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' existing = {
  parent: account
  name: foundryProjectName
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = if (!empty(logAnalyticsWorkspaceName)) {
  name: logAnalyticsWorkspaceName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = if (!empty(applicationInsightsName)) {
  name: applicationInsightsName
}

resource apim 'Microsoft.ApiManagement/service@2024-05-01' existing = if (!empty(apimName)) {
  name: apimName
}

output foundryAccountId string = account.id
output foundryProjectId string = project.id
// Same format as the companion's projectEndpoint output.
output foundryProjectEndpoint string = 'https://${account.name}.services.ai.azure.com/api/projects/${project.name}'
output logAnalyticsWorkspaceId string = empty(logAnalyticsWorkspaceName) ? '' : workspace.id
output logAnalyticsCustomerId string = empty(logAnalyticsWorkspaceName) ? '' : workspace!.properties.customerId
output applicationInsightsId string = empty(applicationInsightsName) ? '' : appInsights.id
output apimId string = empty(apimName) ? '' : apim.id
output apimGatewayHost string = empty(apimName) ? '' : replace(apim!.properties.gatewayUrl, 'https://', '')
@description('Object ID of the reused APIM system-assigned identity, for role assignments (M4).')
output apimPrincipalId string = empty(apimName) ? '' : (apim!.identity.?principalId ?? '')

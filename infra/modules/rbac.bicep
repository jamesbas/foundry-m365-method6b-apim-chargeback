// rbac.bicep (BUILD-SPEC 7.9): role assignments on reused scopes, deployed at their resource group.
// Discovery decides each one (grant* parameters): an assignment that already exists, for example
// one the companion repo made, is skipped, because ARM rejects a second assignment of the same role
// to the same principal at the same scope. Every assignment made here carries the description
// foundry-m365-method6b:<environment> and is reported in ledgerChildren (BUILD-SPEC 4.3).
// Role definition IDs: Foundry Agent Consumer from BUILD-SPEC section 3; the others read with
// `az role definition list --name '<role>'` (BUILD-SPEC 7.9).
// API version: the companion repo's for role assignments.

@description('Role assignment description: foundry-m365-method6b:<environmentName>.')
param assignmentDescription string

@description('Reused Foundry account and project.')
param foundryAccountName string
param foundryProjectName string

@description('Reused Application Insights name. Empty: no metrics publisher grant.')
param applicationInsightsName string = ''

@description('Reused Log Analytics workspace name. Empty: no operator grants.')
param logAnalyticsWorkspaceName string = ''

@description('Object ID of the APIM system-assigned identity. Empty: no APIM grants yet.')
param apimPrincipalId string = ''

@description('gatewayAudience: APIM identity -> Foundry Agent Consumer on the project.')
param grantApimAgentConsumer bool

@description('APIM identity -> Monitoring Metrics Publisher on Application Insights (APIM logger, 7.6).')
param grantApimMetricsPublisher bool

@description('userPassthrough: test user group -> Foundry Agent Consumer on the project.')
param grantGroupAgentConsumer bool

@description('Test user group object ID.')
param testUserGroupId string = ''

@description('Operators that still need Log Analytics Reader on the workspace (discovery filtered out existing grants).')
param operatorPrincipalIds array = []

var foundryAgentConsumer = 'eed3b665-ab3a-47b6-8f48-c9382fb1dad6'
var monitoringMetricsPublisher = '3913510d-42f4-4e42-8a64-420c390055eb'
var logAnalyticsReader = '73c42c96-874c-492b-b04d-ab87d138a893'

var doApimAgent = grantApimAgentConsumer && !empty(apimPrincipalId)
var doApimMetrics = grantApimMetricsPublisher && !empty(apimPrincipalId) && !empty(applicationInsightsName)
var doGroupAgent = grantGroupAgentConsumer && !empty(testUserGroupId)
var operators = empty(logAnalyticsWorkspaceName) ? [] : operatorPrincipalIds

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: foundryAccountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' existing = {
  parent: account
  name: foundryProjectName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = if (!empty(applicationInsightsName)) {
  name: applicationInsightsName
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = if (!empty(logAnalyticsWorkspaceName)) {
  name: logAnalyticsWorkspaceName
}

var apimAgentName = guid(project.id, apimPrincipalId, foundryAgentConsumer)
var apimMetricsName = guid(appInsights.id, apimPrincipalId, monitoringMetricsPublisher)
var groupAgentName = guid(project.id, testUserGroupId, foundryAgentConsumer)

resource apimAgent 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (doApimAgent) {
  name: apimAgentName
  scope: project
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryAgentConsumer)
    principalId: apimPrincipalId
    principalType: 'ServicePrincipal'
    description: assignmentDescription
  }
}

resource apimMetrics 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (doApimMetrics) {
  name: apimMetricsName
  scope: appInsights
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', monitoringMetricsPublisher)
    principalId: apimPrincipalId
    principalType: 'ServicePrincipal'
    description: assignmentDescription
  }
}

resource groupAgent 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (doGroupAgent) {
  name: groupAgentName
  scope: project
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryAgentConsumer)
    principalId: testUserGroupId
    principalType: 'Group'
    description: assignmentDescription
  }
}

// Operators can be users or groups, so principalType is left to ARM.
resource operatorReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for id in operators: {
    name: guid(workspace.id, id, logAnalyticsReader)
    scope: workspace
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', logAnalyticsReader)
      principalId: id
      description: assignmentDescription
    }
  }
]

var assignmentsPath = 'providers/Microsoft.Authorization/roleAssignments'
var apimAgentChild = doApimAgent
  ? [{ childId: '${project.id}/${assignmentsPath}/${apimAgentName}', parentResourceId: project.id, type: 'roleAssignment', role: 'Foundry Agent Consumer' }]
  : []
var apimMetricsChild = doApimMetrics
  ? [{ childId: '${appInsights.id}/${assignmentsPath}/${apimMetricsName}', parentResourceId: appInsights.id, type: 'roleAssignment', role: 'Monitoring Metrics Publisher' }]
  : []
var groupAgentChild = doGroupAgent
  ? [{ childId: '${project.id}/${assignmentsPath}/${groupAgentName}', parentResourceId: project.id, type: 'roleAssignment', role: 'Foundry Agent Consumer' }]
  : []
var operatorChildren = [
  for id in operators: {
    childId: '${workspace.id}/${assignmentsPath}/${guid(workspace.id, id, logAnalyticsReader)}'
    parentResourceId: workspace.id
    type: 'roleAssignment'
    role: 'Log Analytics Reader'
  }
]

@description('Role assignments made here on reused scopes, for the reuse ledger.')
output ledgerChildren array = concat(apimAgentChild, apimMetricsChild, groupAgentChild, operatorChildren)

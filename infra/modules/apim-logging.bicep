// apim-logging.bicep (BUILD-SPEC 7.6): logging for the foundry-agent API, reusing what a reused
// APIM already has (the companion's M12 APIM has the Application Insights logger, the azuremonitor
// logger and diagnostic, and a diagnostic setting for GatewayLogs). Discovery decides each piece.
// - Application Insights logger: managed identity (connection string plus identityClientId
//   SystemAssigned; local auth is off on the reused Application Insights). APIM's identity holds
//   Monitoring Metrics Publisher on it (modules/rbac.bicep, or the companion's grant).
// - The built-in azuremonitor logger and diagnostic: ARM doesn't create them, and without them no
//   gateway rows arrive (companion M12).
// - API diagnostics for foundry-agent: 100% sampling, verbosity information (trace records), W3C
//   correlation, 0 body bytes. The azuremonitor one turns on LLM logs with no requests or responses
//   settings, so prompt and completion messages aren't logged.
// - A diagnostic setting to the reused workspace (resource-specific tables) for only the
//   categories no other setting already sends there: Azure Monitor rejects a second setting that
//   sends the same category to the same workspace, and a companion setting is never replaced.
// API versions: the companion repo's (2024-05-01), except the API azuremonitor diagnostic.

@description('APIM instance name.')
param apimName string

@description('API to add diagnostics to.')
param apiName string

@description('Reused Application Insights resource ID.')
param applicationInsightsId string

@description('Name of an Application Insights logger on the APIM that already targets applicationInsightsId. Empty: create one.')
param existingAppInsightsLoggerName string = ''

@description('Name for the Application Insights logger created here.')
param appInsightsLoggerName string

@description('Create the built-in azuremonitor logger (false when the APIM has it).')
param createAzureMonitorLogger bool

@description('Create the service-level azuremonitor diagnostic (false when the APIM has it).')
param createAzureMonitorDiagnostic bool

@description('Reused Log Analytics workspace resource ID.')
param logAnalyticsWorkspaceId string

@description('Name of the diagnostic setting created here.')
param diagnosticSettingName string

@description('Categories the diagnostic setting sends (GatewayLogs, GatewayLlmLogs). Empty: no setting.')
param diagnosticCategories array

@description('True when the APIM is reused: the children made here go in the reuse ledger.')
param apimIsReused bool

resource apim 'Microsoft.ApiManagement/service@2024-05-01' existing = {
  name: apimName
}

resource api 'Microsoft.ApiManagement/service/apis@2024-05-01' existing = {
  parent: apim
  name: apiName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: last(split(applicationInsightsId, '/'))
  scope: resourceGroup(split(applicationInsightsId, '/')[2], split(applicationInsightsId, '/')[4])
}

var createAppInsightsLogger = empty(existingAppInsightsLoggerName)

resource appInsightsLogger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = if (createAppInsightsLogger) {
  parent: apim
  name: appInsightsLoggerName
  properties: {
    loggerType: 'applicationInsights'
    description: 'Application Insights with the APIM managed identity (Method 6B).'
    resourceId: applicationInsightsId
    credentials: {
      connectionString: appInsights.properties.ConnectionString
      identityClientId: 'SystemAssigned'
    }
  }
}

var appInsightsLoggerId = createAppInsightsLogger
  ? appInsightsLogger.id
  : '${apim.id}/loggers/${existingAppInsightsLoggerName}'

resource azureMonitorLogger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = if (createAzureMonitorLogger) {
  parent: apim
  name: 'azuremonitor'
  properties: {
    loggerType: 'azureMonitor'
    description: 'Resource logs through the diagnostic setting (ApiManagementGatewayLogs).'
  }
}

var azureMonitorLoggerId = '${apim.id}/loggers/azuremonitor'

resource azureMonitorDiagnostic 'Microsoft.ApiManagement/service/diagnostics@2024-05-01' = if (createAzureMonitorDiagnostic) {
  parent: apim
  name: 'azuremonitor'
  properties: {
    loggerId: azureMonitorLoggerId
    verbosity: 'information'
    logClientIp: true
    sampling: {
      samplingType: 'fixed'
      percentage: 100
    }
    frontend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
    backend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
  }
  dependsOn: [
    azureMonitorLogger
  ]
}

resource apiAppInsightsDiagnostic 'Microsoft.ApiManagement/service/apis/diagnostics@2024-05-01' = {
  parent: api
  name: 'applicationinsights'
  properties: {
    loggerId: appInsightsLoggerId
    alwaysLog: 'allErrors'
    httpCorrelationProtocol: 'W3C'
    verbosity: 'information'
    metrics: true
    sampling: {
      samplingType: 'fixed'
      percentage: 100
    }
    frontend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
    backend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
  }
}

// largeLanguageModel is in Bicep's type catalog from 2024-06-01-preview (2024-05-01 doesn't have
// it); this module uses 2024-10-01-preview. With logs enabled and no requests or responses
// settings, prompt and completion messages aren't logged: test T7 passed on
// ApiManagementGatewayLlmLog (December 2026).
resource apiAzureMonitorDiagnostic 'Microsoft.ApiManagement/service/apis/diagnostics@2024-10-01-preview' = {
  parent: api
  name: 'azuremonitor'
  properties: {
    loggerId: azureMonitorLoggerId
    verbosity: 'information'
    logClientIp: true
    sampling: {
      samplingType: 'fixed'
      percentage: 100
    }
    frontend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
    backend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
    largeLanguageModel: {
      logs: 'enabled'
    }
  }
  dependsOn: [
    azureMonitorDiagnostic
  ]
}

resource diagnosticSetting 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(diagnosticCategories)) {
  name: diagnosticSettingName
  scope: apim
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      for category in diagnosticCategories: {
        category: category
        enabled: true
      }
    ]
  }
}

var loggerChildren = concat(
  createAppInsightsLogger ? [{ childId: appInsightsLogger.id, parentResourceId: apim.id, type: 'apimLogger' }] : [],
  createAzureMonitorLogger ? [{ childId: azureMonitorLoggerId, parentResourceId: apim.id, type: 'apimLogger' }] : [],
  createAzureMonitorDiagnostic
    ? [{ childId: '${apim.id}/diagnostics/azuremonitor', parentResourceId: apim.id, type: 'apimDiagnostic' }]
    : []
)
var settingChildren = empty(diagnosticCategories)
  ? []
  : [
      {
        childId: '${apim.id}/providers/Microsoft.Insights/diagnosticSettings/${diagnosticSettingName}'
        parentResourceId: apim.id
        type: 'diagnosticSetting'
      }
    ]

@description('Children added to a reused APIM, for the reuse ledger. API diagnostics go with the API.')
output ledgerChildren array = apimIsReused ? concat(loggerChildren, settingChildren) : []

// workbook.bicep (BUILD-SPEC 11): workbooks/method6b-chargeback.workbook.json as a new shared Azure
// Monitor workbook on the reused workspace. Never edits the companion's workbook. Its queries call
// the fn6b_* saved functions (modules/kql-functions.bicep). Placeholders in the JSON:
// __WORKSPACE_ID__ (fallbackResourceIds) and __METHOD2__ (the hidden Method2 parameter that shows
// the Method 2 vs 6B tab only when the companion's fn_Chargeback exists).
// API version: the companion repo's.

@description('Region of the workbook.')
param location string

@description('Tags for resources this repo creates.')
param tags object

@description('Resource ID of the reused Log Analytics workspace.')
param workspaceId string

@description('azd environment name, used for the workbook name and display name.')
param environmentName string

@description('True when the companion\'s fn_Chargeback exists in the workspace (from discovery).')
param method2Available bool

var serializedData = replace(
  replace(loadTextContent('../../workbooks/method6b-chargeback.workbook.json'), '__WORKSPACE_ID__', workspaceId),
  '__METHOD2__',
  method2Available ? 'true' : 'false'
)

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, environmentName, 'method6b-chargeback-workbook')
  location: location
  tags: tags
  kind: 'shared'
  properties: {
    displayName: 'Method 6B chargeback (${environmentName})'
    category: 'workbook'
    sourceId: workspaceId
    serializedData: serializedData
    version: '1.0'
  }
}

output id string = workbook.id

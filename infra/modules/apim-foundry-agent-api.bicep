// apim-foundry-agent-api.bicep (BUILD-SPEC 7.5): the foundry-agent API, its backend, named values
// and policy, on a reused APIM (paths A and B) or the one created here (path C).
// - The API is an HTTP API imported from apim/openapi/foundry-agent-responses.json (one operation,
//   POST /agents/{agentName}/responses). ARM has no "language model API" type: Learn's
//   OpenAI-compatible import is a portal flow that configures a chat completions endpoint, not an
//   agent's Responses endpoint. So LLM logs and llm-token-limit on this API are tested in M5 (V1),
//   and the policy's outbound fallback trace carries the tokens either way.
// - Named values and the backend are prefixed foundry-agent- so they can't collide with ones that
//   already exist on a reused APIM. None hold secrets.
// - tokenQuotaPerUser > 0 adds token-quota and token-quota-period to llm-token-limit.
// API versions: the companion repo's (2024-05-01).

@description('APIM instance name.')
param apimName string

@description('Foundry project endpoint: https://<account>.services.ai.azure.com/api/projects/<project>.')
param projectEndpoint string

@description('Audience the gateway accepts: the gateway app ID (gatewayAudience) or https://ai.azure.com (userPassthrough).')
param audience string

@allowed([
  'gatewayAudience'
  'userPassthrough'
])
param authMode string

@description('Agent names the gateway allows, comma separated.')
param allowedAgents string

@minValue(1)
param tokensPerMinutePerUser int

@minValue(0)
param tokenQuotaPerUser int = 0

@allowed([
  'Hourly'
  'Daily'
  'Weekly'
  'Monthly'
  'Yearly'
])
param tokenQuotaPeriod string = 'Daily'

@description('True when the APIM is reused: the children made here go in the reuse ledger.')
param apimIsReused bool

resource apim 'Microsoft.ApiManagement/service@2024-05-01' existing = {
  name: apimName
}

var namedValueSettings = concat(
  [
    { name: 'foundry-agent-tenant-id', value: tenant().tenantId }
    { name: 'foundry-agent-audience', value: audience }
    { name: 'foundry-agent-allowed-agents', value: allowedAgents }
    { name: 'foundry-agent-tpm-per-user', value: string(tokensPerMinutePerUser) }
    { name: 'foundry-agent-auth-mode', value: authMode }
  ],
  tokenQuotaPerUser > 0
    ? [
        { name: 'foundry-agent-token-quota', value: string(tokenQuotaPerUser) }
        { name: 'foundry-agent-token-quota-period', value: tokenQuotaPeriod }
      ]
    : []
)

resource namedValues 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = [
  for nv in namedValueSettings: {
    parent: apim
    name: nv.name
    properties: {
      displayName: nv.name
      value: nv.value
      secret: false
    }
  }
]

resource backend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'foundry-agent-project'
  properties: {
    description: 'Foundry project data plane, reached through its private endpoint (Method 6B).'
    url: projectEndpoint
    protocol: 'http'
  }
}

resource api 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'foundry-agent'
  properties: {
    displayName: 'Foundry agent (Method 6B)'
    description: 'Calls the Foundry agent Responses endpoint for Microsoft 365 Copilot and Teams users. Identity comes from the Entra token, not a subscription key.'
    path: 'foundry-agent'
    protocols: [
      'https'
    ]
    subscriptionRequired: false
    apiType: 'http'
    format: 'openapi+json'
    value: loadTextContent('../../apim/openapi/foundry-agent-responses.json')
  }
}

var policyXml = loadTextContent('../../apim/policies/foundry-agent.xml')
var quotaAttributes = 'token-quota="{{foundry-agent-token-quota}}" token-quota-period="{{foundry-agent-token-quota-period}}" '

resource apiPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: api
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: tokenQuotaPerUser > 0
      ? replace(policyXml, 'estimate-prompt-tokens="false"', '${quotaAttributes}estimate-prompt-tokens="false"')
      : policyXml
  }
  dependsOn: [
    namedValues
    backend
  ]
}

var namedValueChildren = [
  for nv in namedValueSettings: {
    childId: '${apim.id}/namedValues/${nv.name}'
    parentResourceId: apim.id
    type: 'apimNamedValue'
  }
]

output apiName string = api.name

@description('Children added to a reused APIM, for the reuse ledger, in creation order.')
output ledgerChildren array = apimIsReused
  ? concat(namedValueChildren, [
      { childId: backend.id, parentResourceId: apim.id, type: 'apimBackend' }
      { childId: api.id, parentResourceId: apim.id, type: 'apimApi' }
    ])
  : []

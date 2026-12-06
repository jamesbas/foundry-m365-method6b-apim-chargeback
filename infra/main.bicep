// Composition root for the Method 6B demo (BUILD-SPEC sections 6 and 7.1).
// Resource-group scoped: deploys into the existing resource group in AZURE_RESOURCE_GROUP
// (BUILD-SPEC 6.1). Never declare or create a resource group here.
// Reused resources are referenced with `existing` (modules/existing-refs.bicep, M1); created ones
// are modules behind a condition from discovery. Every Section 6 parameter is declared now so
// main.bicepparam compiles; the linter reports them as unused until each milestone wires them up.
targetScope = 'resourceGroup'

@minLength(1)
@description('azd environment name. Used in the azd-env-name tag and resourceToken. Must differ from the companion repo\'s environment name (scripts/00-check-prereqs.ps1 checks it).')
param environmentName string

@minLength(1)
@description('Region for resources created here that aren\'t region-pinned. Default: the Foundry account\'s region.')
param location string

@minLength(2)
@maxLength(12)
@description('Short prefix for resources created here, for example <namePrefix>-6b-gateway.')
param namePrefix string = 'fm6b'

@description('Resource group of the companion\'s resources when it differs from AZURE_RESOURCE_GROUP (same subscription). Empty means the same resource group.')
param companionResourceGroup string = ''

@description('Reused Foundry account name, from discovery. Empty means create (vendored template 19).')
param foundryAccountName string = ''

@description('Reused Foundry project name, from discovery.')
param foundryProjectName string = ''

@description('Model deployments the target agent needs, from discovery. Missing ones are created with the companion\'s model parameters.')
param requiredModelDeployments array = []

@description('The Foundry agent the gateway fronts, from discovery.')
param targetAgentName string = ''

@description('Reused APIM name, from discovery. Empty means path C (create).')
param apimName string = ''

@allowed([
  ''
  'A'
  'B'
  'C'
])
@description('APIM path from discovery (BUILD-SPEC 7.4). Never set by hand unless discovery is wrong. Empty until scripts/01-discover.ps1 runs.')
param apimPath string = ''

// SKU names StandardV2 and PremiumV2: Bicep's type catalog (Microsoft.ApiManagement/service
// @2025-09-01-preview); the resource provider also accepts both on 2024-05-01 (December 2026).
@description('Path C only: SKU of the APIM created here.')
param apimSku string = 'StandardV2'

@description('Path C only: APIM publisher email. Set it in the azd environment, never in the repo.')
param apimPublisherEmail string = ''

// Learn ("Integrate an Azure API Management instance with a private virtual network for outbound
// connections", December 2026): the subnet is delegated to Microsoft.Web/serverFarms (Standard v2)
// or Microsoft.ApiManagement/service (Premium v2), minimum /27, recommended /24.
@description('Path C only: subnet prefix for Standard v2 outbound VNet integration, in a VNet that can reach the Foundry private endpoint. Empty means auto.')
param apimOutboundSubnetPrefix string = ''

@description('Power Platform region of the environment. Drives the Azure region pair.')
param powerPlatformGeo string = 'unitedstates'

@description('First Azure region of the Power Platform region (BUILD-SPEC 3).')
param ppRegion1 string = 'eastus'

@description('Second Azure region of the Power Platform region (BUILD-SPEC 3).')
param ppRegion2 string = 'westus'

@description('Address space of the delegated VNet in ppRegion1. Must not overlap the Foundry VNet, the jump box VNet or ppVnet2Prefix (discovery checks).')
param ppVnet1Prefix string = '10.251.0.0/24'

@description('Address space of the delegated VNet in ppRegion2.')
param ppVnet2Prefix string = '10.252.0.0/24'

// Learn ("Virtual Network support overview", Estimating subnet size, checked December 2026): plan
// 25 to 30 IPs per production environment and 6 to 10 per sandbox or developer one, plus the 5 each
// subnet reserves, against the block's total size. A /27 (32) fits one sandbox or developer
// environment (10 + 5); a production environment needs a /26 (30 + 5 = 35). Set
// PP_SUBNET_PREFIX_LENGTH before the first provision: changing a delegated subnet's range later
// needs Microsoft Support. Both delegated subnets must have the same size.
@description('Prefix length of each delegated subnet.')
param ppSubnetPrefixLength int = 27

@allowed([
  'gatewayAudience'
  'userPassthrough'
])
@description('gatewayAudience: APIM validates a token for the gateway app and calls Foundry as its managed identity. userPassthrough: APIM validates and forwards the user\'s https://ai.azure.com token (V6).')
param gatewayAuthMode string = 'gatewayAudience'

@minValue(1)
@description('llm-token-limit tokens per minute per user oid. Low on purpose so test T3 can trip it.')
param tokensPerMinutePerUser int = 2000

@minValue(0)
@description('llm-token-limit token quota per user oid. 0 disables the quota attributes.')
param tokenQuotaPerUser int = 0

// Values from the llm-token-limit Learn page.
@allowed([
  'Hourly'
  'Daily'
  'Weekly'
  'Monthly'
  'Yearly'
])
@description('llm-token-limit token-quota-period. Used only when tokenQuotaPerUser > 0.')
param tokenQuotaPeriod string = 'Daily'

@description('Entra object ID of the test user group, from discovery or override.')
param testUserGroupId string = ''

@description('Entra object IDs of operators who read logs and run scripts.')
param operatorPrincipalIds array = []

@description('Deploy a jump box only when discovery finds none and there is no VPN or ExpressRoute.')
param deployJumpbox bool = false

@description('Phase 2 AI gateway stub on the agent\'s model calls (C5, BUILD-SPEC 7.10). Off by default.')
param enableModelGateway bool = false

@description('Log Analytics retention in days. Only used if the workspace is created here; a reused workspace keeps its own.')
param logRetentionDays int = 30

@description('Reused Log Analytics workspace resource ID, from discovery. Empty means create (modules/observability.bicep).')
param logAnalyticsWorkspaceId string = ''

@description('Reused Application Insights resource ID, from discovery. Empty means create.')
param applicationInsightsId string = ''

@description('VNet that holds the APIM private IP or private endpoint, from discovery (path A: the APIM VNet). The delegated VNets peer with it.')
param gatewayVnetId string = ''

@description('APIM private IP (path A) or private endpoint IP, from discovery. The delegated subnets\' NSGs allow 443 to it.')
param apimPrivateIpAddress string = ''

@description('APIM private DNS zone resource ID, from discovery (path A: <apim-name>.azure-api.net). Linked to the delegated VNets.')
param apimDnsZoneId string = ''

@description('Create the Power Platform delegated network (false only when discovery reused delegated subnets).')
param deployPpNetwork bool = true

@description('Create the enterprise policy (false only when discovery reused one).')
param deployEnterprisePolicy bool = true

@description('Reused delegated VNets and subnets, from discovery. Used only when deployPpNetwork is false.')
param ppVnet1Id string = ''
param ppSubnet1Id string = ''
param ppVnet2Id string = ''
param ppSubnet2Id string = ''

@description('Reused enterprise policy ID, from discovery. Used only when deployEnterprisePolicy is false.')
param enterprisePolicyId string = ''

@description('Paths B and C: address space of the gateway VNet created here for the APIM private endpoint (and path C outbound integration). Must not overlap other VNets (discovery checks).')
param gatewayVnetPrefix string = '10.253.0.0/24'

@description('Reused Foundry VNet, from discovery. Path C peers the gateway VNet with it.')
param foundryVnetId string = ''

@description('Reused Foundry private DNS zone IDs, comma separated, from discovery. Path C links them to the gateway VNet.')
param foundryDnsZoneIds string = ''

@description('Reused jump box VNet, from discovery. Paths B and C peer it with the gateway VNet for the smoke tests.')
param jumpboxVnetId string = ''

@description('From discovery: grant APIM\'s identity Foundry Agent Consumer (false when it already has it, or in userPassthrough mode).')
param rbacApimAgentConsumer bool = false

@description('From discovery: grant APIM\'s identity Monitoring Metrics Publisher on Application Insights (false when it already has it).')
param rbacApimMetricsPublisher bool = false

@description('From discovery: grant the test user group Foundry Agent Consumer (userPassthrough mode only).')
param rbacGroupAgentConsumer bool = false

@description('From discovery: operators that still need Log Analytics Reader on the workspace.')
param rbacOperatorPrincipalIds array = []

@description('gatewayAudience mode: the audience APIM accepts, the gateway app ID (ENTRA_GATEWAY_AUDIENCE from scripts/05-entra-apps.ps1; v2 tokens carry it in aud).')
param gatewayAudience string = ''

@description('From discovery: an Application Insights logger on the APIM that already targets the reused Application Insights. Empty: create one.')
param apimAppInsightsLoggerName string = ''

@description('From discovery: create the built-in azuremonitor logger (false when the APIM has it).')
param apimCreateAzureMonitorLogger bool = true

@description('From discovery: create the service-level azuremonitor diagnostic (false when the APIM has it).')
param apimCreateAzureMonitorDiagnostic bool = true

@description('From discovery: the companion\'s fn_Chargeback exists, so the workbook shows the Method 2 vs 6B tab.')
param companionFnChargeback bool = false

@description('From discovery: diagnostic setting categories no existing setting already sends to the workspace.')
param apimDiagnosticCategories array = [
  'GatewayLogs'
  'GatewayLlmLogs'
]

var resourceToken = toLower(uniqueString(resourceGroup().id, environmentName, 'method6b'))

// Only on resources this repo creates; never on reused resources (BUILD-SPEC 4.3, 6.1).
var tags = { 'azd-env-name': environmentName, demo: 'foundry-m365-method6b' }

// Reused resources live in the companion's resource group when it differs (BUILD-SPEC 6).
var reuseResourceGroupName = empty(companionResourceGroup) ? resourceGroup().name : companionResourceGroup

// Names, IDs and endpoints of the reused resources (BUILD-SPEC 7.1). Deployed only when discovery
// found the Foundry account and project; nothing in it creates or changes a resource.
module existingRefs 'modules/existing-refs.bicep' = if (!empty(foundryAccountName) && !empty(foundryProjectName)) {
  name: 'existing-refs-${resourceToken}'
  scope: resourceGroup(reuseResourceGroupName)
  params: {
    foundryAccountName: foundryAccountName
    foundryProjectName: foundryProjectName
    logAnalyticsWorkspaceName: empty(logAnalyticsWorkspaceId) ? '' : last(split(logAnalyticsWorkspaceId, '/'))
    applicationInsightsName: empty(applicationInsightsId) ? '' : last(split(applicationInsightsId, '/'))
    // Path C's APIM is created here (apimNew), not in the reuse resource group.
    apimName: apimPath == 'C' ? '' : apimName
  }
}

// Private APIM (BUILD-SPEC 7.4). Path A reuses an internal-mode APIM untouched: nothing below runs.
// Paths B and C get a gateway VNet created here with the inbound private endpoint; path C also
// creates the APIM. scripts/10-apim-private.ps1 disables public access afterwards.
var privateEndpointPath = apimPath == 'B' || apimPath == 'C'

module gatewayNetwork 'modules/gateway-network.bicep' = if (privateEndpointPath) {
  name: 'gateway-network-${resourceToken}'
  params: {
    namePrefix: namePrefix
    resourceToken: resourceToken
    tags: tags
    location: location
    gatewayVnetPrefix: gatewayVnetPrefix
    createOutboundSubnet: apimPath == 'C'
    apimOutboundSubnetPrefix: apimOutboundSubnetPrefix
    apimSku: apimSku
    foundryVnetId: apimPath == 'C' ? foundryVnetId : ''
    foundryDnsZoneIds: apimPath == 'C' && !empty(foundryDnsZoneIds) ? split(foundryDnsZoneIds, ',') : []
    jumpboxVnetId: jumpboxVnetId
  }
}

module apimNew 'modules/apim-new.bicep' = if (apimPath == 'C') {
  name: 'apim-new-${resourceToken}'
  params: {
    name: 'apim-${namePrefix}-6b-${resourceToken}'
    location: location
    tags: tags
    sku: apimSku
    publisherEmail: apimPublisherEmail
    outboundSubnetId: gatewayNetwork.?outputs.outboundSubnetId ?? ''
  }
}

var reusedApimId = empty(apimName)
  ? ''
  : resourceId(subscription().subscriptionId, reuseResourceGroupName, 'Microsoft.ApiManagement/service', apimName)
var apimId = apimPath == 'C' ? (apimNew.?outputs.id ?? '') : reusedApimId

module apimPrivateEndpoint 'modules/apim-private-endpoint.bicep' = if (privateEndpointPath) {
  name: 'apim-pe-${resourceToken}'
  params: {
    name: 'pe-${namePrefix}-6b-apim-${resourceToken}'
    location: location
    tags: tags
    apimId: apimId
    subnetId: gatewayNetwork.?outputs.peSubnetId ?? ''
    privateDnsZoneId: gatewayNetwork.?outputs.apimZoneId ?? ''
  }
}

// Where the delegated VNets send their traffic: path A from discovery, paths B and C from above.
var effectiveGatewayVnetId = privateEndpointPath ? (gatewayNetwork.?outputs.vnetId ?? '') : gatewayVnetId
var effectiveApimAddress = privateEndpointPath ? (gatewayNetwork.?outputs.peSubnetPrefix ?? '') : apimPrivateIpAddress
var effectiveApimDnsZoneId = privateEndpointPath ? (gatewayNetwork.?outputs.apimZoneId ?? '') : apimDnsZoneId

// Power Platform delegated network (BUILD-SPEC 7.2): two VNets, delegated subnets, NSGs, peerings
// with the gateway VNet and links from the APIM private DNS zone.
module ppNetwork 'modules/pp-network.bicep' = if (deployPpNetwork) {
  name: 'pp-network-${resourceToken}'
  params: {
    namePrefix: namePrefix
    resourceToken: resourceToken
    tags: tags
    ppRegion1: ppRegion1
    ppRegion2: ppRegion2
    ppVnet1Prefix: ppVnet1Prefix
    ppVnet2Prefix: ppVnet2Prefix
    ppSubnetPrefixLength: ppSubnetPrefixLength
    gatewayVnetId: effectiveGatewayVnetId
    apimPrivateIpAddress: effectiveApimAddress
    apimDnsZoneId: effectiveApimDnsZoneId
    gatewayIsReused: !privateEndpointPath
  }
}

var reusedPpNetworks = [
  { id: ppVnet1Id, subnetId: ppSubnet1Id, subnetName: last(split(ppSubnet1Id, '/')) }
  { id: ppVnet2Id, subnetId: ppSubnet2Id, subnetName: last(split(ppSubnet2Id, '/')) }
]
var ppVirtualNetworks = ppNetwork.?outputs.virtualNetworks ?? reusedPpNetworks

// Enterprise policy (BUILD-SPEC 7.3). Linking it to the environment is manual (script 15 -Link).
module enterprisePolicy 'modules/pp-enterprise-policy.bicep' = if (deployEnterprisePolicy && (deployPpNetwork || !empty(ppSubnet1Id))) {
  name: 'pp-enterprise-policy-${resourceToken}'
  params: {
    name: 'ep-${namePrefix}-6b-${resourceToken}'
    location: powerPlatformGeo
    tags: tags
    virtualNetworks: ppVirtualNetworks
  }
}

// Role assignments on reused scopes (BUILD-SPEC 7.9). Discovery leaves out grants that already exist.
var apimPrincipalId = apimPath == 'C' ? (apimNew.?outputs.principalId ?? '') : (existingRefs.?outputs.apimPrincipalId ?? '')

module rbac 'modules/rbac.bicep' = if (!empty(foundryAccountName) && !empty(foundryProjectName)) {
  name: 'rbac-${resourceToken}'
  scope: resourceGroup(reuseResourceGroupName)
  params: {
    assignmentDescription: 'foundry-m365-method6b:${environmentName}'
    foundryAccountName: foundryAccountName
    foundryProjectName: foundryProjectName
    applicationInsightsName: empty(applicationInsightsId) ? '' : last(split(applicationInsightsId, '/'))
    logAnalyticsWorkspaceName: empty(logAnalyticsWorkspaceId) ? '' : last(split(logAnalyticsWorkspaceId, '/'))
    apimPrincipalId: apimPrincipalId
    grantApimAgentConsumer: gatewayAuthMode == 'gatewayAudience' && rbacApimAgentConsumer
    grantApimMetricsPublisher: rbacApimMetricsPublisher
    grantGroupAgentConsumer: gatewayAuthMode == 'userPassthrough' && rbacGroupAgentConsumer
    testUserGroupId: testUserGroupId
    operatorPrincipalIds: rbacOperatorPrincipalIds
  }
}

// The foundry-agent API and its logging (BUILD-SPEC 7.5, 7.6). Deployed once the agent and the
// audience are known: TARGET_AGENT_NAME (scripts/20-ensure-agent.py or discovery from the VNet)
// and, in gatewayAudience mode, ENTRA_GATEWAY_AUDIENCE (scripts/05-entra-apps.ps1).
// A user token for https://ai.azure.com is a v1 token with aud https://ai.azure.com and
// scp user_impersonation; validate-azure-ad-token accepted it in the V6 test (December 2026).
var effectiveAudience = gatewayAuthMode == 'userPassthrough' ? 'https://ai.azure.com' : gatewayAudience
var effectiveApimName = apimPath == 'C' ? (apimNew.?outputs.name ?? '') : apimName
var apimResourceGroupName = apimPath == 'C' ? resourceGroup().name : reuseResourceGroupName
var deployAgentApi = !empty(apimPath) && !empty(foundryAccountName) && !empty(foundryProjectName) && !empty(targetAgentName) && !empty(effectiveAudience)

module agentApi 'modules/apim-foundry-agent-api.bicep' = if (deployAgentApi) {
  name: 'apim-agent-api-${resourceToken}'
  scope: resourceGroup(apimResourceGroupName)
  params: {
    apimName: effectiveApimName
    projectEndpoint: existingRefs.?outputs.foundryProjectEndpoint ?? ''
    audience: effectiveAudience
    authMode: gatewayAuthMode
    allowedAgents: targetAgentName
    tokensPerMinutePerUser: tokensPerMinutePerUser
    tokenQuotaPerUser: tokenQuotaPerUser
    tokenQuotaPeriod: tokenQuotaPeriod
    apimIsReused: apimPath != 'C'
  }
}

module apimLogging 'modules/apim-logging.bicep' = if (deployAgentApi && !empty(applicationInsightsId) && !empty(logAnalyticsWorkspaceId)) {
  name: 'apim-logging-${resourceToken}'
  scope: resourceGroup(apimResourceGroupName)
  params: {
    apimName: effectiveApimName
    apiName: agentApi.?outputs.apiName ?? 'foundry-agent'
    applicationInsightsId: applicationInsightsId
    existingAppInsightsLoggerName: apimPath == 'C' ? '' : apimAppInsightsLoggerName
    appInsightsLoggerName: '${namePrefix}-6b-appinsights'
    createAzureMonitorLogger: apimPath == 'C' || apimCreateAzureMonitorLogger
    createAzureMonitorDiagnostic: apimPath == 'C' || apimCreateAzureMonitorDiagnostic
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    diagnosticSettingName: 'foundry-m365-method6b-${environmentName}'
    diagnosticCategories: apimPath == 'C' ? ['GatewayLogs', 'GatewayLlmLogs'] : apimDiagnosticCategories
    apimIsReused: apimPath != 'C'
  }
  dependsOn: [
    rbac
  ]
}

// Saved KQL functions (BUILD-SPEC 10) in the reused workspace: fn6b_GatewayCalls from M6, the rest
// in M8. Children of the reused workspace, recorded in the ledger.
module kqlFunctions 'modules/kql-functions.bicep' = if (!empty(logAnalyticsWorkspaceId)) {
  name: 'kql-functions-${resourceToken}'
  scope: resourceGroup(split(logAnalyticsWorkspaceId, '/')[4])
  params: {
    logAnalyticsWorkspaceName: last(split(logAnalyticsWorkspaceId, '/'))
    environmentName: environmentName
  }
}
// Method 6B chargeback workbook (BUILD-SPEC 11): created here, tagged, on the reused workspace.
module workbook 'modules/workbook.bicep' = if (!empty(logAnalyticsWorkspaceId)) {
  name: 'workbook-${resourceToken}'
  params: {
    location: location
    tags: tags
    workspaceId: logAnalyticsWorkspaceId
    environmentName: environmentName
    method2Available: companionFnChargeback
  }
  dependsOn: [
    kqlFunctions
  ]
}

// Outputs become azd values (BUILD-SPEC 7.1). Each falls back to the value discovery passed in, so
// a provision writes back what discovery wrote. Never output secrets or connection strings.
// Phase 2 AI gateway on the agent's model calls (C5, BUILD-SPEC 7.10): documentation only. With the
// flag off (default) this module isn't deployed; with it on, it deploys nothing and points to
// docs/model-gateway.md.
module modelGateway 'modules/model-gateway.bicep' = if (enableModelGateway) {
  name: 'model-gateway-${resourceToken}'
}

output APIM_PATH string = apimPath
output MODEL_GATEWAY_STATUS string = modelGateway.?outputs.status ?? 'disabled'
output WORKBOOK_ID string = workbook.?outputs.id ?? ''
output TARGET_AGENT_NAME string = targetAgentName
output FOUNDRY_PROJECT_ENDPOINT string = existingRefs.?outputs.foundryProjectEndpoint ?? ''
output LOG_ANALYTICS_WORKSPACE_ID string = existingRefs.?outputs.logAnalyticsWorkspaceId ?? logAnalyticsWorkspaceId
output LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID string = existingRefs.?outputs.logAnalyticsCustomerId ?? ''
output APPLICATIONINSIGHTS_ID string = existingRefs.?outputs.applicationInsightsId ?? applicationInsightsId
output APIM_NAME string = apimPath == 'C' ? (apimNew.?outputs.name ?? '') : apimName
output APIM_ID string = apimId
output APIM_GATEWAY_HOST string = apimPath == 'C' ? (apimNew.?outputs.gatewayHost ?? '') : (existingRefs.?outputs.apimGatewayHost ?? '')
output APIM_PRINCIPAL_ID string = apimPath == 'C' ? (apimNew.?outputs.principalId ?? '') : (existingRefs.?outputs.apimPrincipalId ?? '')
output GATEWAY_VNET_ID string = effectiveGatewayVnetId
@description('Path A: the APIM private IP. Paths B and C: the private endpoint subnet prefix.')
output APIM_PRIVATE_IP string = effectiveApimAddress
output APIM_DNS_ZONE_ID string = effectiveApimDnsZoneId
output APIM_PRIVATE_ENDPOINT_ID string = apimPrivateEndpoint.?outputs.id ?? ''
output PP_VNET1_ID string = ppVirtualNetworks[0].id
output PP_SUBNET1_ID string = ppVirtualNetworks[0].subnetId
output PP_VNET2_ID string = ppVirtualNetworks[1].id
output PP_SUBNET2_ID string = ppVirtualNetworks[1].subnetId
output ENTERPRISE_POLICY_ID string = enterprisePolicy.?outputs.id ?? enterprisePolicyId
// JSON array of { childId, parentResourceId, type } that the postprovision hook appends to the
// reuse ledger (scripts/lib/provision-hooks.ps1). Path B's private endpoint connects to a reused APIM.
var apimPrivateEndpointChildren = apimPath == 'B'
  ? [
      {
        childId: apimPrivateEndpoint.?outputs.id ?? ''
        parentResourceId: apimId
        type: 'apimPrivateEndpoint'
      }
    ]
  : []
output LEDGER_CHILDREN string = string(concat(
  ppNetwork.?outputs.ledgerChildren ?? [],
  gatewayNetwork.?outputs.ledgerChildren ?? [],
  rbac.?outputs.ledgerChildren ?? [],
  agentApi.?outputs.ledgerChildren ?? [],
  apimLogging.?outputs.ledgerChildren ?? [],
  kqlFunctions.?outputs.ledgerChildren ?? [],
  apimPrivateEndpointChildren
))

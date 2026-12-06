// Parameters for infra/main.bicep (BUILD-SPEC section 6).
// azd compiles this file with the azd environment values in the process environment, so every
// value can be overridden per environment with `azd env set <NAME> <value>`; the second argument
// of readEnvironmentVariable() is the spec default. scripts/01-discover.ps1 (M1) writes most of
// these values. Never put a subscription ID, resource group name, tenant ID or a companion
// resource name in this file.
using './main.bicep'

param environmentName = readEnvironmentVariable('AZURE_ENV_NAME')
param location = readEnvironmentVariable('AZURE_LOCATION')
param namePrefix = readEnvironmentVariable('NAME_PREFIX', 'fm6b')
param companionResourceGroup = readEnvironmentVariable('COMPANION_RESOURCE_GROUP', '')

// Reused Foundry estate, from discovery (BUILD-SPEC 4.2).
param foundryAccountName = readEnvironmentVariable('FOUNDRY_ACCOUNT_NAME', '')
param foundryProjectName = readEnvironmentVariable('FOUNDRY_PROJECT_NAME', '')
// JSON array, written by discovery.
param requiredModelDeployments = json(readEnvironmentVariable('REQUIRED_MODEL_DEPLOYMENTS', '[]'))
param targetAgentName = readEnvironmentVariable('TARGET_AGENT_NAME', '')

// APIM (BUILD-SPEC 7.4). APIM_PATH is written by discovery.
param apimName = readEnvironmentVariable('APIM_NAME', '')
param apimPath = readEnvironmentVariable('APIM_PATH', '')
param apimSku = readEnvironmentVariable('APIM_SKU', 'StandardV2')
param apimPublisherEmail = readEnvironmentVariable('APIM_PUBLISHER_EMAIL', '')
param apimOutboundSubnetPrefix = readEnvironmentVariable('APIM_OUTBOUND_SUBNET_PREFIX', '')

// Power Platform network (BUILD-SPEC 7.2).
param powerPlatformGeo = readEnvironmentVariable('POWER_PLATFORM_GEO', 'unitedstates')
param ppRegion1 = readEnvironmentVariable('PP_REGION1', 'eastus')
param ppRegion2 = readEnvironmentVariable('PP_REGION2', 'westus')
param ppVnet1Prefix = readEnvironmentVariable('PP_VNET1_PREFIX', '10.251.0.0/24')
param ppVnet2Prefix = readEnvironmentVariable('PP_VNET2_PREFIX', '10.252.0.0/24')
param ppSubnetPrefixLength = int(readEnvironmentVariable('PP_SUBNET_PREFIX_LENGTH', '27'))

// Identity and per-user enforcement (BUILD-SPEC 7.5, 7.7).
param gatewayAuthMode = readEnvironmentVariable('GATEWAY_AUTH_MODE', 'gatewayAudience')
param tokensPerMinutePerUser = int(readEnvironmentVariable('TOKENS_PER_MINUTE_PER_USER', '2000'))
param tokenQuotaPerUser = int(readEnvironmentVariable('TOKEN_QUOTA_PER_USER', '0'))
param tokenQuotaPeriod = readEnvironmentVariable('TOKEN_QUOTA_PERIOD', 'Daily')

param testUserGroupId = readEnvironmentVariable('TEST_USER_GROUP_ID', '')
// JSON array of Entra object IDs, for example: azd env set OPERATOR_PRINCIPAL_IDS '["<object ID>"]'
param operatorPrincipalIds = json(readEnvironmentVariable('OPERATOR_PRINCIPAL_IDS', '[]'))

param deployJumpbox = bool(readEnvironmentVariable('DEPLOY_JUMPBOX', 'false'))
param enableModelGateway = bool(readEnvironmentVariable('ENABLE_MODEL_GATEWAY', 'false'))
// Only used if the workspace is created here (BUILD-SPEC 6: "inherited").
param logRetentionDays = int(readEnvironmentVariable('LOG_RETENTION_DAYS', '30'))
// Reused observability, from discovery. Empty means create.
param logAnalyticsWorkspaceId = readEnvironmentVariable('LOG_ANALYTICS_WORKSPACE_ID', '')
param applicationInsightsId = readEnvironmentVariable('APPLICATIONINSIGHTS_ID', '')

// Gateway side of the Power Platform network, from discovery (BUILD-SPEC 7.2, 7.4).
param gatewayVnetId = readEnvironmentVariable('GATEWAY_VNET_ID', '')
param apimPrivateIpAddress = readEnvironmentVariable('APIM_PRIVATE_IP', '')
param apimDnsZoneId = readEnvironmentVariable('APIM_DNS_ZONE_ID', '')
// Discovery sets REUSE_* to true only when it found someone else's resource to reuse.
// ENTERPRISE_POLICY_LINKED (scripts/15-enterprise-policy.ps1 -Link, or discovery from the ledger):
// Power Platform rejects any update to a linked policy (EnterprisePolicyUpdateNotAllowed), so
// provision leaves this repo's own policy as it is until -Unlink.
param deployPpNetwork = readEnvironmentVariable('REUSE_PP_NETWORK', 'false') != 'true'
param deployEnterprisePolicy = readEnvironmentVariable('REUSE_ENTERPRISE_POLICY', 'false') != 'true' && readEnvironmentVariable('ENTERPRISE_POLICY_LINKED', 'false') != 'true'
param ppVnet1Id = readEnvironmentVariable('PP_VNET1_ID', '')
param ppSubnet1Id = readEnvironmentVariable('PP_SUBNET1_ID', '')
param ppVnet2Id = readEnvironmentVariable('PP_VNET2_ID', '')
param ppSubnet2Id = readEnvironmentVariable('PP_SUBNET2_ID', '')
param enterprisePolicyId = readEnvironmentVariable('ENTERPRISE_POLICY_ID', '')

// Paths B and C (BUILD-SPEC 7.4): the gateway VNet created here, and the reused VNets and zones it
// connects to, from discovery.
param gatewayVnetPrefix = readEnvironmentVariable('GATEWAY_VNET_PREFIX', '10.253.0.0/24')
param foundryVnetId = readEnvironmentVariable('FOUNDRY_VNET_ID', '')
param foundryDnsZoneIds = readEnvironmentVariable('FOUNDRY_DNS_ZONE_IDS', '')
param jumpboxVnetId = readEnvironmentVariable('JUMPBOX_VNET_ID', '')

// Role assignments (BUILD-SPEC 7.9). Discovery writes RBAC_* = create | exists | notNeeded, and the
// operators that still need Log Analytics Reader; grants that already exist are never redeclared.
param rbacApimAgentConsumer = readEnvironmentVariable('RBAC_APIM_AGENT_CONSUMER', 'notNeeded') == 'create'
param rbacApimMetricsPublisher = readEnvironmentVariable('RBAC_APIM_METRICS_PUBLISHER', 'notNeeded') == 'create'
param rbacGroupAgentConsumer = readEnvironmentVariable('RBAC_GROUP_AGENT_CONSUMER', 'notNeeded') == 'create'
param rbacOperatorPrincipalIds = json(readEnvironmentVariable('RBAC_OPERATOR_READER_IDS', '[]'))

// foundry-agent API and logging (BUILD-SPEC 7.5, 7.6). ENTRA_GATEWAY_AUDIENCE comes from
// scripts/05-entra-apps.ps1; the APIM_* logging values from discovery.
param gatewayAudience = readEnvironmentVariable('ENTRA_GATEWAY_AUDIENCE', '')
param apimAppInsightsLoggerName = readEnvironmentVariable('APIM_APPINSIGHTS_LOGGER_NAME', '')
param apimCreateAzureMonitorLogger = readEnvironmentVariable('APIM_CREATE_AZUREMONITOR_LOGGER', 'true') == 'true'
param apimCreateAzureMonitorDiagnostic = readEnvironmentVariable('APIM_CREATE_AZUREMONITOR_DIAGNOSTIC', 'true') == 'true'
param apimDiagnosticCategories = json(readEnvironmentVariable('APIM_DIAGNOSTIC_CATEGORIES', '["GatewayLogs","GatewayLlmLogs"]'))
// Workbook (BUILD-SPEC 11): discovery writes COMPANION_FN_CHARGEBACK.
param companionFnChargeback = readEnvironmentVariable('COMPANION_FN_CHARGEBACK', 'false') == 'true'

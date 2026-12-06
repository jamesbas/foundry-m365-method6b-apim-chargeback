// apim-new.bicep (BUILD-SPEC 7.4, path C): a new APIM, Standard v2 by default, with a system-assigned
// identity and outbound VNet integration into the gateway VNet's delegated subnet. Created here.
// Public network access starts Enabled: Learn ("Connect privately to API Management by using an
// inbound private endpoint") says it can only be disabled on an existing instance after a private
// endpoint exists, so scripts/10-apim-private.ps1 disables it after provisioning.
// API version: the companion repo's for APIM (2024-05-01); StandardV2 is in its SKU list.

@description('APIM name (globally unique; it becomes <name>.azure-api.net).')
param name string

@description('Region. Must equal the gateway VNet region.')
param location string

@description('Tags (azd-env-name).')
param tags object

// Bicep's type catalog has 'PremiumV2' in the SKU enum of 2025-09-01-preview, alongside StandardV2
// and BasicV2; the newest stable version, 2024-05-01, lacks it, but the property accepts other
// strings and the resource provider accepted a PremiumV2 PUT on 2024-05-01 (December 2026).
@allowed([
  'StandardV2'
  'PremiumV2'
])
@description('v2 SKU. Standard v2 by default; Premium v2 if policy requires it.')
param sku string = 'StandardV2'

@minLength(3)
@description('Publisher email (required by APIM). From the azd environment, never the repo.')
param publisherEmail string

@description('Publisher name.')
param publisherName string = 'Method 6B demo'

@description('Outbound integration subnet, delegated to Microsoft.Web/serverFarms (Standard v2) or Microsoft.ApiManagement/service (Premium v2).')
param outboundSubnetId string

resource apim 'Microsoft.ApiManagement/service@2024-05-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: sku
    capacity: 1
  }
  identity: { type: 'SystemAssigned' }
  properties: {
    publisherEmail: publisherEmail
    publisherName: publisherName
    // Outbound VNet integration on v2 is virtualNetworkType External plus the subnet: a Standard v2
    // deployment of this module took both and kept them (December 2026), and Standard v2 has no
    // injection mode.
    virtualNetworkType: 'External'
    virtualNetworkConfiguration: { subnetResourceId: outboundSubnetId }
    publicNetworkAccess: 'Enabled'
  }
}

output id string = apim.id
output name string = apim.name
output gatewayHost string = replace(apim.properties.gatewayUrl, 'https://', '')
output principalId string = apim.identity.principalId

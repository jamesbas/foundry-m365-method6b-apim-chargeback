// apim-private-endpoint.bicep (BUILD-SPEC 7.4, paths B and C): an inbound private endpoint for the
// APIM gateway, with a private DNS zone group. Created here, tagged.
// Learn ("Connect privately to API Management by using an inbound private endpoint"): only the
// Gateway sub-resource is supported; the default zone is privatelink.azure-api.net; the subnet
// can't be delegated. On a reused APIM (path B) the private endpoint connection it creates is a
// ledger child (main.bicep reports it).
// API version: the companion repo's for private endpoints.

@description('Private endpoint name.')
param name string

@description('Region of the private endpoint subnet.')
param location string

@description('Tags (azd-env-name).')
param tags object

@description('Resource ID of the APIM instance.')
param apimId string

@description('Subnet for the private endpoint.')
param subnetId string

@description('Resource ID of the privatelink.azure-api.net zone.')
param privateDnsZoneId string

resource pe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    subnet: { id: subnetId }
    privateLinkServiceConnections: [
      {
        name: '${name}-gateway'
        properties: {
          privateLinkServiceId: apimId
          groupIds: ['Gateway']
        }
      }
    ]
  }
}

resource zoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'privatelink-azure-api-net'
        properties: { privateDnsZoneId: privateDnsZoneId }
      }
    ]
  }
}

output id string = pe.id

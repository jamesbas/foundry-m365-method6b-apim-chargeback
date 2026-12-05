// private-dns-zone-link.bicep (BUILD-SPEC 7.2): one virtual network link added to an existing
// private DNS zone, deployed at the zone's resource group. The zone is reused, so the link is a
// ledger child; links take tags, so it also carries this repo's azd-env-name tag (BUILD-SPEC 4.3).
// API version: the companion repo's for zone links.

@description('Name of the existing private DNS zone.')
param zoneName string

@description('Link name, unique in the zone.')
param linkName string

@description('Resource ID of the VNet to link.')
param vnetId string

@description('Tags for the link (this repo\'s azd-env-name).')
param tags object

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' existing = {
  name: zoneName
}

resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: zone
  name: linkName
  location: 'global'
  tags: tags
  properties: {
    virtualNetwork: { id: vnetId }
    registrationEnabled: false
  }
}

output linkId string = link.id

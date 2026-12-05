// vnet-peering.bicep (BUILD-SPEC 7.2): one VNet peering added to an existing VNet, deployed at
// that VNet's resource group. Used for the gateway side of the delegated-VNet peerings: the
// gateway VNet is reused, so the peering is a ledger child (peerings can't be tagged).
// API version: the companion repo's for VNets and peerings.

@description('Name of the existing VNet that gets the peering.')
param vnetName string

@description('Peering name, unique on that VNet.')
param peeringName string

@description('Resource ID of the remote VNet.')
param remoteVnetId string

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: vnetName
}

resource peering 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = {
  parent: vnet
  name: peeringName
  properties: {
    remoteVirtualNetwork: { id: remoteVnetId }
    allowVirtualNetworkAccess: true
    allowForwardedTraffic: false
    allowGatewayTransit: false
    useRemoteGateways: false
  }
}

output peeringId string = peering.id

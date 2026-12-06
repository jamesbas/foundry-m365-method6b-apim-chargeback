// gateway-network.bicep (BUILD-SPEC 7.4, paths B and C): the VNet that holds the APIM inbound
// private endpoint, created here (operator decision before M0: a new gateway VNet, peered with the
// Foundry VNet and linked to its DNS zones). The delegated VNets (pp-network.bicep) peer with it.
// - snet-apim-pe: the inbound private endpoint (Learn: the subnet can't be delegated).
// - snet-apim-outbound (path C): v2 outbound VNet integration. Learn ("Integrate an Azure API
//   Management instance with a private virtual network for outbound connections", checked
//   December 2026): delegated to Microsoft.Web/serverFarms for Standard v2 and to
//   Microsoft.ApiManagement/service for Premium v2, minimum /27 (recommended /24), dedicated, with
//   an NSG allowing outbound 443 to AzureKeyVault.
// - privatelink.azure-api.net, the zone Learn uses for the gateway private endpoint, linked here and
//   to the jump box VNet so the smoke tests resolve the gateway privately.
// - Path C: peering with the Foundry VNet and links from the Foundry private DNS zones, so APIM's
//   outbound calls reach the Foundry private endpoint. Peerings and links on reused resources are
//   reported in ledgerChildren (BUILD-SPEC 4.3).
// API versions: the companion repo's for VNets, NSGs, peerings and private DNS.

@description('Short prefix for resource names.')
param namePrefix string

@description('Deterministic suffix from main.bicep.')
param resourceToken string

@description('Tags for resources created here (azd-env-name).')
param tags object

@description('Region. Must equal the APIM region (Learn: outbound integration needs the same region and subscription).')
param location string

@description('Address space of the gateway VNet.')
param gatewayVnetPrefix string

@description('Path C: create the outbound integration subnet.')
param createOutboundSubnet bool

@description('Outbound integration subnet prefix. Empty: the second /26 of gatewayVnetPrefix (Learn minimum /27, recommended /24).')
param apimOutboundSubnetPrefix string = ''

@allowed([
  'StandardV2'
  'PremiumV2'
])
@description('Path C: SKU of the APIM created here. Decides the outbound subnet\'s delegation.')
param apimSku string = 'StandardV2'

@description('Path C: the reused Foundry VNet to peer with. Empty: no peering.')
param foundryVnetId string = ''

@description('Path C: reused Foundry private DNS zone IDs to link to the gateway VNet.')
param foundryDnsZoneIds array = []

@description('Reused jump box VNet to peer with and link to the APIM private zone. Empty: none.')
param jumpboxVnetId string = ''

var vnetName = 'vnet-${namePrefix}-6b-gw-${resourceToken}'
var peSubnetName = 'snet-apim-pe'
var outboundSubnetName = 'snet-apim-outbound'
var peSubnetPrefix = cidrSubnet(gatewayVnetPrefix, 27, 0)
var outboundPrefix = empty(apimOutboundSubnetPrefix) ? cidrSubnet(gatewayVnetPrefix, 26, 1) : apimOutboundSubnetPrefix
var zoneName = 'privatelink.azure-api.net'

resource peNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${namePrefix}-6b-gw-pe-${resourceToken}'
  location: location
  tags: tags
  properties: { securityRules: [] }
}

resource outboundNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (createOutboundSubnet) {
  name: 'nsg-${namePrefix}-6b-gw-out-${resourceToken}'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'Allow-KeyVault-Outbound'
        properties: {
          priority: 100
          direction: 'Outbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'VirtualNetwork'
          sourcePortRange: '*'
          destinationAddressPrefix: 'AzureKeyVault'
          destinationPortRange: '443'
        }
      }
    ]
  }
}

var peSubnet = {
  name: peSubnetName
  properties: {
    addressPrefix: peSubnetPrefix
    networkSecurityGroup: { id: peNsg.id }
  }
}
var outboundSubnet = createOutboundSubnet
  ? [
      {
        name: outboundSubnetName
        properties: {
          addressPrefix: outboundPrefix
          networkSecurityGroup: { id: outboundNsg.id }
          delegations: [
            {
              name: 'apim-v2-integration'
              properties: { serviceName: apimSku == 'PremiumV2' ? 'Microsoft.ApiManagement/service' : 'Microsoft.Web/serverFarms' }
            }
          ]
        }
      }
    ]
  : []

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: vnetName
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [gatewayVnetPrefix] }
    subnets: concat([peSubnet], outboundSubnet)
  }
}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: zoneName
  location: 'global'
  tags: tags
}

resource zoneLinkGateway 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: zone
  name: 'link-${vnetName}'
  location: 'global'
  tags: tags
  properties: {
    virtualNetwork: { id: vnet.id }
    registrationEnabled: false
  }
}

// The zone is created here, so this link isn't a ledger child even though the VNet is reused.
resource zoneLinkJumpbox 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = if (!empty(jumpboxVnetId)) {
  parent: zone
  name: 'link-${last(split(jumpboxVnetId, '/'))}'
  location: 'global'
  tags: tags
  properties: {
    virtualNetwork: { id: jumpboxVnetId }
    registrationEnabled: false
  }
}

// Peerings with reused VNets: our side is a child of the VNet created here; their side is a module
// at their resource group (ledger child).
var remotes = concat(empty(foundryVnetId) ? [] : [foundryVnetId], empty(jumpboxVnetId) ? [] : [jumpboxVnetId])

resource peeringsOut 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = [
  for remote in remotes: {
    parent: vnet
    name: 'to-${last(split(remote, '/'))}'
    properties: {
      remoteVirtualNetwork: { id: remote }
      allowVirtualNetworkAccess: true
      allowForwardedTraffic: false
      allowGatewayTransit: false
      useRemoteGateways: false
    }
  }
]

module peeringsIn 'vnet-peering.bicep' = [
  for (remote, i) in remotes: {
    name: 'gw-peer-in${i + 1}-${resourceToken}'
    scope: resourceGroup(split(remote, '/')[2], split(remote, '/')[4])
    params: {
      vnetName: last(split(remote, '/'))
      peeringName: 'to-${vnetName}'
      remoteVnetId: vnet.id
    }
    dependsOn: [
      peeringsOut
    ]
  }
]

// Path C: APIM's outbound calls resolve the Foundry private endpoint through the Foundry zones.
module foundryZoneLinks 'private-dns-zone-link.bicep' = [
  for (zoneId, i) in foundryDnsZoneIds: {
    name: 'gw-dnslink${i + 1}-${resourceToken}'
    scope: resourceGroup(split(zoneId, '/')[2], split(zoneId, '/')[4])
    params: {
      zoneName: last(split(zoneId, '/'))
      linkName: 'link-${vnetName}'
      vnetId: vnet.id
      tags: tags
    }
  }
]

var peeringChildren = [
  for remote in remotes: {
    childId: '${remote}/virtualNetworkPeerings/to-${vnetName}'
    parentResourceId: remote
    type: 'vnetPeering'
  }
]
var zoneLinkChildren = [
  for zoneId in foundryDnsZoneIds: {
    childId: '${zoneId}/virtualNetworkLinks/link-${vnetName}'
    parentResourceId: zoneId
    type: 'privateDnsZoneLink'
  }
]

output vnetId string = vnet.id
output peSubnetId string = '${vnet.id}/subnets/${peSubnetName}'
@description('The private endpoint subnet. The delegated subnets\' NSGs allow 443 to it.')
output peSubnetPrefix string = peSubnetPrefix
output outboundSubnetId string = createOutboundSubnet ? '${vnet.id}/subnets/${outboundSubnetName}' : ''
output apimZoneId string = zone.id
@description('Children added to reused resources, for the reuse ledger (BUILD-SPEC 4.3).')
output ledgerChildren array = concat(peeringChildren, zoneLinkChildren)

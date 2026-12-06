// pp-network.bicep (BUILD-SPEC 7.2): the Power Platform delegated network, created here.
// - Two VNets, one in each Azure region of the Power Platform region (Learn: "Set up virtual
//   network support for Power Platform": two VNets in different regions for the United States).
// - One subnet per VNet, delegated to Microsoft.PowerPlatform/enterprisePolicies (confirmed on
//   the same Learn page), with the same size in both (Learn: both subnets must have the same
//   number of available addresses). Nothing else may be deployed in them.
// - An NSG per subnet: outbound 443 to the APIM private IP and to Entra ID, deny other outbound
//   to the virtual network ranges.
// - Peerings with the gateway VNet in both directions. The gateway side is a child of a reused
//   VNet, so it's deployed at that VNet's resource group and reported in ledgerChildren.
// - Links from the APIM private DNS zone (reused, path A) to both VNets, also ledger children.
// API versions: the companion repo's for VNets, NSGs, peerings and DNS zone links.

@description('Short prefix for resource names.')
param namePrefix string

@description('Deterministic suffix from main.bicep.')
param resourceToken string

@description('Tags for resources created here (azd-env-name).')
param tags object

@description('First Azure region of the Power Platform region.')
param ppRegion1 string

@description('Second Azure region of the Power Platform region.')
param ppRegion2 string

@description('Address space of the VNet in ppRegion1.')
param ppVnet1Prefix string

@description('Address space of the VNet in ppRegion2.')
param ppVnet2Prefix string

@minValue(16)
@maxValue(29)
@description('Prefix length of each delegated subnet. /27 leaves 27 usable addresses: Learn\'s sizing for one production environment is 25 to 30.')
param ppSubnetPrefixLength int

@description('Resource ID of the VNet that holds the APIM private IP or private endpoint. Empty: no peerings yet (paths B and C before M3).')
param gatewayVnetId string = ''

@description('APIM private IP (path A), or the private endpoint subnet prefix (paths B and C). The NSG allows 443 to it.')
param apimPrivateIpAddress string = ''

@description('Resource ID of the APIM private DNS zone to link. Empty: no links yet.')
param apimDnsZoneId string = ''

@description('The gateway VNet and APIM zone are reused (path A), so their peerings and links are ledger children. False for paths B and C, which create them here.')
param gatewayIsReused bool = true

var subnetName = 'snet-powerplatform'
var sites = [
  { location: ppRegion1, prefix: ppVnet1Prefix }
  { location: ppRegion2, prefix: ppVnet2Prefix }
]
var vnetNames = [for (s, i) in sites: 'vnet-${namePrefix}-pp${i + 1}-${s.location}-${resourceToken}']
var subnetPrefixes = [for s in sites: cidrSubnet(s.prefix, ppSubnetPrefixLength, 0)]

var gatewayVnetName = empty(gatewayVnetId) ? '' : last(split(gatewayVnetId, '/'))
var gatewaySubscriptionId = empty(gatewayVnetId) ? subscription().subscriptionId : split(gatewayVnetId, '/')[2]
var gatewayResourceGroup = empty(gatewayVnetId) ? resourceGroup().name : split(gatewayVnetId, '/')[4]
var zoneName = empty(apimDnsZoneId) ? '' : last(split(apimDnsZoneId, '/'))
var zoneSubscriptionId = empty(apimDnsZoneId) ? subscription().subscriptionId : split(apimDnsZoneId, '/')[2]
var zoneResourceGroup = empty(apimDnsZoneId) ? resourceGroup().name : split(apimDnsZoneId, '/')[4]

var apimRules = empty(apimPrivateIpAddress)
  ? []
  : [
      {
        name: 'Allow-Https-To-Apim'
        properties: {
          priority: 100
          direction: 'Outbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'VirtualNetwork'
          sourcePortRange: '*'
          destinationAddressPrefix: apimPrivateIpAddress
          destinationPortRange: '443'
        }
      }
    ]

// Learn's VNet support overview (checked December 2026) lists no outbound service tags that VNet
// support needs. These rules deny only other VNet destinations; internet-bound traffic keeps the
// NSG's default allow.
var baseRules = [
  {
    name: 'Allow-Https-To-EntraId'
    properties: {
      priority: 110
      direction: 'Outbound'
      access: 'Allow'
      protocol: 'Tcp'
      sourceAddressPrefix: 'VirtualNetwork'
      sourcePortRange: '*'
      destinationAddressPrefix: 'AzureActiveDirectory'
      destinationPortRange: '443'
    }
  }
  {
    name: 'Deny-Other-To-VirtualNetwork'
    properties: {
      priority: 4000
      direction: 'Outbound'
      access: 'Deny'
      protocol: '*'
      sourceAddressPrefix: '*'
      sourcePortRange: '*'
      destinationAddressPrefix: 'VirtualNetwork'
      destinationPortRange: '*'
    }
  }
]

resource nsgs 'Microsoft.Network/networkSecurityGroups@2024-05-01' = [
  for (s, i) in sites: {
    name: 'nsg-${namePrefix}-pp${i + 1}-${s.location}-${resourceToken}'
    location: s.location
    tags: tags
    properties: {
      securityRules: concat(apimRules, baseRules)
    }
  }
]

resource vnets 'Microsoft.Network/virtualNetworks@2024-05-01' = [
  for (s, i) in sites: {
    name: vnetNames[i]
    location: s.location
    tags: tags
    properties: {
      addressSpace: { addressPrefixes: [s.prefix] }
      subnets: [
        {
          name: subnetName
          properties: {
            addressPrefix: subnetPrefixes[i]
            networkSecurityGroup: { id: nsgs[i].id }
            delegations: [
              {
                name: 'powerplatform'
                properties: { serviceName: 'Microsoft.PowerPlatform/enterprisePolicies' }
              }
            ]
          }
        }
      ]
    }
  }
]

// Delegated side of each peering: a child of a VNet created here, deleted with it.
resource peeringsToGateway 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = [
  for (s, i) in sites: if (!empty(gatewayVnetId)) {
    parent: vnets[i]
    name: 'to-${gatewayVnetName}'
    properties: {
      remoteVirtualNetwork: { id: gatewayVnetId }
      allowVirtualNetworkAccess: true
      allowForwardedTraffic: false
      allowGatewayTransit: false
      useRemoteGateways: false
    }
  }
]

// Gateway side: a child of the reused gateway VNet (ledger child).
module peeringsFromGateway 'vnet-peering.bicep' = [
  for (s, i) in sites: if (!empty(gatewayVnetId)) {
    name: 'pp-peer-gw${i + 1}-${resourceToken}'
    scope: resourceGroup(gatewaySubscriptionId, gatewayResourceGroup)
    params: {
      vnetName: gatewayVnetName
      peeringName: 'to-${vnetNames[i]}'
      remoteVnetId: vnets[i].id
    }
    dependsOn: [
      peeringsToGateway
    ]
  }
]

// The delegated VNets resolve the APIM gateway host through the APIM private DNS zone (ledger child).
module zoneLinks 'private-dns-zone-link.bicep' = [
  for (s, i) in sites: if (!empty(apimDnsZoneId)) {
    name: 'pp-dnslink${i + 1}-${resourceToken}'
    scope: resourceGroup(zoneSubscriptionId, zoneResourceGroup)
    params: {
      zoneName: zoneName
      linkName: 'link-${vnetNames[i]}'
      vnetId: vnets[i].id
      tags: tags
    }
  }
]

var peeringChildren = [
  for (s, i) in sites: {
    childId: '${gatewayVnetId}/virtualNetworkPeerings/to-${vnetNames[i]}'
    parentResourceId: gatewayVnetId
    type: 'vnetPeering'
  }
]
var zoneLinkChildren = [
  for (s, i) in sites: {
    childId: '${apimDnsZoneId}/virtualNetworkLinks/link-${vnetNames[i]}'
    parentResourceId: apimDnsZoneId
    type: 'privateDnsZoneLink'
  }
]

@description('Delegated VNets and subnets, in ppRegion1, ppRegion2 order: [{ id, subnetId, subnetName, location }].')
output virtualNetworks array = [
  for (s, i) in sites: {
    id: vnets[i].id
    subnetId: '${vnets[i].id}/subnets/${subnetName}'
    subnetName: subnetName
    location: s.location
  }
]

@description('Children added to reused resources, for the reuse ledger (BUILD-SPEC 4.3).')
output ledgerChildren array = gatewayIsReused
  ? concat(empty(gatewayVnetId) ? [] : peeringChildren, empty(apimDnsZoneId) ? [] : zoneLinkChildren)
  : []

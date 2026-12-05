// pp-enterprise-policy.bicep (BUILD-SPEC 7.3): the Power Platform enterprise policy of the
// subnet-injection kind, referencing both delegated subnets. Created here, tagged.
// Resource type, API version, kind and property names are confirmed on Learn ("Set up virtual
// network support for Power Platform", manual setup: the enterprise policy ARM template) and in
// the Bicep type schema for Microsoft.PowerPlatform/enterprisePolicies@2020-10-30-preview.
// Linking the policy to the Power Platform environment is a separate, manual admin step
// (scripts/15-enterprise-policy.ps1 -Link); it is never done at provision time.

@description('Policy name, shown in the Power Platform admin center.')
param name string

@description('Power Platform geography of the environment, for example unitedstates.')
param location string

@description('Tags (azd-env-name).')
param tags object

@minLength(1)
@description('Delegated VNets: [{ id, subnetName }]. Two for geographies with two Azure regions.')
param virtualNetworks array

resource policy 'Microsoft.PowerPlatform/enterprisePolicies@2020-10-30-preview' = {
  name: name
  location: location
  kind: 'NetworkInjection'
  tags: tags
  properties: {
    networkInjection: {
      virtualNetworks: [
        for v in virtualNetworks: {
          id: v.id
          subnet: { name: v.subnetName }
        }
      ]
    }
  }
}

output id string = policy.id
output name string = policy.name

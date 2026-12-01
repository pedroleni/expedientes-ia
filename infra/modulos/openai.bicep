// Azure OpenAI sin claves (disableLocalAuth) con un modelo de chat y otro de embeddings.
//
// Solo se entra con Entra ID: el rol Cognitive Services OpenAI User se concede a la identidad
// gestionada de las apps y a quien despliega (para generar los embeddings de los datos de demo).

@export()
@description('Modelo desplegado en Azure OpenAI.')
type Modelo = {
  @description('Nombre del modelo; también es el nombre del despliegue.')
  nombre: string
  version: string
  @description('Standard (regional), DataZoneStandard (zona de datos de la UE) o GlobalStandard.')
  sku: string
  @description('Miles de tokens por minuto.')
  capacidad: int
}

@export()
@description('Identidad que recibe el rol Cognitive Services OpenAI User.')
type Principal = {
  id: string
  tipo: 'ServicePrincipal' | 'User'
}

param nombre string
param ubicacion string
param etiquetas object
param modeloChat Modelo
param modeloEmbeddings Modelo
param principales Principal[]

var rolUsuarioOpenai = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'

resource cuenta 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: nombre
  location: ubicacion
  tags: etiquetas
  kind: 'OpenAI'
  sku: {
    name: 'S0'
  }
  properties: {
    // El subdominio propio es obligatorio para autenticarse con Entra ID.
    customSubDomainName: nombre
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'
  }
}

resource chat 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: cuenta
  name: modeloChat.nombre
  sku: {
    name: modeloChat.sku
    capacity: modeloChat.capacidad
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: modeloChat.nombre
      version: modeloChat.version
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
  }
}

// Los despliegues de una misma cuenta no se pueden crear en paralelo.
resource embeddings 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: cuenta
  name: modeloEmbeddings.nombre
  sku: {
    name: modeloEmbeddings.sku
    capacity: modeloEmbeddings.capacidad
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: modeloEmbeddings.nombre
      version: modeloEmbeddings.version
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
  }
  dependsOn: [
    chat
  ]
}

resource usuariosOpenai 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principal in principales: {
    name: guid(cuenta.id, principal.id, rolUsuarioOpenai)
    scope: cuenta
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', rolUsuarioOpenai)
      principalId: principal.id
      principalType: principal.tipo
    }
  }
]

output endpoint string = cuenta.properties.endpoint
output despliegueChat string = chat.name
output despliegueEmbeddings string = embeddings.name

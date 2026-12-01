// Azure OpenAI sin claves (disableLocalAuth) con un modelo de chat, otro de embeddings y el juez
// de la evaluación.
//
// Solo se entra con Entra ID: el rol Cognitive Services OpenAI User se concede a la identidad
// gestionada de las apps y a quien despliega (para generar los embeddings de los datos de demo y
// para la evaluación con el juez que azure-subir.sh ejecuta antes de la fase 2).
//
// azure-subir.sh lee las salidas de este módulo por el nombre de su despliegue, «openai». Así la
// evaluación funciona también cuando solo se ha aplicado este módulo (ver infra/README.md).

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
@description('Juez de la evaluación: puntúa las propuestas del modelo de chat. No lo usan las apps.')
param modeloJuez Modelo
@description('Versión de la API de Azure OpenAI con la que hablan las apps y la evaluación.')
param versionApi string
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

resource juez 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: cuenta
  name: modeloJuez.nombre
  sku: {
    name: modeloJuez.sku
    capacity: modeloJuez.capacidad
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: modeloJuez.nombre
      version: modeloJuez.version
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
  }
  dependsOn: [
    embeddings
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
output versionApi string = versionApi
output despliegueChat string = chat.name
output despliegueEmbeddings string = embeddings.name
output despliegueJuez string = juez.name

// Despliegue de expedientes-ia en Azure, todo dentro de un único grupo de recursos.
//
// scripts/azure-subir.sh lo aplica en dos fases:
//   1. desplegarApps=false: identidad gestionada y sus roles, registro de contenedores,
//      Key Vault con los secretos, PostgreSQL, Azure OpenAI, entorno de Container Apps,
//      Static Web App y presupuesto.
//   2. desplegarApps=true: lo anterior (sin cambios) y las tres Container Apps con la imagen
//      que el script acaba de construir en el registro.
//
// Ningún secreto está en este fichero ni en los parámetros versionados: el secreto de cliente
// de la API y la contraseña de Postgres llegan como parámetros @secure() desde un fichero
// temporal del script, y solo se guardan en Key Vault.

import { Modelo } from 'modulos/openai.bicep'
import { Comun } from 'modulos/app-contenedor.bicep'

targetScope = 'resourceGroup'

@description('Región de todo salvo la web estática.')
param ubicacion string = resourceGroup().location

@description('Región de PostgreSQL. Puede ser otra si en la principal no hay capacidad para B1ms.')
param ubicacionPostgres string = ubicacion

@description('Región de la Static Web App: solo existe en algunas, y el contenido se sirve global.')
param ubicacionWeb string = 'eastus2'

@description('false en la primera fase (sin apps); true cuando la imagen ya está en el registro.')
param desplegarApps bool = false

@description('Imagen completa de las apps, por ejemplo acrexped….azurecr.io/expedientes:etiqueta.')
param imagen string = ''

// Entra ID: identificadores, no secretos.
param entraTenantId string
param apiClientId string
param gestorClientId string
param webClientId string
param grupoMercantilId string
param grupoLaboralId string

@description('Secreto de cliente de expedientes-api. Solo se guarda en Key Vault.')
@secure()
param apiClientSecret string

@description('Contraseña del administrador de Postgres, aleatoria. Solo se guarda en Key Vault.')
@secure()
param postgresContrasena string

param umbralConfianza string = '0.9'

@description('Object id de quien despliega: lee los secretos y genera los embeddings de los datos de demo.')
param principalIdDespliegue string

@description('Correo que recibe los avisos del presupuesto.')
param correoPresupuesto string

@description('Primer día del mes en que empieza el presupuesto (aaaa-mm-01). No puede cambiar después.')
param inicioPresupuesto string

@description('Presupuesto mensual del grupo, en la moneda de facturación.')
param importePresupuesto int = 10

param modeloChat Modelo = {
  nombre: 'gpt-4.1-mini'
  version: '2025-04-14'
  sku: 'Standard'
  capacidad: 10
}

param modeloEmbeddings Modelo = {
  nombre: 'text-embedding-3-small'
  version: '1'
  sku: 'DataZoneStandard'
  capacidad: 10
}

// El juez de la evaluación que azure-subir.sh ejecuta antes de la fase 2. Es un modelo más fuerte
// que el de chat y nunca el mismo. En swedencentral hay cuota Standard (regional) para gpt-4.1, no
// DataZoneStandard ni GlobalStandard. Se paga por token: la capacidad no cuesta, solo limita el ritmo.
param modeloJuez Modelo = {
  nombre: 'gpt-4.1'
  version: '2025-04-14'
  sku: 'Standard'
  capacidad: 30
}

param azureOpenaiApiVersion string = '2024-10-21'

var sufijo = uniqueString(resourceGroup().id)
var etiquetas = {
  proyecto: 'expedientes-ia'
  entorno: 'demo'
}
var usuarioPostgres = 'expedientes_admin'
var nombreBase = 'expedientes'
var nombreGestor = 'ca-gestor'
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  usuarioSecretosKeyVault: '4633458b-17de-408a-b874-0445c86b69e6'
}

// --- Identidad gestionada --------------------------------------------------------------

resource identidad 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-expedientes'
  location: ubicacion
  tags: etiquetas
}

// --- Registro de contenedores ------------------------------------------------------------

resource registro 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acrexped${sufijo}'
  location: ubicacion
  tags: etiquetas
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
  }
}

resource identidadDescargaImagenes 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registro.id, identidad.id, roles.acrPull)
  scope: registro
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
    principalId: identidad.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// --- PostgreSQL ------------------------------------------------------------------------

// El nombre depende también de la región: si se cambia de región tras un intento fallido, Azure
// no deja reutilizar el nombre del servidor que no llegó a crearse en la otra.
module postgres 'modulos/postgres.bicep' = {
  name: 'postgres'
  params: {
    nombre: 'psql-expedientes-${uniqueString(resourceGroup().id, ubicacionPostgres)}'
    ubicacion: ubicacionPostgres
    etiquetas: etiquetas
    usuarioAdmin: usuarioPostgres
    contrasenaAdmin: postgresContrasena
    nombreBase: nombreBase
  }
}

// --- Key Vault con RBAC y sus secretos ---------------------------------------------------

resource almacen 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-exped-${sufijo}'
  location: ubicacion
  tags: etiquetas
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    publicNetworkAccess: 'Enabled'
  }
}

resource secretoClienteApi 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: almacen
  name: 'api-client-secret'
  properties: {
    value: apiClientSecret
  }
}

resource secretoUrlBase 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: almacen
  name: 'database-url'
  properties: {
    value: 'postgresql://${usuarioPostgres}:${postgresContrasena}@${postgres.outputs.fqdn}:5432/${nombreBase}?sslmode=require'
  }
}

// El script la lee al volver a desplegar, para no cambiar la contraseña del servidor.
resource secretoContrasenaPostgres 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: almacen
  name: 'postgres-admin-password'
  properties: {
    value: postgresContrasena
  }
}

resource identidadLeeSecretos 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(almacen.id, identidad.id, roles.usuarioSecretosKeyVault)
  scope: almacen
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.usuarioSecretosKeyVault
    )
    principalId: identidad.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource desplieguePuedeLeerSecretos 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(almacen.id, principalIdDespliegue, roles.usuarioSecretosKeyVault)
  scope: almacen
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.usuarioSecretosKeyVault
    )
    principalId: principalIdDespliegue
    principalType: 'User'
  }
}

// --- Azure OpenAI ----------------------------------------------------------------------

// azure-subir.sh lee las salidas de este despliegue por su nombre, «openai».
module openai 'modulos/openai.bicep' = {
  name: 'openai'
  params: {
    nombre: 'oai-expedientes-${sufijo}'
    ubicacion: ubicacion
    etiquetas: etiquetas
    modeloChat: modeloChat
    modeloEmbeddings: modeloEmbeddings
    modeloJuez: modeloJuez
    versionApi: azureOpenaiApiVersion
    principales: [
      {
        id: identidad.properties.principalId
        tipo: 'ServicePrincipal'
      }
      {
        id: principalIdDespliegue
        tipo: 'User'
      }
    ]
  }
}

// --- Entorno de Container Apps (plan de consumo) -----------------------------------------

resource registros 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-expedientes'
  location: ubicacion
  tags: etiquetas
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: json('0.5')
    }
  }
}

resource entorno 'Microsoft.App/managedEnvironments@2025-07-01' = {
  name: 'cae-expedientes'
  location: ubicacion
  tags: etiquetas
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: registros.properties.customerId
        sharedKey: registros.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
    zoneRedundant: false
  }
}

// --- Web estática ------------------------------------------------------------------------

resource web 'Microsoft.Web/staticSites@2024-04-01' = {
  name: 'swa-expedientes'
  location: ubicacionWeb
  tags: etiquetas
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    stagingEnvironmentPolicy: 'Disabled'
    allowConfigFileUpdates: true
  }
}

// --- Presupuesto -------------------------------------------------------------------------

resource presupuesto 'Microsoft.Consumption/budgets@2023-05-01' = {
  name: 'presupuesto-expedientes'
  properties: {
    category: 'Cost'
    amount: importePresupuesto
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: inicioPresupuesto
    }
    notifications: {
      alCincuentaPorCiento: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: [
          correoPresupuesto
        ]
      }
      alNoventaPorCiento: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 90
        thresholdType: 'Actual'
        contactEmails: [
          correoPresupuesto
        ]
      }
    }
  }
}

// --- Container Apps ----------------------------------------------------------------------

var urlWeb = 'https://${web.properties.defaultHostname}'
var hostGestor = '${nombreGestor}.internal.${entorno.properties.defaultDomain}'
var urlGestor = 'https://${hostGestor}'

var secretoUrlBaseApp = {
  name: 'database-url'
  keyVaultUrl: '${almacen.properties.vaultUri}secrets/${secretoUrlBase.name}'
  identity: identidad.id
}
var secretoClienteApiApp = {
  name: 'api-client-secret'
  keyVaultUrl: '${almacen.properties.vaultUri}secrets/${secretoClienteApi.name}'
  identity: identidad.id
}

// Las del .env salvo DATABASE_URL y API_CLIENT_SECRET, que van como secretos, y las de Ollama,
// que en Azure no se usan.
var variablesComunes = [
  { name: 'ENTRA_TENANT_ID', value: entraTenantId }
  { name: 'API_CLIENT_ID', value: apiClientId }
  { name: 'GESTOR_CLIENT_ID', value: gestorClientId }
  { name: 'WEB_CLIENT_ID', value: webClientId }
  { name: 'GRUPO_MERCANTIL_ID', value: grupoMercantilId }
  { name: 'GRUPO_LABORAL_ID', value: grupoLaboralId }
  { name: 'GESTOR_URL', value: urlGestor }
  { name: 'CORS_ORIGENES', value: urlWeb }
  { name: 'UMBRAL_CONFIANZA', value: umbralConfianza }
  { name: 'PROVEEDOR_IA', value: 'azure' }
  { name: 'AZURE_OPENAI_ENDPOINT', value: openai.outputs.endpoint }
  { name: 'AZURE_OPENAI_API_VERSION', value: azureOpenaiApiVersion }
  { name: 'AZURE_OPENAI_DESPLIEGUE_CHAT', value: openai.outputs.despliegueChat }
  { name: 'AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS', value: openai.outputs.despliegueEmbeddings }
  { name: 'AZURE_CLIENT_ID_IDENTIDAD', value: identidad.properties.clientId }
  { name: 'LANGSMITH_TRACING', value: 'false' }
  { name: 'DATABASE_URL', secretRef: secretoUrlBaseApp.name }
]
// El servidor MCP del gestor solo acepta los Host de esta lista (protección contra DNS
// rebinding) y anuncia como recurso protegido su URL interna.
var variablesGestor = concat(variablesComunes, [
  { name: 'GESTOR_HOSTS_PERMITIDOS', value: '${hostGestor},${hostGestor}:443' }
  { name: 'GESTOR_URL_RECURSO', value: '${urlGestor}/mcp' }
])
var variablesConSecretoApi = concat(variablesComunes, [
  { name: 'API_CLIENT_SECRET', secretRef: secretoClienteApiApp.name }
])

var comunesApps Comun = {
  ubicacion: ubicacion
  etiquetas: etiquetas
  entornoId: entorno.id
  identidadId: identidad.id
  servidorRegistro: registro.properties.loginServer
  imagen: imagen
}

// El gestor no usa el secreto de cliente de la API: solo recibe la URL de la base.
module gestor 'modulos/app-contenedor.bicep' = if (desplegarApps) {
  name: 'app-gestor'
  params: {
    comun: comunesApps
    nombre: nombreGestor
    nombreContenedor: 'gestor'
    comando: ['uvicorn']
    argumentos: ['expedientes.gestor.app:app', '--host', '0.0.0.0', '--port', '8001']
    puerto: 8001
    ingresoExterno: false
    variables: variablesGestor
    secretos: [secretoUrlBaseApp]
  }
  dependsOn: [
    identidadDescargaImagenes
    identidadLeeSecretos
    secretoContrasenaPostgres
  ]
}

module api 'modulos/app-contenedor.bicep' = if (desplegarApps) {
  name: 'app-api'
  params: {
    comun: comunesApps
    nombre: 'ca-api'
    nombreContenedor: 'api'
    comando: ['uvicorn']
    argumentos: ['expedientes.api.app:app', '--host', '0.0.0.0', '--port', '8000']
    puerto: 8000
    ingresoExterno: true
    variables: variablesConSecretoApi
    secretos: [secretoUrlBaseApp, secretoClienteApiApp]
  }
  dependsOn: [
    identidadDescargaImagenes
    identidadLeeSecretos
    secretoContrasenaPostgres
  ]
}

module worker 'modulos/app-contenedor.bicep' = if (desplegarApps) {
  name: 'app-worker'
  params: {
    comun: comunesApps
    nombre: 'ca-worker'
    nombreContenedor: 'worker'
    comando: ['python']
    argumentos: ['-m', 'expedientes.worker']
    variables: variablesConSecretoApi
    secretos: [secretoUrlBaseApp, secretoClienteApiApp]
  }
  dependsOn: [
    identidadDescargaImagenes
    identidadLeeSecretos
    secretoContrasenaPostgres
  ]
}

// --- Salidas (sin secretos) --------------------------------------------------------------

output nombreRegistro string = registro.name
output servidorRegistro string = registro.properties.loginServer
output nombreKeyVault string = almacen.name
output nombrePostgres string = postgres.outputs.nombre
output fqdnPostgres string = postgres.outputs.fqdn
output endpointOpenai string = openai.outputs.endpoint
output despliegueChat string = openai.outputs.despliegueChat
output despliegueEmbeddings string = openai.outputs.despliegueEmbeddings
output azureOpenaiApiVersion string = azureOpenaiApiVersion
output nombreWeb string = web.name
output urlWeb string = urlWeb
output urlGestorInterna string = urlGestor
output urlApi string = desplegarApps ? 'https://${api!.outputs.fqdn}' : ''
output nombreEntorno string = entorno.name
output ipEntorno string = entorno.properties.staticIp
output clientIdIdentidad string = identidad.properties.clientId

// Una Container App de expedientes-ia: misma imagen para las tres, con su orden de arranque.
//
// Usa la identidad gestionada para descargar la imagen del registro y para leer de Key Vault
// los secretos (referencias sin versión: la app toma la última). Siempre una réplica y nunca
// más: el worker asume que es el único que procesa la cola.

@description('Variable de entorno de un contenedor: con valor literal o con referencia a un secreto.')
type Variable = {
  name: string
  value: string?
  secretRef: string?
}

@description('Secreto de Container Apps que apunta a un secreto de Key Vault.')
type SecretoKeyVault = {
  name: string
  keyVaultUrl: string
  identity: string
}

@export()
@description('Lo que comparten las tres apps: dónde viven, con qué identidad y qué imagen ejecutan.')
type Comun = {
  ubicacion: string
  etiquetas: object
  entornoId: string
  identidadId: string
  servidorRegistro: string
  imagen: string
}

param comun Comun
param nombre string
param nombreContenedor string
param comando string[]
param argumentos string[]
param variables Variable[]
param secretos SecretoKeyVault[]

@description('Puerto del ingress; 0 = sin ingress (el worker).')
param puerto int = 0

@description('true: ingress externo HTTPS; false: solo dentro del entorno.')
param ingresoExterno bool = false

var ingreso = puerto == 0
  ? null
  : {
      external: ingresoExterno
      targetPort: puerto
      transport: 'http'
      allowInsecure: false
      traffic: [
        {
          latestRevision: true
          weight: 100
        }
      ]
    }

resource app 'Microsoft.App/containerApps@2025-07-01' = {
  name: nombre
  location: comun.ubicacion
  tags: comun.etiquetas
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${comun.identidadId}': {}
    }
  }
  properties: {
    managedEnvironmentId: comun.entornoId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: ingreso
      registries: [
        {
          server: comun.servidorRegistro
          identity: comun.identidadId
        }
      ]
      secrets: secretos
    }
    template: {
      containers: [
        {
          name: nombreContenedor
          image: comun.imagen
          command: comando
          args: argumentos
          env: variables
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
}

output fqdn string = puerto == 0 ? '' : app.properties.configuration.ingress.fqdn

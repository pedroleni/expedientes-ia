// PostgreSQL Flexible Server Burstable B1ms con pgvector y pgcrypto.
//
// Acceso público con SSL obligatorio y solo la regla «Permitir servicios de Azure». La regla
// temporal para la IP de quien carga los datos la crea y la quita scripts/azure-subir.sh.

param nombre string
param ubicacion string
param etiquetas object
param usuarioAdmin string
param nombreBase string

@description('Contraseña del administrador. Llega del script y solo se guarda en Key Vault.')
@secure()
param contrasenaAdmin string

resource servidor 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: nombre
  location: ubicacion
  tags: etiquetas
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  properties: {
    version: '17'
    administratorLogin: usuarioAdmin
    administratorLoginPassword: contrasenaAdmin
    authConfig: {
      activeDirectoryAuth: 'Disabled'
      passwordAuth: 'Enabled'
    }
    storage: {
      storageSizeGB: 32
      autoGrow: 'Disabled'
    }
    backup: {
      backupRetentionDays: 7
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    network: {
      publicNetworkAccess: 'Enabled'
    }
  }
}

// Las operaciones sobre el servidor van de una en una: en paralelo, Postgres responde
// «otra operación en curso». Por eso cada recurso hijo depende del anterior.
resource extensiones 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: servidor
  name: 'azure.extensions'
  properties: {
    value: 'VECTOR,PGCRYPTO'
    source: 'user-override'
  }
}

resource base 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: servidor
  name: nombreBase
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
  dependsOn: [
    extensiones
  ]
}

resource reglaServiciosAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2025-08-01' = {
  parent: servidor
  name: 'PermitirServiciosAzure'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
  dependsOn: [
    base
  ]
}

output nombre string = servidor.name
output fqdn string = servidor.properties.fullyQualifiedDomainName

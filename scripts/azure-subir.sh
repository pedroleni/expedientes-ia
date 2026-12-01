#!/usr/bin/env bash
# Despliega expedientes-ia en Azure, todo dentro del grupo de recursos rg-expedientes-demo:
#
#   1. Infraestructura con infra/main.bicep: identidad gestionada id-expedientes y sus roles,
#      registro de contenedores, Key Vault con los secretos, PostgreSQL, Azure OpenAI sin
#      claves, entorno de Container Apps, Static Web App y presupuesto mensual con avisos.
#   2. Imagen del backend, construida en la nube con `az acr build` desde backend/.
#   3. Container Apps con esa imagen: gestor (ingress interno), api (externo) y worker.
#   4. Redirect URI de la web en la SPA expedientes-web de Entra ID (localhost se queda).
#   5. Web: build con VITE_API_URL apuntando a la API y subida a la Static Web App.
#   6. Expedientes de demo, cargados desde este equipo con una regla temporal en el
#      cortafuegos de Postgres que se quita al acabar (CARGAR_DATOS=0 para saltarlo).
#
# Al final escribe las URL en infra/urls-despliegue.env (sin secretos y fuera de git).
#
# Es idempotente: crea lo que falta y actualiza lo demás. La contraseña de Postgres se genera la
# primera vez; después se reutiliza la que guarda Key Vault.
#
# Secretos: nunca se imprimen ni van como argumento de una orden. El secreto de cliente de la API
# (del .env) y la contraseña de Postgres llegan a Azure como parámetros @secure() en un fichero
# temporal con permisos 600 que se borra al salir, y solo se guardan en Key Vault. El token de
# despliegue de la Static Web App y la URL de la base solo pasan por el entorno del proceso que
# los usa.
#
# Requisitos: `az login` en la suscripción y el tenant del .env, jq, openssl, curl, git, npm,
# uv y, en un Mac sin Rosetta, Docker (el cliente de despliegue de Static Web Apps es x64).
#
# Variables opcionales:
#   GRUPO          grupo de recursos (por defecto, rg-expedientes-demo)
#   UBICACION      región de todo salvo Postgres y la web (por defecto, swedencentral)
#   UBICACION_POSTGRES  región de PostgreSQL (por defecto, northeurope: en swedencentral no
#                  había capacidad para B1ms)
#   UBICACION_WEB  región de la Static Web App (por defecto, eastus2)
#   SUSCRIPCION    nombre de la suscripción esperada (por defecto, «Azure subscription 1»)
#   ORIGEN_ENV     .env con los ids de Entra y el secreto de la API (por defecto, <repo>/.env)
#   CARGAR_DATOS   1 (por defecto) carga los expedientes de demo; 0 no los carga

set -euo pipefail

DIR_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ="$(cd "$DIR_SCRIPTS/.." && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib-azure.sh
. "$DIR_SCRIPTS/lib-azure.sh"

CARGAR_DATOS="${CARGAR_DATOS:-1}"
PLANTILLA="$RAIZ/infra/main.bicep"
NOMBRE_IMAGEN="expedientes"
REGLA_TEMPORAL="temporal-carga-datos"
VERSION_SWA_CLI="2.1.0"
IMAGEN_NODE_X64="node:22-bookworm-slim"
PROVEEDORES="Microsoft.App Microsoft.OperationalInsights Microsoft.ContainerRegistry Microsoft.KeyVault
Microsoft.DBforPostgreSQL Microsoft.CognitiveServices Microsoft.Web Microsoft.ManagedIdentity
Microsoft.Consumption"

# Servidor de Postgres con la regla temporal puesta, para quitarla al salir pase lo que pase.
SERVIDOR_CON_REGLA=""

quitar_regla_temporal() {
  [ -n "$SERVIDOR_CON_REGLA" ] || return 0
  if az postgres flexible-server firewall-rule delete --resource-group "$GRUPO" --server-name "$SERVIDOR_CON_REGLA" \
    --name "$REGLA_TEMPORAL" --yes --only-show-errors -o none; then
    informar "  · quitada la regla temporal $REGLA_TEMPORAL del cortafuegos de Postgres."
    SERVIDOR_CON_REGLA=""
  else
    informar "Aviso: no he podido quitar la regla $REGLA_TEMPORAL de $SERVIDOR_CON_REGLA. Quítala a mano."
  fi
}

al_salir() {
  quitar_regla_temporal
  rm -rf "$DIR_TEMPORAL"
}
trap al_salir EXIT
trap 'exit 130' INT TERM

# --- Configuración --------------------------------------------------------------------------

leer_entorno() {
  local clave
  [ -f "$ORIGEN_ENV" ] || abortar "no encuentro $ORIGEN_ENV (ejecuta antes scripts/entra-crear.sh)."
  for clave in ENTRA_TENANT_ID API_CLIENT_ID API_CLIENT_SECRET GESTOR_CLIENT_ID WEB_CLIENT_ID \
    GRUPO_MERCANTIL_ID GRUPO_LABORAL_ID; do
    [ -n "$(leer_variable "$ORIGEN_ENV" "$clave")" ] || abortar "falta $clave en $ORIGEN_ENV."
  done
  ENTRA_TENANT_ID="$(leer_variable "$ORIGEN_ENV" ENTRA_TENANT_ID)"
  API_CLIENT_ID="$(leer_variable "$ORIGEN_ENV" API_CLIENT_ID)"
  API_CLIENT_SECRET="$(leer_variable "$ORIGEN_ENV" API_CLIENT_SECRET)"
  GESTOR_CLIENT_ID="$(leer_variable "$ORIGEN_ENV" GESTOR_CLIENT_ID)"
  WEB_CLIENT_ID="$(leer_variable "$ORIGEN_ENV" WEB_CLIENT_ID)"
  GRUPO_MERCANTIL_ID="$(leer_variable "$ORIGEN_ENV" GRUPO_MERCANTIL_ID)"
  GRUPO_LABORAL_ID="$(leer_variable "$ORIGEN_ENV" GRUPO_LABORAL_ID)"
  UMBRAL_CONFIANZA="$(leer_variable "$ORIGEN_ENV" UMBRAL_CONFIANZA)"
  UMBRAL_CONFIANZA="${UMBRAL_CONFIANZA:-0.9}"

  PRINCIPAL_DESPLIEGUE="$(az ad signed-in-user show --query id -o tsv)"
  [ -n "$PRINCIPAL_DESPLIEGUE" ] || abortar "no he podido leer el id de tu usuario en Entra ID."
  # El correo de los avisos del presupuesto sale de la sesión y no se escribe en ningún fichero.
  CORREO_PRESUPUESTO="$(az account show --query user.name -o tsv)"
}

registrar_proveedores() {
  local proveedor
  for proveedor in $PROVEEDORES; do
    if [ "$(az provider show --namespace "$proveedor" --query registrationState -o tsv)" != "Registered" ]; then
      informar "  · registrando el proveedor $proveedor en la suscripción…"
      az provider register --namespace "$proveedor" --wait -o none
    fi
  done
}

crear_grupo() {
  local ubicacion
  if existe_grupo; then
    ubicacion="$(az group show --name "$GRUPO" --query location -o tsv)"
    [ "$ubicacion" = "$UBICACION" ] || abortar "el grupo $GRUPO ya existe en $ubicacion, no en $UBICACION."
    informar "  · el grupo $GRUPO ya existe ($UBICACION)."
  else
    az group create --name "$GRUPO" --location "$UBICACION" --tags proyecto=expedientes-ia entorno=demo -o none
    informar "  · creado el grupo $GRUPO en $UBICACION."
  fi
}

# Contraseña aleatoria de 32 caracteres con mayúsculas, minúsculas y cifras: cabe en una URL
# sin codificar y cumple la política de Postgres. Solo se escribe en la salida estándar.
contrasena_nueva() {
  local contrasena=""
  while [ "${#contrasena}" -ne 32 ] || ! [[ "$contrasena" =~ [[:upper:]] ]] \
    || ! [[ "$contrasena" =~ [[:lower:]] ]] || ! [[ "$contrasena" =~ [[:digit:]] ]]; do
    contrasena="$(openssl rand -base64 64 | LC_ALL=C tr -dc 'A-Za-z0-9' | cut -c1-32)"
  done
  printf '%s' "$contrasena"
}

# La primera vez genera la contraseña; si el servidor ya existe, reutiliza la de Key Vault para
# no cambiarla en cada despliegue.
preparar_contrasena_postgres() {
  local servidor almacen
  servidor="$(nombre_recurso Microsoft.DBforPostgreSQL/flexibleServers)"
  if [ -z "$servidor" ]; then
    CONTRASENA_POSTGRES="$(contrasena_nueva)"
    informar "  · generada una contraseña nueva para el administrador de Postgres (solo irá a Key Vault)."
    return 0
  fi
  almacen="$(nombre_recurso Microsoft.KeyVault/vaults)"
  [ -n "$almacen" ] || abortar "el servidor $servidor existe pero no hay Key Vault con su contraseña."
  CONTRASENA_POSTGRES="$(az keyvault secret show --vault-name "$almacen" --name postgres-admin-password \
    --query value -o tsv 2>/dev/null)" \
    || abortar "no puedo leer postgres-admin-password de $almacen (¿tienes el rol Key Vault Secrets User?)."
  [ -n "$CONTRASENA_POSTGRES" ] || abortar "el secreto postgres-admin-password de $almacen está vacío."
  informar "  · se reutiliza la contraseña de Postgres guardada en $almacen."
}

# Un presupuesto no puede cambiar su fecha de inicio: si ya existe, se conserva la suya.
preparar_presupuesto() {
  local inicio
  inicio="$(az rest --method get --url "$(url_presupuesto)" --query properties.timePeriod.startDate \
    -o tsv 2>/dev/null || true)"
  INICIO_PRESUPUESTO="${inicio:0:10}"
  if [ -z "$INICIO_PRESUPUESTO" ]; then
    INICIO_PRESUPUESTO="$(date -u +%Y-%m-01)"
  fi
}

# escribir_parametros FICHERO DESPLEGAR_APPS IMAGEN
# Los secretos llegan a jq por el entorno, nunca como argumento.
escribir_parametros() {
  local fichero="$1" desplegar_apps="$2" imagen="$3"
  P_SECRETO_API="$API_CLIENT_SECRET" P_CONTRASENA_POSTGRES="$CONTRASENA_POSTGRES" jq -n \
    --arg ubicacion "$UBICACION" \
    --arg ubicacionPostgres "$UBICACION_POSTGRES" \
    --arg ubicacionWeb "$UBICACION_WEB" \
    --argjson desplegarApps "$desplegar_apps" \
    --arg imagen "$imagen" \
    --arg entraTenantId "$ENTRA_TENANT_ID" \
    --arg apiClientId "$API_CLIENT_ID" \
    --arg gestorClientId "$GESTOR_CLIENT_ID" \
    --arg webClientId "$WEB_CLIENT_ID" \
    --arg grupoMercantilId "$GRUPO_MERCANTIL_ID" \
    --arg grupoLaboralId "$GRUPO_LABORAL_ID" \
    --arg umbralConfianza "$UMBRAL_CONFIANZA" \
    --arg principalIdDespliegue "$PRINCIPAL_DESPLIEGUE" \
    --arg correoPresupuesto "$CORREO_PRESUPUESTO" \
    --arg inicioPresupuesto "$INICIO_PRESUPUESTO" \
    '{
      "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
      contentVersion: "1.0.0.0",
      parameters: ({
        $ubicacion, $ubicacionPostgres, $ubicacionWeb, $desplegarApps, $imagen,
        $entraTenantId, $apiClientId, $gestorClientId, $webClientId,
        $grupoMercantilId, $grupoLaboralId, $umbralConfianza,
        $principalIdDespliegue, $correoPresupuesto, $inicioPresupuesto,
        apiClientSecret: $ENV.P_SECRETO_API,
        postgresContrasena: $ENV.P_CONTRASENA_POSTGRES
      } | map_values({value: .}))
    }' >"$fichero"
}

# desplegar_infraestructura true|false [IMAGEN]
# Aplica main.bicep y deja sus salidas (sin secretos) en SALIDAS.
desplegar_infraestructura() {
  local desplegar_apps="$1" imagen="${2:-}" parametros nombre
  if [ "$desplegar_apps" = "true" ]; then nombre="expedientes-apps"; else nombre="expedientes-base"; fi
  parametros="$(temporal_nuevo)"
  escribir_parametros "$parametros" "$desplegar_apps" "$imagen"
  informar "  · aplicando infra/main.bicep (despliegue $nombre); puede tardar varios minutos…"
  az deployment group create --resource-group "$GRUPO" --name "$nombre" --template-file "$PLANTILLA" \
    --parameters "@$parametros" --only-show-errors -o none
  rm -f "$parametros"
  SALIDAS="$(az deployment group show --resource-group "$GRUPO" --name "$nombre" \
    --query properties.outputs -o json)"
}

# salida NOMBRE: valor de una salida del último despliegue.
salida() {
  printf '%s' "$SALIDAS" | jq -r --arg clave "$1" '.[$clave].value'
}

# --- Imagen -----------------------------------------------------------------------------------

# Etiqueta = hash del árbol de backend/ en el commit actual: no cambia si backend/ no cambia. Si
# backend/ tiene cambios sin confirmar, se añade la hora para no reutilizar una imagen que no los
# lleva. Si la etiqueta ya está en el registro, no se reconstruye.
construir_imagen() {
  local registro etiqueta errores
  registro="$(salida nombreRegistro)"
  etiqueta="$(git -C "$RAIZ" rev-parse --short=12 HEAD:backend)"
  if [ -n "$(git -C "$RAIZ" status --porcelain -- backend)" ]; then
    etiqueta="$etiqueta-cambios-$(date -u +%Y%m%d%H%M%S)"
  fi
  IMAGEN="$(salida servidorRegistro)/$NOMBRE_IMAGEN:$etiqueta"
  if az acr repository show-tags --name "$registro" --repository "$NOMBRE_IMAGEN" -o tsv 2>/dev/null \
    | grep -qx "$etiqueta"; then
    informar "  · la imagen $NOMBRE_IMAGEN:$etiqueta ya está en el registro."
    return 0
  fi
  informar "  · construyendo $NOMBRE_IMAGEN:$etiqueta en el registro (az acr build)…"
  errores="$(temporal_nuevo)"
  if az acr build --registry "$registro" --image "$NOMBRE_IMAGEN:$etiqueta" --platform linux/amd64 \
    --only-show-errors -o none "$RAIZ/backend" 2>"$errores"; then
    return 0
  fi
  if grep -q "TasksOperationsNotAllowed" "$errores"; then
    informar "  · ACR Tasks no está disponible en esta suscripción: construyo con Docker y la subo."
    exigir_ordenes docker
    az acr login --name "$registro" --only-show-errors >/dev/null
    docker buildx build --platform linux/amd64 --tag "$IMAGEN" --push "$RAIZ/backend"
    return 0
  fi
  cat "$errores" >&2
  abortar "no se ha podido construir la imagen."
}

# --- Comprobaciones -------------------------------------------------------------------------

esperar_api() {
  local intento codigo
  for intento in $(seq 1 60); do
    codigo="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$URL_API/salud" || true)"
    if [ "$codigo" = "200" ]; then
      informar "  · la API responde 200 en $URL_API/salud."
      return 0
    fi
    [ "$intento" -eq 1 ] && informar "  · esperando a que arranque la API (puede tardar unos minutos)…"
    sleep 10
  done
  abortar "la API no responde 200 en $URL_API/salud tras 10 minutos; revisa los registros de ca-api."
}

# --- Web --------------------------------------------------------------------------------------

# ocultar_token TOKEN: copia la entrada en la salida sustituyendo el token, por si apareciera.
ocultar_token() {
  T_OCULTO="$1" awk '
    BEGIN { t = ENVIRON["T_OCULTO"] }
    { while (t != "" && (i = index($0, t)) > 0) $0 = substr($0, 1, i - 1) "***" substr($0, i + length(t)); print }
  '
}

# El cliente de despliegue de Static Web Apps solo existe para x64: en un Mac Apple Silicon sin
# Rosetta se ejecuta dentro de un contenedor linux/amd64. Es un binario de .NET: en la imagen slim
# necesita los certificados raíz y, como no hay libicu, el modo de globalización invariante.
cliente_swa_nativo() {
  [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" = "x86_64" ] || arch -x86_64 /usr/bin/true 2>/dev/null
}

construir_y_subir_web() {
  local nombre_web token dist
  informar "  · construyendo la web con VITE_API_URL=${URL_API}…"
  (cd "$RAIZ/frontend" && npm ci --no-audit --no-fund --loglevel=error)
  (
    cd "$RAIZ/frontend"
    export VITE_API_URL="$URL_API" VITE_TENANT_ID="$ENTRA_TENANT_ID" VITE_WEB_CLIENT_ID="$WEB_CLIENT_ID"
    export VITE_API_CLIENT_ID="$API_CLIENT_ID"
    npm run build --silent
  )
  dist="$RAIZ/frontend/dist"
  nombre_web="$(salida nombreWeb)"
  token="$(az staticwebapp secrets list --name "$nombre_web" --resource-group "$GRUPO" \
    --query properties.apiKey -o tsv)"
  [ -n "$token" ] || abortar "no he podido obtener el token de despliegue de $nombre_web."
  informar "  · subiendo la web a ${nombre_web}…"
  if cliente_swa_nativo; then
    (
      cd "$RAIZ/frontend"
      export SWA_CLI_DEPLOYMENT_TOKEN="$token"
      npx --yes "@azure/static-web-apps-cli@$VERSION_SWA_CLI" deploy ./dist --env production
    ) 2>&1 | ocultar_token "$token"
  else
    exigir_ordenes docker
    (
      export SWA_CLI_DEPLOYMENT_TOKEN="$token" VERSION_SWA_CLI
      docker run --rm --platform linux/amd64 -e SWA_CLI_DEPLOYMENT_TOKEN -e VERSION_SWA_CLI \
        -e DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 \
        -v "$dist:/web/dist" -w /web "$IMAGEN_NODE_X64" sh -c '
          apt-get update -qq >/dev/null && apt-get install -y -qq ca-certificates >/dev/null \
            && npx --yes "@azure/static-web-apps-cli@$VERSION_SWA_CLI" deploy ./dist --env production'
    ) 2>&1 | ocultar_token "$token"
  fi
}

# --- Datos de demo ----------------------------------------------------------------------------

cargar_datos() {
  local ip
  if [ "$CARGAR_DATOS" != "1" ]; then
    informar "  · CARGAR_DATOS=$CARGAR_DATOS: no se cargan los expedientes de demo."
    return 0
  fi
  if ! grep -q "proveedor_ia" "$RAIZ/backend/src/expedientes/config.py"; then
    informar "  · esta versión no tiene el proveedor de Azure OpenAI: no se cargan los expedientes."
    return 0
  fi
  ip="$(curl -fsS --max-time 10 https://api.ipify.org)" || abortar "no he podido averiguar la IP pública de este equipo."
  az postgres flexible-server firewall-rule create --resource-group "$GRUPO" --server-name "$(salida nombrePostgres)" \
    --name "$REGLA_TEMPORAL" --start-ip-address "$ip" --end-ip-address "$ip" --only-show-errors -o none
  SERVIDOR_CON_REGLA="$(salida nombrePostgres)"
  informar "  · regla temporal $REGLA_TEMPORAL abierta para $ip; cargando los expedientes…"
  (
    # Desde el Mac, sin client id de identidad: DefaultAzureCredential usa la sesión de az.
    unset AZURE_OPENAI_API_KEY AZURE_OPENAI_AD_TOKEN
    DATABASE_URL="$(az keyvault secret show --vault-name "$(salida nombreKeyVault)" --name database-url \
      --query value -o tsv)"
    export DATABASE_URL
    PROVEEDOR_IA=azure
    AZURE_CLIENT_ID_IDENTIDAD=""
    LANGSMITH_TRACING=false
    AZURE_OPENAI_ENDPOINT="$(salida endpointOpenai)"
    AZURE_OPENAI_API_VERSION="$(salida azureOpenaiApiVersion)"
    AZURE_OPENAI_DESPLIEGUE_CHAT="$(salida despliegueChat)"
    AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS="$(salida despliegueEmbeddings)"
    export PROVEEDOR_IA AZURE_CLIENT_ID_IDENTIDAD LANGSMITH_TRACING AZURE_OPENAI_ENDPOINT
    export AZURE_OPENAI_API_VERSION AZURE_OPENAI_DESPLIEGUE_CHAT AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS
    cd "$RAIZ/backend"
    uv run --frozen python -m datos.generar --cargar
  )
  quitar_regla_temporal
}

# --- Resultado --------------------------------------------------------------------------------

escribir_urls() {
  {
    printf '# URL del despliegue en Azure. Las escribe scripts/azure-subir.sh; sin secretos.\n'
    printf 'GRUPO=%s\n' "$GRUPO"
    printf 'URL_API=%s\n' "$URL_API"
    printf 'URL_WEB=%s\n' "$URL_WEB"
    printf 'URL_GESTOR_INTERNA=%s\n' "$(salida urlGestorInterna)"
    printf 'AZURE_OPENAI_ENDPOINT=%s\n' "$(salida endpointOpenai)"
    printf 'REGISTRO=%s\n' "$(salida servidorRegistro)"
    printf 'IMAGEN=%s\n' "$IMAGEN"
    printf 'KEY_VAULT=%s\n' "$(salida nombreKeyVault)"
    printf 'POSTGRES=%s\n' "$(salida fqdnPostgres)"
  } >"$FICHERO_URLS"
}

main() {
  exigir_ordenes az jq openssl curl git npm npx uv
  informar "Comprobando la sesión de Azure y el .env…"
  comprobar_cuenta
  leer_entorno
  informar "Preparando la suscripción y el grupo de recursos…"
  registrar_proveedores
  crear_grupo
  preparar_contrasena_postgres
  preparar_presupuesto

  informar "Fase 1: infraestructura base…"
  desplegar_infraestructura false
  informar "Imagen del backend…"
  construir_imagen
  informar "Fase 2: Container Apps…"
  desplegar_infraestructura true "$IMAGEN"
  URL_API="$(salida urlApi)"
  URL_WEB="$(salida urlWeb)"
  esperar_api

  informar "Entra ID…"
  cambiar_redirect_spa anadir "$URL_WEB"
  informar "Web…"
  construir_y_subir_web
  informar "Datos de demo…"
  cargar_datos

  escribir_urls
  informar ""
  informar "Despliegue terminado."
  informar "  API:  $URL_API"
  informar "  Web:  $URL_WEB"
  informar "  URL guardadas en ${FICHERO_URLS#"$RAIZ"/}"
}

main "$@"

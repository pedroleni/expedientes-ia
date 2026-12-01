# shellcheck shell=bash
# Configuración y funciones comunes de azure-subir.sh y azure-borrar.sh.
#
# Carga lib-graph.sh (informar, abortar, graph, ficheros temporales con permisos 600...).
# Quien la carga define antes DIR_SCRIPTS y RAIZ. Compatible con el bash 3.2 de macOS.

# shellcheck source-path=SCRIPTDIR source=lib-graph.sh
. "$DIR_SCRIPTS/lib-graph.sh"

GRUPO="${GRUPO:-rg-expedientes-demo}"
UBICACION="${UBICACION:-swedencentral}"
UBICACION_POSTGRES="${UBICACION_POSTGRES:-northeurope}"
UBICACION_WEB="${UBICACION_WEB:-eastus2}"
SUSCRIPCION="${SUSCRIPCION:-Azure subscription 1}"
ORIGEN_ENV="${ORIGEN_ENV:-$RAIZ/.env}"

# Fichero con las URL del despliegue (sin secretos y fuera de git).
FICHERO_URLS="$RAIZ/infra/urls-despliegue.env"
APP_WEB_ENTRA="expedientes-web"
NOMBRE_PRESUPUESTO="presupuesto-expedientes"
VERSION_API_PRESUPUESTOS="2023-05-01"
ARM="https://management.azure.com"

# exigir_ordenes ORDEN...: para si falta alguna orden.
exigir_ordenes() {
  local orden
  for orden in "$@"; do
    command -v "$orden" >/dev/null 2>&1 || abortar "falta la orden $orden."
  done
}

# Comprueba la sesión de az: la suscripción esperada y el mismo tenant que el .env.
# Deja SUSCRIPCION_ID.
comprobar_cuenta() {
  local cuenta nombre tenant tenant_env
  cuenta="$(az account show -o json 2>/dev/null)" || abortar "no hay sesión de Azure: ejecuta az login."
  nombre="$(printf '%s' "$cuenta" | jq -r '.name')"
  [ "$nombre" = "$SUSCRIPCION" ] \
    || abortar "la suscripción activa es «${nombre}» y se esperaba «${SUSCRIPCION}» (cámbiala con az account set)."
  tenant="$(printf '%s' "$cuenta" | jq -r '.tenantId')"
  tenant_env="$(leer_variable "$ORIGEN_ENV" ENTRA_TENANT_ID)"
  if [ -n "$tenant_env" ] && [ "$tenant" != "$tenant_env" ]; then
    abortar "la sesión de az es de otro tenant que el de $ORIGEN_ENV."
  fi
  SUSCRIPCION_ID="$(printf '%s' "$cuenta" | jq -r '.id')"
}

existe_grupo() {
  [ "$(az group exists --name "$GRUPO")" = "true" ]
}

# URL del presupuesto del grupo en Azure Resource Manager.
url_presupuesto() {
  printf '%s/subscriptions/%s/resourceGroups/%s/providers/Microsoft.Consumption/budgets/%s?api-version=%s' \
    "$ARM" "$SUSCRIPCION_ID" "$GRUPO" "$NOMBRE_PRESUPUESTO" "$VERSION_API_PRESUPUESTOS"
}

# nombre_recurso TIPO: nombre del primer recurso de ese tipo en el grupo, o vacío.
nombre_recurso() {
  az resource list --resource-group "$GRUPO" --resource-type "$1" --query "[0].name" -o tsv 2>/dev/null || true
}

# cambiar_redirect_spa anadir|quitar URL
# Añade o quita una redirect URI de la SPA expedientes-web sin tocar las demás (localhost se queda).
cambiar_redirect_spa() {
  local accion="$1" url="$2" objeto app actuales nuevas cuerpo
  objeto="$(id_aplicacion "$APP_WEB_ENTRA")" || abortar "no he podido buscar $APP_WEB_ENTRA en Entra ID."
  [ -n "$objeto" ] || abortar "no encuentro la aplicación $APP_WEB_ENTRA en Entra ID (ejecuta antes scripts/entra-crear.sh)."
  app="$(graph GET "$GRAPH/applications/$objeto?\$select=spa")"
  actuales="$(printf '%s' "$app" | jq -c '(.spa.redirectUris // []) | sort')"
  if [ "$accion" = "anadir" ]; then
    nuevas="$(printf '%s' "$actuales" | jq -c --arg url "$url" '(. + [$url]) | unique')"
  else
    nuevas="$(printf '%s' "$actuales" | jq -c --arg url "$url" '. - [$url]')"
  fi
  if [ "$nuevas" = "$actuales" ]; then
    informar "  · $APP_WEB_ENTRA: la redirect URI $url ya estaba como debe."
    return 0
  fi
  cuerpo="$(temporal_nuevo)"
  printf '%s' "$nuevas" | jq '{spa: {redirectUris: .}}' >"$cuerpo"
  graph PATCH "$GRAPH/applications/$objeto" "$cuerpo" >/dev/null
  if [ "$accion" = "anadir" ]; then
    informar "  · $APP_WEB_ENTRA: añadida la redirect URI $url."
  else
    informar "  · $APP_WEB_ENTRA: quitada la redirect URI $url."
  fi
}

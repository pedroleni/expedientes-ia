#!/usr/bin/env bash
# Borra el despliegue de expedientes-ia en Azure con una sola orden:
#
#   1. El presupuesto y el grupo de recursos rg-expedientes-demo, con todo lo que contiene.
#   2. La purga del Key Vault y de la cuenta de Azure OpenAI del grupo: Azure los guarda un
#      tiempo como borrados y no dejaría volver a crearlos con el mismo nombre.
#   3. La redirect URI de la web en la SPA expedientes-web de Entra ID (localhost se queda).
#   4. infra/urls-despliegue.env.
#
# No toca nada fuera del grupo salvo esa redirect URI. Pide confirmación escribiendo el nombre
# del grupo, salvo con --si.
#
# Uso: bash scripts/azure-borrar.sh [--si]
#
# Variables opcionales: GRUPO, SUSCRIPCION y ORIGEN_ENV, como en azure-subir.sh.

set -euo pipefail

DIR_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ="$(cd "$DIR_SCRIPTS/.." && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib-azure.sh
. "$DIR_SCRIPTS/lib-azure.sh"

confirmar() {
  local respuesta
  [ "${1:-}" = "--si" ] && return 0
  [ -t 0 ] || abortar "sin terminal no puedo pedir confirmación: usa --si."
  printf 'Se borrará el grupo %s con todo su contenido. Escribe su nombre para seguir: ' "$GRUPO" >&2
  read -r respuesta
  [ "$respuesta" = "$GRUPO" ] || abortar "cancelado: no se ha borrado nada."
}

# URL de la web: la de la Static Web App del grupo o, si ya no está, la del fichero de URL.
url_web() {
  local host
  host="$(az staticwebapp list --resource-group "$GRUPO" --query "[0].defaultHostname" -o tsv 2>/dev/null || true)"
  if [ -n "$host" ]; then
    printf 'https://%s' "$host"
  else
    leer_variable "$FICHERO_URLS" URL_WEB
  fi
}

borrar_grupo() {
  local almacenes cuentas_ia almacen nombre ubicacion
  almacenes="$(az resource list --resource-group "$GRUPO" --resource-type Microsoft.KeyVault/vaults \
    --query "[].name" -o tsv)"
  cuentas_ia="$(az resource list --resource-group "$GRUPO" --resource-type Microsoft.CognitiveServices/accounts \
    --query "[].[name, location]" -o tsv)"

  if az rest --method get --url "$(url_presupuesto)" -o none 2>/dev/null; then
    az rest --method delete --url "$(url_presupuesto)" -o none
    informar "  · borrado el presupuesto $NOMBRE_PRESUPUESTO."
  fi

  informar "  · borrando el grupo $GRUPO (tarda varios minutos)…"
  az group delete --name "$GRUPO" --yes -o none
  informar "  · grupo $GRUPO borrado."

  for almacen in $almacenes; do
    az keyvault purge --name "$almacen" -o none
    informar "  · purgado el Key Vault $almacen."
  done
  printf '%s\n' "$cuentas_ia" | while read -r nombre ubicacion; do
    [ -n "$nombre" ] || continue
    az cognitiveservices account purge --name "$nombre" --resource-group "$GRUPO" --location "$ubicacion" -o none
    informar "  · purgada la cuenta de Azure OpenAI $nombre."
  done
}

main() {
  local web
  exigir_ordenes az jq
  comprobar_cuenta
  web=""
  if existe_grupo; then
    confirmar "${1:-}"
    web="$(url_web)"
    borrar_grupo
  else
    informar "  · el grupo $GRUPO no existe."
    web="$(leer_variable "$FICHERO_URLS" URL_WEB)"
  fi
  if [ -n "$web" ]; then
    cambiar_redirect_spa quitar "$web"
  fi
  rm -f "$FICHERO_URLS"
  informar "Despliegue en Azure borrado."
}

main "$@"

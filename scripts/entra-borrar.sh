#!/usr/bin/env bash
# Da de baja en Entra ID lo que crea entra-crear.sh:
#   - las aplicaciones expedientes-web, expedientes-api y expedientes-gestor
#     (al borrar cada una, Entra ID borra su service principal, sus
#     consentimientos y sus asignaciones de roles);
#   - los usuarios ana.mercantil@{dominio} y luis.laboral@{dominio};
#   - los grupos exp-equipo-mercantil y exp-equipo-laboral.
#
# Solo toca objetos con esos nombres exactos. Si un nombre aparece repetido,
# se para sin borrar ese objeto. Las aplicaciones, los usuarios y los grupos
# quedan 30 días en «Elementos eliminados» de Entra ID, desde donde se pueden
# restaurar.
#
# No modifica .env, frontend/.env.local ni el fichero de credenciales: tras
# volver a ejecutar entra-crear.sh se sobrescriben solos.
#
# Pide confirmación. Para no preguntar: CONFIRMAR_BORRADO=si.

set -euo pipefail

DIR_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib-graph.sh
. "$DIR_SCRIPTS/lib-graph.sh"

APLICACIONES="expedientes-web expedientes-api expedientes-gestor"
GRUPOS="exp-equipo-mercantil exp-equipo-laboral"
ALIAS_USUARIOS="ana.mercantil luis.laboral"

# borrar_objeto COLECCIÓN FILTRO DESCRIPCIÓN
borrar_objeto() {
  local coleccion="$1" filtro="$2" descripcion="$3" id
  id="$(buscar_id_unico "$coleccion" "$filtro" "$descripcion")"
  if [ -z "$id" ]; then
    informar "  · $descripcion no existe; nada que borrar."
    return 0
  fi
  graph DELETE "$GRAPH/$coleccion/$id" >/dev/null
  informar "  · $descripcion borrado ($id)."
}

command -v az >/dev/null 2>&1 || abortar "falta 'az' en el PATH."
command -v jq >/dev/null 2>&1 || abortar "falta 'jq' en el PATH."
az account show --only-show-errors >/dev/null 2>&1 \
  || abortar "no hay sesión de Azure CLI. Ejecuta 'az login' con una cuenta de administrador del tenant."

TENANT_ID="$(graph GET "$GRAPH/organization?\$select=id" | jq -r '.value[0].id')"
DOMINIO="$(graph GET "$GRAPH/domains" | jq -r '[.value[] | select(.isDefault)][0].id // empty')"
[ -n "$DOMINIO" ] || abortar "no encuentro el dominio predeterminado del tenant."

informar "Se va a borrar del tenant $TENANT_ID:"
informar "  aplicaciones: $APLICACIONES"
informar "  usuarios:     $(for a in $ALIAS_USUARIOS; do printf '%s@%s ' "$a" "$DOMINIO"; done)"
informar "  grupos:       $GRUPOS"

if [ "${CONFIRMAR_BORRADO:-}" != "si" ]; then
  [ -t 0 ] || abortar "sin terminal para confirmar. Usa CONFIRMAR_BORRADO=si para no preguntar."
  printf '¿Seguro? Escribe «borrar» para continuar: ' >&2
  read -r respuesta
  [ "$respuesta" = "borrar" ] || abortar "cancelado; no se ha borrado nada."
fi

informar "Aplicaciones"
for nombre in $APLICACIONES; do
  borrar_objeto applications "displayName eq '$nombre'" "La aplicación $nombre"
done

informar "Usuarios"
for alias in $ALIAS_USUARIOS; do
  borrar_objeto users "userPrincipalName eq '$alias@$DOMINIO'" "El usuario $alias@$DOMINIO"
done

informar "Grupos"
for nombre in $GRUPOS; do
  borrar_objeto groups "displayName eq '$nombre'" "El grupo $nombre"
done

informar "Hecho."

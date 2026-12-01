# shellcheck shell=bash
# Funciones auxiliares para hablar con Microsoft Graph mediante `az rest`.
#
# La cargan entra-crear.sh y entra-borrar.sh con `source`. Compatible con el
# bash 3.2 de macOS: sin arrays asociativos ni `mapfile`.
#
# Reglas que siguen todas las funciones:
# - Los cuerpos de las peticiones se escriben en ficheros temporales con
#   permisos 600, nunca como argumentos, para que no aparezcan en `ps`.
# - Nunca se imprime un cuerpo ni una respuesta: pueden llevar secretos o
#   contraseñas. En caso de error solo se muestra el método, la URL y el
#   mensaje de error de Graph.

GRAPH="https://graph.microsoft.com/v1.0"

# Reintentos ante los retrasos de replicación de Entra ID.
GRAPH_INTENTOS="${GRAPH_INTENTOS:-10}"
GRAPH_ESPERA="${GRAPH_ESPERA:-5}"

# Errores de Graph que suelen deberse a la replicación o a una saturación
# pasajera. El resto falla a la primera.
GRAPH_ERRORES_TRANSITORIOS='Request_ResourceNotFound|does not exist|not present|not found|valid application object|NoBackendAvailable|ServiceUnavailable|Service Unavailable|TooManyRequests|Too Many Requests|timed out|temporarily|Gateway'

umask 077
DIR_TEMPORAL="$(mktemp -d)"
trap 'rm -rf "$DIR_TEMPORAL"' EXIT

# Muestra un mensaje de progreso.
informar() {
  printf '%s\n' "$*" >&2
}

# Muestra un error y termina.
abortar() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

# Devuelve la ruta de un fichero temporal nuevo (permisos 600).
temporal_nuevo() {
  mktemp "$DIR_TEMPORAL/cuerpo.XXXXXX"
}

# Codifica un texto para usarlo dentro de una URL.
codificar_url() {
  printf '%s' "$1" | jq -sRr @uri
}

# exigir_id VALOR DESCRIPCIÓN: para si Graph no ha devuelto un id.
exigir_id() {
  if [ -z "$1" ] || [ "$1" = "null" ]; then
    abortar "Graph no ha devuelto el id de $2."
  fi
}

# Genera un GUID en minúsculas.
guid_nuevo() {
  uuidgen | tr '[:upper:]' '[:lower:]'
}

# Fecha UTC en ISO 8601 desplazada N días respecto a ahora (BSD y GNU date).
fecha_utc_mas_dias() {
  date -u -v+"$1"d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null \
    || date -u -d "+$1 days" +%Y-%m-%dT%H:%M:%SZ
}

# graph MÉTODO URL [FICHERO_CUERPO]
# Llama a Graph y escribe la respuesta JSON en la salida estándar. Reintenta
# los errores transitorios; con cualquier otro, falla y muestra el error.
graph() {
  local metodo="$1" url="$2" cuerpo="${3:-}"
  local intento=1 salida errores
  errores="$(temporal_nuevo)"
  while :; do
    if [ -n "$cuerpo" ]; then
      if salida="$(az rest --only-show-errors --method "$metodo" --url "$url" \
        --headers "Content-Type=application/json" --body "@$cuerpo" 2>"$errores")"; then
        printf '%s' "$salida"
        return 0
      fi
    else
      if salida="$(az rest --only-show-errors --method "$metodo" --url "$url" 2>"$errores")"; then
        printf '%s' "$salida"
        return 0
      fi
    fi
    if [ "$intento" -ge "$GRAPH_INTENTOS" ] || ! grep -qiE "$GRAPH_ERRORES_TRANSITORIOS" "$errores"; then
      informar "Falló $metodo $url (intento $intento):"
      cat "$errores" >&2
      return 1
    fi
    informar "  · $metodo aún no disponible (intento $intento de $GRAPH_INTENTOS); espero ${GRAPH_ESPERA} s por la replicación de Entra ID."
    sleep "$GRAPH_ESPERA"
    intento=$((intento + 1))
  done
}

# buscar_ids COLECCIÓN FILTRO
# Devuelve un id por línea de los objetos de la colección que cumplen el filtro
# OData, por ejemplo: buscar_ids applications "displayName eq 'x'".
buscar_ids() {
  local coleccion="$1" filtro="$2"
  graph GET "$GRAPH/$coleccion?\$filter=$(codificar_url "$filtro")&\$select=id" \
    | jq -r '.value[].id'
}

# buscar_id_unico COLECCIÓN FILTRO DESCRIPCIÓN
# Devuelve el id del único objeto que cumple el filtro, o nada si no hay
# ninguno. Si hay más de uno, para: no se elige uno al azar.
buscar_id_unico() {
  local coleccion="$1" filtro="$2" descripcion="$3" ids cuantos
  ids="$(buscar_ids "$coleccion" "$filtro")" || return 1
  cuantos="$(printf '%s' "$ids" | grep -c . || true)"
  if [ "$cuantos" -gt 1 ]; then
    abortar "hay $cuantos objetos para $descripcion en '$coleccion'. Resuélvelo a mano antes de seguir."
  fi
  printf '%s' "$ids"
}

# id_aplicacion NOMBRE: id de objeto de la app con ese displayName, o vacío.
id_aplicacion() {
  buscar_id_unico applications "displayName eq '$1'" "la aplicación $1"
}

# id_service_principal APP_ID: id del service principal de esa app, o vacío.
id_service_principal() {
  buscar_id_unico servicePrincipals "appId eq '$1'" "el service principal de $1"
}

# id_grupo NOMBRE: id del grupo con ese displayName, o vacío.
id_grupo() {
  buscar_id_unico groups "displayName eq '$1'" "el grupo $1"
}

# id_usuario UPN: id del usuario con ese userPrincipalName, o vacío.
id_usuario() {
  buscar_id_unico users "userPrincipalName eq '$1'" "el usuario $1"
}

# leer_variable FICHERO CLAVE: valor de CLAVE=valor en un fichero .env.
leer_variable() {
  [ -f "$1" ] || return 0
  CLAVE="$2" awk '
    BEGIN { clave = ENVIRON["CLAVE"] "=" }
    index($0, clave) == 1 { print substr($0, length(clave) + 1); exit }
  ' "$1"
}

# escribir_variable FICHERO CLAVE VALOR
# Sustituye la línea CLAVE=... o la añade al final si no existe. El valor viaja
# por el entorno, no como argumento. Conserva los permisos del fichero.
escribir_variable() {
  local fichero="$1" temporal
  temporal="$(temporal_nuevo)"
  [ -f "$fichero" ] || : >"$fichero"
  CLAVE="$2" VALOR="$3" awk '
    BEGIN { clave = ENVIRON["CLAVE"]; valor = ENVIRON["VALOR"]; hecho = 0 }
    index($0, clave "=") == 1 { if (!hecho) print clave "=" valor; hecho = 1; next }
    { print }
    END { if (!hecho) print clave "=" valor }
  ' "$fichero" >"$temporal"
  cat "$temporal" >"$fichero"
}

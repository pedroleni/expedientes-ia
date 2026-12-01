#!/usr/bin/env bash
# Da de alta en Entra ID todo lo que necesita expedientes-ia:
#
#   expedientes-gestor  API del gestor documental. Tokens v2, claim `groups`,
#                       ámbito delegado Documentos.Gestionar y roles de
#                       aplicación Documentos.Leer y Documentos.ArchivarValidado
#                       (este último se define pero no se asigna a nadie).
#   expedientes-api     API de FastAPI. Tokens v2, claim `groups`, ámbito
#                       Expedientes.Usar, roles de usuario Abogado y Auditor,
#                       secreto de cliente de 30 días, permiso delegado
#                       Documentos.Gestionar (para On-Behalf-Of) y permiso de
#                       aplicación Documentos.Leer (identidad del agente lector).
#   expedientes-web     SPA de React con redirect http://localhost:5173 y
#                       permiso delegado Expedientes.Usar.
#   Grupos de seguridad exp-equipo-mercantil y exp-equipo-laboral.
#   Usuarios ana.mercantil@{dominio} y luis.laboral@{dominio}, cada uno en su
#   grupo y con el rol Abogado asignado directamente (la asignación a grupos
#   exige Entra ID P1).
#
# El consentimiento de administrador se concede por Graph, que es lo mismo que
# hace `az ad app permission admin-consent` pero sin depender del portal:
#   - permisos delegados: oauth2PermissionGrant con consentType=AllPrincipals;
#   - permiso de aplicación: POST /servicePrincipals/{gestor}/appRoleAssignedTo.
# La SPA recibe además openid, profile y offline_access de Microsoft Graph con
# consentimiento de administrador, para que el primer inicio de sesión de los
# usuarios de prueba no pida consentimiento.
#
# Es idempotente: busca cada objeto por su nombre antes de crearlo, reutiliza
# los ids de ámbitos y roles que ya existan y no duplica concesiones,
# asignaciones ni pertenencias. Si un nombre aparece repetido en el tenant, se
# para y no elige ninguno.
#
# Secreto de cliente: se reutiliza si el de DESTINO_ENV sigue vigente en la app
# (coinciden los tres primeros caracteres y le quedan más de 7 días). Si no, se
# crea uno nuevo de 30 días, se escribe en DESTINO_ENV y se retiran los
# anteriores que creó este script (los que se llaman «desarrollo-local»).
#
# Contraseñas: las de los usuarios de prueba van solo a DESTINO_CREDENCIALES
# (permisos 600). Si el usuario ya existe y su contraseña está en ese fichero,
# no se toca; si no está, se le pone una nueva.
#
# Requisitos: `az login` con una cuenta de administrador del tenant, jq,
# openssl y uuidgen.
#
# Variables opcionales:
#   DESTINO_ENV            .env del backend (por defecto, <repo>/.env)
#   DESTINO_ENV_FRONT      .env.local del front (por defecto, <repo>/frontend/.env.local)
#   DESTINO_CREDENCIALES   contraseñas de prueba (por defecto,
#                          <repo>/../expedientes-ia-privado/credenciales-prueba.txt)
#
# Nunca imprime el secreto de cliente ni las contraseñas.

set -euo pipefail

DIR_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ="$(cd "$DIR_SCRIPTS/.." && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib-graph.sh
. "$DIR_SCRIPTS/lib-graph.sh"

DESTINO_ENV="${DESTINO_ENV:-$RAIZ/.env}"
DESTINO_ENV_FRONT="${DESTINO_ENV_FRONT:-$RAIZ/frontend/.env.local}"
DESTINO_CREDENCIALES="${DESTINO_CREDENCIALES:-$RAIZ/../expedientes-ia-privado/credenciales-prueba.txt}"

APP_GESTOR="expedientes-gestor"
APP_API="expedientes-api"
APP_WEB="expedientes-web"
GRUPO_MERCANTIL="exp-equipo-mercantil"
GRUPO_LABORAL="exp-equipo-laboral"
REDIRECCION_SPA="http://localhost:5173"
URL_API_LOCAL="http://localhost:8010"
NOMBRE_SECRETO="desarrollo-local"
DIAS_SECRETO=30
DIAS_MINIMOS_SECRETO=7
# appId de Microsoft Graph, igual en todos los tenants.
GRAPH_APP_ID="00000003-0000-0000-c000-000000000000"

# --------------------------------------------------------------------------
# Comprobaciones previas
# --------------------------------------------------------------------------

comprobar_requisitos() {
  local orden
  for orden in az jq openssl uuidgen; do
    command -v "$orden" >/dev/null 2>&1 || abortar "falta '$orden' en el PATH."
  done
  az account show --only-show-errors >/dev/null 2>&1 \
    || abortar "no hay sesión de Azure CLI. Ejecuta 'az login' con una cuenta de administrador del tenant."
  [ -d "$(dirname "$DESTINO_CREDENCIALES")" ] \
    || abortar "no existe la carpeta de $DESTINO_CREDENCIALES. Créala (fuera del repositorio) antes de seguir."
  [ -d "$(dirname "$DESTINO_ENV")" ] || abortar "no existe la carpeta de $DESTINO_ENV."
}

# --------------------------------------------------------------------------
# Ayudas
# --------------------------------------------------------------------------

# id_o_nuevo JSON RUTA VALOR: id del elemento de la lista RUTA cuyo `value` es
# VALOR, o un GUID nuevo si no existe. Así no cambian los ids ya publicados.
id_o_nuevo() {
  local id
  id="$(printf '%s' "$1" | jq -r --arg v "$3" "($2 // [])[] | select(.value == \$v) | .id")" || return 1
  id="$(printf '%s' "$id" | head -n 1)"
  [ -n "$id" ] || id="$(guid_nuevo)"
  printf '%s' "$id"
}

# Definición jq que fusiona la lista deseada con la actual: los elementos
# deseados sustituyen a los que tienen el mismo `value` y se conservan los que
# no son nuestros (Graph no deja quitar ámbitos o roles activos de golpe).
# shellcheck disable=SC2016
JQ_FUSIONAR='
  def fusionar(deseados; actuales):
    (deseados | map(.value)) as $valores
    | deseados + [ (actuales // [])[] | select(.value as $v | ($valores | any(. == $v)) | not) ];
'

# Contraseña aleatoria de 24 caracteres con mayúsculas, minúsculas, cifras y
# un símbolo.
contrasena_nueva() {
  local base
  base="$(openssl rand -base64 30 | tr -d '/+=\n' | cut -c1-20)" || return 1
  printf '%sAa7!' "$base"
}

# --------------------------------------------------------------------------
# Aplicaciones y service principals
# --------------------------------------------------------------------------

# asegurar_aplicacion NOMBRE VARIABLE: crea la app si no existe y deja su id
# de objeto en VARIABLE.
asegurar_aplicacion() {
  local nombre="$1" variable="$2" id cuerpo
  id="$(id_aplicacion "$nombre")"
  if [ -z "$id" ]; then
    cuerpo="$(temporal_nuevo)"
    jq -n --arg nombre "$nombre" '{displayName: $nombre, signInAudience: "AzureADMyOrg"}' >"$cuerpo"
    id="$(graph POST "$GRAPH/applications" "$cuerpo" | jq -r '.id')"
    exigir_id "$id" "la aplicación $nombre"
    informar "  · Aplicación $nombre creada."
  else
    informar "  · Aplicación $nombre ya existía; se reutiliza."
  fi
  printf -v "$variable" '%s' "$id"
}

# asegurar_service_principal APP_ID NOMBRE VARIABLE
asegurar_service_principal() {
  local app_id="$1" nombre="$2" variable="$3" id cuerpo
  id="$(id_service_principal "$app_id")"
  if [ -z "$id" ]; then
    cuerpo="$(temporal_nuevo)"
    jq -n --arg appId "$app_id" '{appId: $appId}' >"$cuerpo"
    id="$(graph POST "$GRAPH/servicePrincipals" "$cuerpo" | jq -r '.id')"
    exigir_id "$id" "el service principal de $nombre"
    informar "  · Service principal de $nombre creado."
  else
    informar "  · Service principal de $nombre ya existía."
  fi
  printf -v "$variable" '%s' "$id"
}

configurar_gestor() {
  local app cuerpo
  app="$(graph GET "$GRAPH/applications/$GESTOR_OBJ")"
  GESTOR_APP_ID="$(printf '%s' "$app" | jq -r '.appId')"
  ID_DOCUMENTOS_GESTIONAR="$(id_o_nuevo "$app" '.api.oauth2PermissionScopes' 'Documentos.Gestionar')"
  ID_DOCUMENTOS_LEER="$(id_o_nuevo "$app" '.appRoles' 'Documentos.Leer')"
  ID_DOCUMENTOS_ARCHIVAR="$(id_o_nuevo "$app" '.appRoles' 'Documentos.ArchivarValidado')"

  cuerpo="$(temporal_nuevo)"
  printf '%s' "$app" | jq \
    --arg appId "$GESTOR_APP_ID" \
    --arg idGestionar "$ID_DOCUMENTOS_GESTIONAR" \
    --arg idLeer "$ID_DOCUMENTOS_LEER" \
    --arg idArchivar "$ID_DOCUMENTOS_ARCHIVAR" \
    "$JQ_FUSIONAR"'
    {
      identifierUris: (((.identifierUris // []) + ["api://" + $appId]) | unique),
      groupMembershipClaims: "SecurityGroup",
      api: ((.api // {}) + {
        requestedAccessTokenVersion: 2,
        oauth2PermissionScopes: fusionar([{
          id: $idGestionar,
          value: "Documentos.Gestionar",
          type: "Admin",
          isEnabled: true,
          adminConsentDisplayName: "Gestionar documentos en nombre del usuario",
          adminConsentDescription: "Permite leer y archivar documentos del gestor documental en nombre del usuario que ha iniciado sesión, con sus permisos.",
          userConsentDisplayName: "Gestionar tus documentos",
          userConsentDescription: "Permite leer y archivar documentos del gestor documental en tu nombre."
        }]; .api.oauth2PermissionScopes)
      }),
      appRoles: fusionar([
        {
          id: $idLeer,
          value: "Documentos.Leer",
          displayName: "Leer documentos",
          description: "Lectura de documentos y expedientes del gestor con identidad de aplicación.",
          allowedMemberTypes: ["Application"],
          isEnabled: true
        },
        {
          id: $idArchivar,
          value: "Documentos.ArchivarValidado",
          displayName: "Archivar documentos validados",
          description: "Archivado automático de documentos cuyo número de procedimiento ha comprobado el propio gestor.",
          allowedMemberTypes: ["Application"],
          isEnabled: true
        }
      ]; .appRoles)
    }' >"$cuerpo"
  graph PATCH "$GRAPH/applications/$GESTOR_OBJ" "$cuerpo" >/dev/null
  informar "  · $APP_GESTOR configurada (api://$GESTOR_APP_ID, Documentos.Gestionar, Documentos.Leer, Documentos.ArchivarValidado)."
}

configurar_api() {
  local app cuerpo
  app="$(graph GET "$GRAPH/applications/$API_OBJ")"
  API_APP_ID="$(printf '%s' "$app" | jq -r '.appId')"
  ID_EXPEDIENTES_USAR="$(id_o_nuevo "$app" '.api.oauth2PermissionScopes' 'Expedientes.Usar')"
  ID_ABOGADO="$(id_o_nuevo "$app" '.appRoles' 'Abogado')"
  ID_AUDITOR="$(id_o_nuevo "$app" '.appRoles' 'Auditor')"

  cuerpo="$(temporal_nuevo)"
  printf '%s' "$app" | jq \
    --arg appId "$API_APP_ID" \
    --arg idUsar "$ID_EXPEDIENTES_USAR" \
    --arg idAbogado "$ID_ABOGADO" \
    --arg idAuditor "$ID_AUDITOR" \
    --arg gestorAppId "$GESTOR_APP_ID" \
    --arg idGestionar "$ID_DOCUMENTOS_GESTIONAR" \
    --arg idLeer "$ID_DOCUMENTOS_LEER" \
    "$JQ_FUSIONAR"'
    {
      identifierUris: (((.identifierUris // []) + ["api://" + $appId]) | unique),
      groupMembershipClaims: "SecurityGroup",
      api: ((.api // {}) + {
        requestedAccessTokenVersion: 2,
        oauth2PermissionScopes: fusionar([{
          id: $idUsar,
          value: "Expedientes.Usar",
          type: "Admin",
          isEnabled: true,
          adminConsentDisplayName: "Usar expedientes-ia",
          adminConsentDescription: "Permite a la aplicación web llamar a la API de expedientes en nombre del usuario que ha iniciado sesión.",
          userConsentDisplayName: "Usar expedientes-ia",
          userConsentDescription: "Permite a la aplicación web llamar a la API de expedientes en tu nombre."
        }]; .api.oauth2PermissionScopes)
      }),
      appRoles: fusionar([
        {
          id: $idAbogado,
          value: "Abogado",
          displayName: "Abogado",
          description: "Revisa las propuestas de archivo y decide sobre ellas.",
          allowedMemberTypes: ["User"],
          isEnabled: true
        },
        {
          id: $idAuditor,
          value: "Auditor",
          displayName: "Auditor",
          description: "Consulta lo archivado y su auditoría sin decidir.",
          allowedMemberTypes: ["User"],
          isEnabled: true
        }
      ]; .appRoles),
      requiredResourceAccess: [{
        resourceAppId: $gestorAppId,
        resourceAccess: [
          {id: $idGestionar, type: "Scope"},
          {id: $idLeer, type: "Role"}
        ]
      }]
    }' >"$cuerpo"
  graph PATCH "$GRAPH/applications/$API_OBJ" "$cuerpo" >/dev/null
  informar "  · $APP_API configurada (api://$API_APP_ID, Expedientes.Usar, Abogado, Auditor, permisos sobre el gestor)."
}

configurar_web() {
  local app cuerpo
  app="$(graph GET "$GRAPH/applications/$WEB_OBJ")"
  WEB_APP_ID="$(printf '%s' "$app" | jq -r '.appId')"

  cuerpo="$(temporal_nuevo)"
  printf '%s' "$app" | jq \
    --arg redireccion "$REDIRECCION_SPA" \
    --arg apiAppId "$API_APP_ID" \
    --arg idUsar "$ID_EXPEDIENTES_USAR" \
    --arg graphAppId "$GRAPH_APP_ID" \
    --argjson ambitosGraph "$AMBITOS_GRAPH_RRA" \
    '{
      spa: {redirectUris: (((.spa.redirectUris // []) + [$redireccion]) | unique)},
      requiredResourceAccess: [
        {resourceAppId: $apiAppId, resourceAccess: [{id: $idUsar, type: "Scope"}]},
        {resourceAppId: $graphAppId, resourceAccess: $ambitosGraph}
      ]
    }' >"$cuerpo"
  graph PATCH "$GRAPH/applications/$WEB_OBJ" "$cuerpo" >/dev/null
  informar "  · $APP_WEB configurada (SPA $REDIRECCION_SPA, Expedientes.Usar, openid, profile, offline_access)."
}

# Busca el service principal de Microsoft Graph y los ids de openid, profile y
# offline_access para pedirlos desde la SPA.
leer_ambitos_graph() {
  local sp
  sp="$(graph GET "$GRAPH/servicePrincipals?\$filter=$(codificar_url "appId eq '$GRAPH_APP_ID'")&\$select=id,oauth2PermissionScopes")"
  GRAPH_SP="$(printf '%s' "$sp" | jq -r '.value[0].id // empty')"
  [ -n "$GRAPH_SP" ] || abortar "no encuentro el service principal de Microsoft Graph en el tenant."
  AMBITOS_GRAPH_RRA="$(printf '%s' "$sp" | jq -c '
    [.value[0].oauth2PermissionScopes[]
      | select(.value == "openid" or .value == "profile" or .value == "offline_access")
      | {id: .id, type: "Scope"}]')"
  [ "$(printf '%s' "$AMBITOS_GRAPH_RRA" | jq 'length')" -eq 3 ] \
    || abortar "no encuentro openid, profile y offline_access en Microsoft Graph."
}

# --------------------------------------------------------------------------
# Secreto de cliente de expedientes-api
# --------------------------------------------------------------------------

asegurar_secreto_api() {
  local app secreto_actual cliente_actual limite cuerpo respuesta secreto clave_nueva claves_viejas clave
  app="$(graph GET "$GRAPH/applications/$API_OBJ?\$select=id,passwordCredentials")"
  secreto_actual="$(leer_variable "$DESTINO_ENV" API_CLIENT_SECRET)"
  cliente_actual="$(leer_variable "$DESTINO_ENV" API_CLIENT_ID)"
  limite="$(fecha_utc_mas_dias "$DIAS_MINIMOS_SECRETO")"

  if [ -n "$secreto_actual" ] && [ "$cliente_actual" = "$API_APP_ID" ] \
    && printf '%s' "$app" | PISTA="${secreto_actual:0:3}" LIMITE="$limite" NOMBRE="$NOMBRE_SECRETO" jq -e '
      any(.passwordCredentials[]?;
        .displayName == env.NOMBRE
        and .hint == env.PISTA
        and (.endDateTime[0:19] > env.LIMITE[0:19]))' >/dev/null; then
    SECRETO_ESTADO="reutilizado (sigue vigente)"
    informar "  · El secreto de $DESTINO_ENV sigue vigente; se reutiliza."
    return 0
  fi

  cuerpo="$(temporal_nuevo)"
  jq -n --arg nombre "$NOMBRE_SECRETO" --arg fin "$(fecha_utc_mas_dias "$DIAS_SECRETO")" \
    '{passwordCredential: {displayName: $nombre, endDateTime: $fin}}' >"$cuerpo"
  respuesta="$(graph POST "$GRAPH/applications/$API_OBJ/addPassword" "$cuerpo")"
  secreto="$(printf '%s' "$respuesta" | jq -r '.secretText')"
  clave_nueva="$(printf '%s' "$respuesta" | jq -r '.keyId')"
  [ -n "$secreto" ] && [ "$secreto" != "null" ] || abortar "Graph no ha devuelto el secreto de cliente."

  # Se escribe enseguida: si algo falla después, el secreto no se pierde.
  escribir_variable "$DESTINO_ENV" API_CLIENT_ID "$API_APP_ID"
  escribir_variable "$DESTINO_ENV" API_CLIENT_SECRET "$secreto"
  chmod 600 "$DESTINO_ENV"
  secreto=""
  respuesta=""
  SECRETO_ESTADO="nuevo, caduca en $DIAS_SECRETO días"
  informar "  · Secreto de cliente nuevo ($DIAS_SECRETO días) guardado en $DESTINO_ENV."

  # Retira los secretos anteriores que creó este script.
  claves_viejas="$(printf '%s' "$app" | jq -r --arg nombre "$NOMBRE_SECRETO" --arg nueva "$clave_nueva" \
    '.passwordCredentials[]? | select(.displayName == $nombre and .keyId != $nueva) | .keyId')"
  for clave in $claves_viejas; do
    cuerpo="$(temporal_nuevo)"
    jq -n --arg clave "$clave" '{keyId: $clave}' >"$cuerpo"
    graph POST "$GRAPH/applications/$API_OBJ/removePassword" "$cuerpo" >/dev/null
    informar "  · Retirado el secreto anterior $clave."
  done
}

# --------------------------------------------------------------------------
# Consentimiento y asignaciones
# --------------------------------------------------------------------------

# conceder_delegado SP_CLIENTE SP_RECURSO "ámbito1 ámbito2" DESCRIPCIÓN
# Consentimiento de administrador para todos los usuarios (AllPrincipals).
conceder_delegado() {
  local cliente="$1" recurso="$2" ambitos="$3" descripcion="$4" concesiones concesion faltan cuerpo
  concesiones="$(graph GET "$GRAPH/oauth2PermissionGrants?\$filter=$(codificar_url "clientId eq '$cliente'")")"
  concesion="$(printf '%s' "$concesiones" | jq -c --arg r "$recurso" \
    '[.value[] | select(.resourceId == $r and .consentType == "AllPrincipals")][0] // empty')"
  cuerpo="$(temporal_nuevo)"
  if [ -z "$concesion" ]; then
    jq -n --arg c "$cliente" --arg r "$recurso" --arg s "$ambitos" \
      '{clientId: $c, consentType: "AllPrincipals", resourceId: $r, scope: $s}' >"$cuerpo"
    graph POST "$GRAPH/oauth2PermissionGrants" "$cuerpo" >/dev/null
    informar "  · Consentimiento concedido: $descripcion."
    return 0
  fi
  faltan="$(printf '%s' "$concesion" | jq -r --arg s "$ambitos" \
    '((.scope // "") | split(" ")) as $actuales | [($s | split(" "))[] | select(. as $a | ($actuales | any(.[]; . == $a)) | not)] | join(" ")')"
  if [ -z "$faltan" ]; then
    informar "  · Consentimiento ya concedido: $descripcion."
    return 0
  fi
  printf '%s' "$concesion" | jq --arg s "$ambitos" \
    '{scope: ((((.scope // "") | split(" ")) + ($s | split(" "))) | map(select(. != "")) | unique | join(" "))}' >"$cuerpo"
  graph PATCH "$GRAPH/oauth2PermissionGrants/$(printf '%s' "$concesion" | jq -r '.id')" "$cuerpo" >/dev/null
  informar "  · Consentimiento ampliado con '$faltan': $descripcion."
}

# asignar_rol SP_RECURSO ID_PRINCIPAL ID_ROL DESCRIPCIÓN
asignar_rol() {
  local recurso="$1" principal="$2" rol="$3" descripcion="$4" asignaciones cuerpo
  asignaciones="$(graph GET "$GRAPH/servicePrincipals/$recurso/appRoleAssignedTo")"
  if printf '%s' "$asignaciones" | jq -e --arg p "$principal" --arg r "$rol" \
    'any(.value[]; .principalId == $p and .appRoleId == $r)' >/dev/null; then
    informar "  · Ya asignado: $descripcion."
    return 0
  fi
  cuerpo="$(temporal_nuevo)"
  jq -n --arg p "$principal" --arg r "$recurso" --arg rol "$rol" \
    '{principalId: $p, resourceId: $r, appRoleId: $rol}' >"$cuerpo"
  graph POST "$GRAPH/servicePrincipals/$recurso/appRoleAssignedTo" "$cuerpo" >/dev/null
  informar "  · Asignado: $descripcion."
}

# --------------------------------------------------------------------------
# Grupos y usuarios
# --------------------------------------------------------------------------

# asegurar_grupo NOMBRE DESCRIPCIÓN VARIABLE
asegurar_grupo() {
  local nombre="$1" descripcion="$2" variable="$3" id cuerpo
  id="$(id_grupo "$nombre")"
  if [ -z "$id" ]; then
    cuerpo="$(temporal_nuevo)"
    jq -n --arg n "$nombre" --arg d "$descripcion" \
      '{displayName: $n, description: $d, mailEnabled: false, mailNickname: $n, securityEnabled: true}' >"$cuerpo"
    id="$(graph POST "$GRAPH/groups" "$cuerpo" | jq -r '.id')"
    exigir_id "$id" "el grupo $nombre"
    informar "  · Grupo $nombre creado."
  else
    informar "  · Grupo $nombre ya existía."
  fi
  printf -v "$variable" '%s' "$id"
}

# asegurar_usuario NOMBRE_VISIBLE ALIAS VARIABLE_ID
# Crea el usuario con una contraseña aleatoria, o le pone una nueva si ya
# existe pero su contraseña no está en DESTINO_CREDENCIALES.
asegurar_usuario() {
  local visible="$1" alias="$2" variable="$3" upn id contrasena cuerpo
  upn="$alias@$DOMINIO"
  id="$(id_usuario "$upn")"
  contrasena="$(leer_variable "$DESTINO_CREDENCIALES" "$upn")"
  cuerpo="$(temporal_nuevo)"
  if [ -z "$id" ]; then
    contrasena="$(contrasena_nueva)"
    CONTRASENA="$contrasena" jq -n --arg visible "$visible" --arg alias "$alias" --arg upn "$upn" '{
      accountEnabled: true,
      displayName: $visible,
      mailNickname: $alias,
      userPrincipalName: $upn,
      passwordProfile: {forceChangePasswordNextSignIn: false, password: env.CONTRASENA}
    }' >"$cuerpo"
    id="$(graph POST "$GRAPH/users" "$cuerpo" | jq -r '.id')"
    exigir_id "$id" "el usuario $upn"
    informar "  · Usuario $upn creado."
  elif [ -z "$contrasena" ]; then
    contrasena="$(contrasena_nueva)"
    CONTRASENA="$contrasena" jq -n \
      '{passwordProfile: {forceChangePasswordNextSignIn: false, password: env.CONTRASENA}}' >"$cuerpo"
    graph PATCH "$GRAPH/users/$id" "$cuerpo" >/dev/null
    informar "  · Usuario $upn ya existía sin contraseña guardada; se le ha puesto una nueva."
  else
    informar "  · Usuario $upn ya existía; se conserva su contraseña."
  fi
  : >"$cuerpo"
  escribir_variable "$DESTINO_CREDENCIALES" "$upn" "$contrasena"
  chmod 600 "$DESTINO_CREDENCIALES"
  contrasena=""
  printf -v "$variable" '%s' "$id"
}

# anadir_a_grupo ID_GRUPO ID_USUARIO DESCRIPCIÓN
anadir_a_grupo() {
  local grupo="$1" usuario="$2" descripcion="$3" miembros cuerpo
  miembros="$(graph GET "$GRAPH/groups/$grupo/members?\$select=id")"
  if printf '%s' "$miembros" | jq -e --arg u "$usuario" 'any(.value[]; .id == $u)' >/dev/null; then
    informar "  · $descripcion ya era miembro."
    return 0
  fi
  cuerpo="$(temporal_nuevo)"
  jq -n --arg u "$GRAPH/directoryObjects/$usuario" '{"@odata.id": $u}' >"$cuerpo"
  graph POST "$GRAPH/groups/$grupo/members/\$ref" "$cuerpo" >/dev/null
  informar "  · $descripcion añadido al grupo."
}

preparar_credenciales() {
  if [ ! -f "$DESTINO_CREDENCIALES" ]; then
    printf '%s\n' "# Usuarios de prueba de expedientes-ia (UPN=contraseña). No versionar." >"$DESTINO_CREDENCIALES"
  fi
  chmod 600 "$DESTINO_CREDENCIALES"
}

# --------------------------------------------------------------------------
# Programa
# --------------------------------------------------------------------------

comprobar_requisitos

informar "Tenant y dominio"
TENANT_ID="$(graph GET "$GRAPH/organization?\$select=id" | jq -r '.value[0].id')"
DOMINIO="$(graph GET "$GRAPH/domains" | jq -r '[.value[] | select(.isDefault)][0].id // empty')"
[ -n "$TENANT_ID" ] || abortar "no he podido leer el id del tenant."
[ -n "$DOMINIO" ] || abortar "no encuentro el dominio predeterminado del tenant."
informar "  · Tenant $TENANT_ID, dominio $DOMINIO."

informar "Aplicaciones"
asegurar_aplicacion "$APP_GESTOR" GESTOR_OBJ
asegurar_aplicacion "$APP_API" API_OBJ
asegurar_aplicacion "$APP_WEB" WEB_OBJ
leer_ambitos_graph
configurar_gestor
configurar_api
configurar_web

informar "Service principals"
asegurar_service_principal "$GESTOR_APP_ID" "$APP_GESTOR" GESTOR_SP
asegurar_service_principal "$API_APP_ID" "$APP_API" API_SP
asegurar_service_principal "$WEB_APP_ID" "$APP_WEB" WEB_SP

informar "Secreto de cliente de $APP_API"
asegurar_secreto_api

informar "Consentimiento de administrador y permiso de aplicación"
conceder_delegado "$API_SP" "$GESTOR_SP" "Documentos.Gestionar" "$APP_API → $APP_GESTOR (Documentos.Gestionar)"
asignar_rol "$GESTOR_SP" "$API_SP" "$ID_DOCUMENTOS_LEER" "$APP_API → $APP_GESTOR (Documentos.Leer)"
conceder_delegado "$WEB_SP" "$API_SP" "Expedientes.Usar" "$APP_WEB → $APP_API (Expedientes.Usar)"
conceder_delegado "$WEB_SP" "$GRAPH_SP" "openid profile offline_access" "$APP_WEB → Microsoft Graph (openid profile offline_access)"

informar "Grupos"
asegurar_grupo "$GRUPO_MERCANTIL" "Equipo Mercantil de expedientes-ia" GRUPO_MERCANTIL_ID
asegurar_grupo "$GRUPO_LABORAL" "Equipo Laboral de expedientes-ia" GRUPO_LABORAL_ID

informar "Usuarios de prueba"
preparar_credenciales
asegurar_usuario "Ana Mercantil" "ana.mercantil" ANA_ID
asegurar_usuario "Luis Laboral" "luis.laboral" LUIS_ID
anadir_a_grupo "$GRUPO_MERCANTIL_ID" "$ANA_ID" "ana.mercantil@$DOMINIO → $GRUPO_MERCANTIL"
anadir_a_grupo "$GRUPO_LABORAL_ID" "$LUIS_ID" "luis.laboral@$DOMINIO → $GRUPO_LABORAL"
asignar_rol "$API_SP" "$ANA_ID" "$ID_ABOGADO" "rol Abogado a ana.mercantil@$DOMINIO"
asignar_rol "$API_SP" "$LUIS_ID" "$ID_ABOGADO" "rol Abogado a luis.laboral@$DOMINIO"

informar "Ficheros de entorno"
escribir_variable "$DESTINO_ENV" ENTRA_TENANT_ID "$TENANT_ID"
escribir_variable "$DESTINO_ENV" API_CLIENT_ID "$API_APP_ID"
escribir_variable "$DESTINO_ENV" GESTOR_CLIENT_ID "$GESTOR_APP_ID"
escribir_variable "$DESTINO_ENV" WEB_CLIENT_ID "$WEB_APP_ID"
escribir_variable "$DESTINO_ENV" GRUPO_MERCANTIL_ID "$GRUPO_MERCANTIL_ID"
escribir_variable "$DESTINO_ENV" GRUPO_LABORAL_ID "$GRUPO_LABORAL_ID"
chmod 600 "$DESTINO_ENV"
informar "  · $DESTINO_ENV actualizado."

mkdir -p "$(dirname "$DESTINO_ENV_FRONT")"
escribir_variable "$DESTINO_ENV_FRONT" VITE_TENANT_ID "$TENANT_ID"
escribir_variable "$DESTINO_ENV_FRONT" VITE_WEB_CLIENT_ID "$WEB_APP_ID"
escribir_variable "$DESTINO_ENV_FRONT" VITE_API_CLIENT_ID "$API_APP_ID"
escribir_variable "$DESTINO_ENV_FRONT" VITE_API_URL "$URL_API_LOCAL"
informar "  · $DESTINO_ENV_FRONT actualizado."
informar "  · Contraseñas de prueba en $DESTINO_CREDENCIALES."

cat <<RESUMEN

Entra ID listo (los secretos no se muestran).
  Tenant                 $TENANT_ID
  Dominio                $DOMINIO
  $APP_GESTOR     appId $GESTOR_APP_ID  (api://$GESTOR_APP_ID)
  $APP_API        appId $API_APP_ID  (api://$API_APP_ID)
  $APP_WEB        appId $WEB_APP_ID
  Secreto de la API      $SECRETO_ESTADO
  $GRUPO_MERCANTIL   $GRUPO_MERCANTIL_ID
  $GRUPO_LABORAL     $GRUPO_LABORAL_ID
  Usuarios               ana.mercantil@$DOMINIO, luis.laboral@$DOMINIO (rol Abogado)
RESUMEN

# 6. Identidad: Entra ID y On-Behalf-Of

Este apartado explica quién es quién en el sistema: las tres aplicaciones de Entra ID, sus ámbitos y
roles, los grupos y los usuarios de prueba. Sigue un token desde el inicio de sesión hasta el
archivado, y cuenta cómo lo valida la API, cómo se piden el token del agente y el On-Behalf-Of (OBO), y
por qué el OBO nunca llega a un checkpoint. Las decisiones de fondo están en los ADR
[0001](adr/0001-identidades-separadas-y-obo.md) y [0002](adr/0002-token-fuera-del-checkpoint.md).

## La idea: dos identidades para dos trabajos

El sistema separa leer de escribir por la identidad, no por el código del agente:

- **El agente lee con una identidad de aplicación.** El worker pide un token de client credentials con
  la identidad de `expedientes-api`. Su único rol sobre el gestor es `Documentos.Leer`.
- **Archivar exige a una persona.** La API cambia el token de quien decide por un token OBO para el
  gestor, con el ámbito delegado `Documentos.Gestionar`. El gestor archiva a nombre de su `oid` y solo
  dentro de sus grupos.

Si el agente se equivoca o lo manipula una instrucción oculta en un PDF, su token no sirve para
archivar. Ese límite lo pone Entra ID, no un `if` del agente.

## Lo que crea `scripts/entra-crear.sh`

`make entra` ejecuta [`entra-crear.sh`](../scripts/entra-crear.sh), que da de alta en el tenant de
pruebas tres aplicaciones, dos grupos de seguridad y dos usuarios. Habla con Microsoft Graph mediante
`az rest` (funciones de [`lib-graph.sh`](../scripts/lib-graph.sh)).

```mermaid
flowchart LR
    WEB["expedientes-web<br/>SPA, sin secreto"]
    API["expedientes-api<br/>ámbito Expedientes.Usar<br/>roles Abogado y Auditor"]
    GES["expedientes-gestor<br/>ámbito Documentos.Gestionar<br/>roles Documentos.Leer y<br/>Documentos.ArchivarValidado"]
    ANA["Ana Mercantil<br/>grupo exp-equipo-mercantil"]
    LUIS["Luis Laboral<br/>grupo exp-equipo-laboral"]
    NADIE["nadie"]

    WEB -->|"delegado Expedientes.Usar"| API
    API -->|"delegado Documentos.Gestionar (OBO)"| GES
    API -->|"rol de aplicación Documentos.Leer"| GES
    ANA -->|"rol Abogado"| API
    LUIS -->|"rol Abogado"| API
    NADIE -.->|"Documentos.ArchivarValidado sin asignar"| GES
```

### Las tres aplicaciones

| Aplicación | Qué expone | Qué permisos pide | Detalles |
| --- | --- | --- | --- |
| `expedientes-gestor` | Ámbito delegado `Documentos.Gestionar`. Roles de aplicación `Documentos.Leer` y `Documentos.ArchivarValidado` (solo para aplicaciones, `allowedMemberTypes: ["Application"]`). | Ninguno. | URI `api://<client id>`, tokens v2 (`requestedAccessTokenVersion: 2`) y claim `groups` (`groupMembershipClaims: "SecurityGroup"`). |
| `expedientes-api` | Ámbito delegado `Expedientes.Usar`. Roles de usuario `Abogado` y `Auditor` (`allowedMemberTypes: ["User"]`). | `Documentos.Gestionar` (delegado, para el OBO) y `Documentos.Leer` (de aplicación, para el agente). | Tokens v2 y claim `groups`. Tiene un secreto de cliente. |
| `expedientes-web` | Nada. | `Expedientes.Usar` de la API, y `openid`, `profile` y `offline_access` de Microsoft Graph. | Plataforma SPA con la redirect URI `http://localhost:5173`; `scripts/azure-subir.sh` añade la de la web desplegada. |

Dos roles están definidos y no se usan:

- **`Documentos.ArchivarValidado`** se crea en el gestor, pero no se asigna a nadie. Queda reservado para
  un archivado automático de lo ya validado, con una identidad de aplicación aparte (hoja de ruta del
  README y ADR 0001).
- **`Auditor`** se crea en la API, pero ninguna ruta lo consulta: la API solo mira el rol `Abogado`.

### Grupos y usuarios de prueba

- Dos grupos de seguridad, `exp-equipo-mercantil` y `exp-equipo-laboral`. Sus ids de objeto acaban en
  `GRUPO_MERCANTIL_ID` y `GRUPO_LABORAL_ID`, y `datos.generar` los usa como `grupo` de cada expediente
  ficticio. Así coinciden con lo que trae la claim `groups`.
- Dos usuarios ficticios: `ana.mercantil@<dominio>` en el grupo mercantil y `luis.laboral@<dominio>`
  en el laboral. Los dos tienen el rol `Abogado` asignado directamente, porque asignar roles a grupos
  exige Entra ID P1.

### Consentimiento

Los ámbitos `Expedientes.Usar` y `Documentos.Gestionar` son de tipo `Admin`. El script concede el
consentimiento de administrador por Graph, sin pasar por el portal:

- permisos delegados: un `oauth2PermissionGrant` con `consentType: "AllPrincipals"` para
  API → gestor (`Documentos.Gestionar`), web → API (`Expedientes.Usar`) y web → Graph
  (`openid profile offline_access`, para que el primer inicio de sesión no pida consentimiento);
- permiso de aplicación: una asignación en `appRoleAssignedTo` del service principal del gestor, que da
  `Documentos.Leer` al service principal de la API.

No se marca `appRoleAssignmentRequired`: cualquier usuario del tenant puede iniciar sesión, pero sin el
rol `Abogado` no puede subir ni decidir, y sin grupos no ve ningún documento.

### MFA

Los scripts no configuran MFA ni acceso condicional. Los usuarios se crean con contraseña y
`forceChangePasswordNextSignIn: false`. Si el tenant exige MFA, lo pide Entra durante el inicio de sesión
de la SPA. Ni la API ni el gestor comprueban claims de autenticación fuerte (`amr`, `acrs`). Si Entra
rechaza un OBO por cualquier motivo, la API responde 502 al subir o al decidir, y al ver un documento lo
enseña sin texto a quien comparte grupo con él.

### Secretos y credenciales

- **Secreto de cliente de la API.** Se llama `desarrollo-local` y dura 30 días. Se reutiliza si el del
  `.env` sigue vigente (coinciden sus tres primeros caracteres y le quedan más de 7 días). Si no, se crea
  otro, se escribe enseguida en `.env` (con `chmod 600`) y se retiran los anteriores con ese nombre.
- **Contraseñas de los usuarios de prueba.** Se generan al azar y van solo a un fichero fuera del
  repositorio (`DESTINO_CREDENCIALES`), con formato `UPN=contraseña` y permisos 600. El script se para
  si la carpeta de destino no existe. Si el usuario ya existe y su contraseña está en el fichero, no la
  toca.
- **`frontend/.env.local`** recibe `VITE_TENANT_ID`, `VITE_WEB_CLIENT_ID`, `VITE_API_CLIENT_ID` y
  `VITE_API_URL`. No son secretos.
- Los cuerpos de las peticiones a Graph se escriben en ficheros temporales con permisos 600
  (`umask 077`), nunca como argumentos, para que no aparezcan en `ps`. Nunca se imprime un cuerpo ni una
  respuesta, ni el secreto ni las contraseñas.

El script es idempotente: busca cada objeto por su nombre, reutiliza los ids de ámbitos y roles que ya
existan y no duplica concesiones ni pertenencias. Si un nombre aparece repetido en el tenant, se para.
Los errores pasajeros de replicación de Entra se reintentan (10 intentos, 5 s entre ellos).

### Lo que borra `scripts/entra-borrar.sh`

`make entra-borrar` ejecuta [`entra-borrar.sh`](../scripts/entra-borrar.sh). Borra las tres
aplicaciones (Entra borra con ellas sus service principals, consentimientos y asignaciones), los dos
usuarios y los dos grupos. Solo toca objetos con esos nombres exactos y pide escribir «borrar» (o
`CONFIRMAR_BORRADO=si`). No modifica `.env`, `frontend/.env.local` ni el fichero de credenciales. Lo
borrado queda 30 días en «Elementos eliminados» de Entra ID.

## El recorrido completo del token

```mermaid
sequenceDiagram
    participant P as Persona
    participant SPA as SPA MSAL
    participant E as Entra ID
    participant API as API FastAPI
    participant W as Worker
    participant G as Gestor MCP

    P->>SPA: Entrar con Microsoft
    SPA->>E: código de autorización con PKCE, ámbito Expedientes.Usar
    E-->>SPA: token de acceso, aud API, scp, roles, groups
    SPA->>API: POST /documentos con Bearer
    Note over API: valida firma, iss, aud, tid y scp, exige rol Abogado
    API->>E: OBO con el token de la persona
    E-->>API: token para el gestor, scp Documentos.Gestionar
    API->>G: POST /bandeja con el OBO
    Note over G: guarda groups del token como grupos_permitidos
    W->>E: client credentials, ámbito .default del gestor
    E-->>W: token de aplicación, roles Documentos.Leer, azp API
    W->>G: leer, buscar y describir por MCP
    Note over W: el grafo se para en revision_humana
    SPA->>API: POST /hilos/id/decision con Bearer
    API->>E: OBO con el token de quien decide
    E-->>API: token OBO fresco
    API->>G: archivar_documento con el OBO, vía context
    Note over G: persona, grupo del expediente en los suyos y en los del documento
    G-->>API: archivado a nombre de su oid
```

Lo importante del diagrama:

1. **La SPA nunca habla con el gestor.** Su token tiene como audiencia la API y el gestor lo rechazaría.
2. **Al gestor se llega siempre con un token emitido para él**: el de aplicación del worker o un OBO de
   la persona. La API también usa el OBO para subir a la bandeja y para leer el documento que enseña
   (`GET /documentos/{documento_id}`), así que el gestor decide qué ve cada persona.
3. **El OBO se pide en la misma petición que lo usa** y se descarta al terminarla.

## La validación del JWT en la API

[`ValidadorEntra`](../backend/src/expedientes/identidad/tokens_entra.py) valida tokens de acceso v2 para
una audiencia concreta. La API lo crea con `api_client_id` como audiencia y el gestor, con
`gestor_client_id`. Primero hace las comprobaciones baratas y después va a por la clave.

```mermaid
flowchart TD
    A["Authorization: Bearer ..."] --> B{"¿Hay cabecera Bearer?"}
    B -->|"no"| R401a["401 Falta el token de acceso"]
    B -->|"sí"| C{"¿Tenant y audiencia configurados?<br/>¿alg RS256 y kid presente?"}
    C -->|"no"| R401["401 Token de acceso no válido"]
    C -->|"sí"| D["Clave pública del JWKS de Entra<br/>(caché de 5 minutos)"]
    D --> F{"Firma, aud exacta, iss v2,<br/>exp, nbf e iat con 60 s de margen,<br/>claims obligatorias"}
    F -->|"falla"| R401
    F -->|"bien"| T{"¿tid igual al tenant?<br/>¿oid y tipos de claims correctos?"}
    T -->|"no"| R401
    T -->|"sí"| S{"¿scp incluye<br/>Expedientes.Usar?"}
    S -->|"no"| R403["403 Falta el ámbito"]
    S -->|"sí"| IDN["Identidad"]
    IDN --> AB{"¿Ruta de escritura?"}
    AB -->|"sí, sin rol Abogado"| R403b["403 Hace falta el rol Abogado"]
```

Los detalles que importan:

- **Claves.** `PyJWKClient` descarga el JWKS de `https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys`
  con caché del conjunto durante 300 s y 10 s de timeout. No hay caché por `kid`, así que una clave
  retirada deja de valer en cuanto caduca la del conjunto.
- **Algoritmo.** Solo `RS256`. Un token `HS256` o `alg: none` se rechaza antes de consultar las claves.
  Además se exige longitud mínima de clave (`enforce_minimum_key_length`).
- **Emisor v2.** `https://login.microsoftonline.com/<tenant>/v2.0`. Un token v1 (`sts.windows.net`) no
  pasa.
- **Audiencia exacta** (`strict_aud`): una lista en `aud` también se rechaza.
- **Claims obligatorias**: `exp`, `iat`, `nbf`, `iss`, `aud`, `tid` y `oid`.
- **Errores sin el token.** Cualquier fallo, también uno inesperado, acaba en `ErrorToken` con un
  mensaje genérico y un `motivo` interno de una lista cerrada (`caducado`, `audiencia`, `emisor`,
  `firma`, `tenant`, `claims`…). El log solo lleva el motivo (y, si el fallo es del lado del servidor,
  como un JWKS inaccesible, el tipo de la excepción). La excepción se lanza fuera del `except` para no
  encadenar la original.

### La dependencia de FastAPI

`dependencia_identidad(validador, ambito=...)` devuelve una dependencia **síncrona**: FastAPI la ejecuta
en un hilo aparte y la posible consulta del JWKS por red no bloquea el bucle de eventos. En
[`api/app.py`](../backend/src/expedientes/api/app.py) se combina así:

| Dependencia | Qué exige | Rechazo |
| --- | --- | --- |
| `identidad_actual` (`Lector`) | Token válido con `Expedientes.Usar`. | 401 sin token o con token no válido; 403 sin el ámbito. |
| `abogado` (`Abogado`) | Lo anterior y el rol `Abogado`. | 403 «Hace falta el rol Abogado». |
| `token_usuario` (`TokenUsuario`) | El token en bruto, solo para pedir el OBO. | 401 si falta. |

Las respuestas 401 llevan `WWW-Authenticate: Bearer` (o `Bearer error="invalid_token"`), y las 403 por
ámbito, `Bearer error="insufficient_scope", scope="Expedientes.Usar"`. Un token de aplicación no trae
`scp`, así que en la API siempre recibe 403. `POST /documentos` añade un 403 más si la persona no tiene
ningún grupo: el gestor guardaría un documento que nadie podría ver.

### Las claims que importan

| Claim | Qué es | Para qué se usa |
| --- | --- | --- |
| `aud` | Client id de la aplicación para la que se emitió el token. | La API exige el suyo; el gestor, el suyo. Un token de la API no vale en el gestor. |
| `iss` | Emisor v2 del tenant. | Se comprueba contra `https://login.microsoftonline.com/<tenant>/v2.0`. |
| `tid` | Id del tenant. | Se comprueba aparte, igual al configurado. |
| `scp` | Ámbitos delegados, separados por espacios. | `Expedientes.Usar` en la API; `Documentos.Gestionar` en el gestor para una persona. |
| `roles` | Roles de aplicación: de usuario (`Abogado`) o de aplicación (`Documentos.Leer`). | Escritura en la API; lectura del agente en el gestor. |
| `groups` | Ids de objeto de los grupos de seguridad. | Bandeja de cada equipo, permisos de decisión y grupos del documento en el gestor. |
| `oid` | Id de objeto del usuario o del service principal. | Actor en la auditoría, `subido_por`, `decidido_por` y `archivado_por`. |
| `azp` | Client id de la aplicación que pidió el token. | El gestor solo acepta tokens de aplicación pedidos por la API. |
| `name` | Nombre visible (opcional). | Solo se enseña en «Mi token». |
| `exp`, `nbf`, `iat` | Tiempos del token. | Validados con 60 s de margen. |

La claim `idtyp` no se usa. Un token se considera de aplicación (`Identidad.es_aplicacion`) si no trae
`scp` y sí `roles`. El código solo lee `groups` del token: no consulta Graph para completar grupos que
no vengan en él.

## `ProveedorTokens`: los tokens que pide la API

[`ProveedorTokens`](../backend/src/expedientes/identidad/proveedor.py) envuelve una única
`msal.ConfidentialClientApplication` con el client id y el secreto de `expedientes-api`. La API y el
worker crean uno por proceso.

| Método | Flujo | Ámbitos | Quién lo usa |
| --- | --- | --- | --- |
| `token_agente()` | Client credentials (`acquire_token_for_client`). | `api://<gestor>/.default`: trae en `roles` todo lo concedido a la API, es decir, `Documentos.Leer`. | Los nodos del grafo en el worker (`_Nodos._token_agente`). |
| `token_obo(token_usuario)` | On-Behalf-Of (`acquire_token_on_behalf_of`). | `api://<gestor>/Documentos.Gestionar`. | La API, al subir, al ver un documento y al decidir. |

- **Caché.** La caché de MSAL vive en memoria del proceso. El token de aplicación se reutiliza de ella
  hasta poco antes de caducar. El OBO se pide a Entra en cada llamada: el ADR 0001 lo cuenta como «una
  llamada más a Entra por decisión».
- **Creación perezosa.** Construir la aplicación de MSAL ya consulta por red la configuración del
  tenant, así que se crea con la primera petición, protegida con un `threading.Lock`. Si falla, se
  reintenta en la siguiente.
- **`asyncio.to_thread`.** MSAL es síncrono (HTTP con `requests`). Tanto la API (`_pedir_obo`) como el
  grafo (`_token_agente`) lo llaman fuera del bucle de eventos para no bloquear el resto de peticiones.
- **Errores.** Los fallos previstos acaban en un `ErrorToken` con `motivo`: `configuracion` (faltan
  ajustes o MSAL lanza `ValueError`, por ejemplo porque Entra no acepta la autoridad), `red` (una
  `requests.RequestException`), `formato` (OBO sin token de usuario, sin llamar a Entra) o `entra` (la
  respuesta no trae `access_token`). Del fallo de red solo se guarda el tipo. El mensaje de Entra pasa
  por `_ocultar`, que quita el secreto, el token del usuario y cualquier cosa con forma de JWT. La API
  solo registra el `motivo` y responde 502 «No se ha podido obtener el permiso para el gestor
  documental».

## Cómo distingue el gestor un agente de una persona

El gestor valida cada token con su propio `ValidadorEntra` (audiencia `gestor_client_id`) dentro de
`VerificadorEntra`, que además rechaza con 401 los tokens sin ámbitos ni roles y los de aplicación cuyo
`azp` no es la API. Después, `Llamante` clasifica:

- **agente** (`es_agente`): token de aplicación con el rol `Documentos.Leer`;
- **persona** (`es_persona`): token delegado con el ámbito `Documentos.Gestionar`.

Un token de aplicación nunca es persona, aunque traiga grupos o un rol llamado `Documentos.Gestionar`
(`test_app_no_puede_archivar`). La comprobación de `azp` solo se aplica a los tokens de aplicación: un
token delegado vale por su audiencia y su ámbito, y en el tenant solo `expedientes-api` tiene concedido
`Documentos.Gestionar`. Qué puede hacer cada uno con cada herramienta está en
[El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md).

## Por qué el OBO viaja en `context=`

LangGraph ofrece dos vías para pasar datos a una ejecución sin meterlos en el estado: `configurable` y
`context`. Según el ADR 0002, lo que va en `configurable` se copia a los metadatos del checkpoint; lo de
`context` no se persiste. Por eso:

```mermaid
flowchart LR
    T["Token de la persona<br/>(petición de decisión)"] --> OBO["ProveedorTokens.token_obo"]
    OBO --> CTX["Contexto(token_obo=...)<br/>solo en memoria, repr=False"]
    CTX --> N["Nodo archivar_con_obo<br/>runtime.context"]
    N --> G["Gestor: archivar_documento"]
    CFG["configurable<br/>solo thread_id"] --> CP[("Checkpoints<br/>en Postgres")]
    EST["Estado: ids, enumerados,<br/>puntuaciones, posiciones"] --> CP
    CTX -.->|"nunca"| CP
```

- `Contexto` es un `dataclass` con `token_obo: str | None = field(default=None, repr=False)`: ni
  siquiera aparece al imprimirlo.
- `reanudar(grafo, documento_id, decision, token_obo)` llama a
  `grafo.ainvoke(Command(resume=decision), config, context=Contexto(token_obo=token_obo))`, con
  `config = {"configurable": {"thread_id": documento_id}}`.
- El worker ejecuta el grafo con `Contexto()` vacío: nunca recibe un token de persona.
- `archivar_con_obo` lee `runtime.context.token_obo`; si falta, lanza `RuntimeError("falta_token_obo")`
  antes de tocar el gestor.

Guardar el token en el estado no serviría de todos modos: caducaría antes de que alguien revise la
bandeja y dejaría una credencial en reposo (ADR 0002).

### Los tests que lo garantizan

| Test | Qué comprueba |
| --- | --- |
| `test_token_no_se_persiste` ([`test_grafo.py`](../backend/tests/agente/test_grafo.py)) | Recorrido completo hasta archivar. Busca el OBO, el token del agente, un NIF y fragmentos del texto en `checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, `app.hilos`, `app.auditoria` y en los logs. |
| `test_logs_y_checkpoints_sin_tokens_ni_texto` ([`test_api.py`](../backend/tests/api/test_api.py)) | Lo mismo a través de la API: subir, ver y aprobar. |
| `test_el_contexto_no_muestra_el_token` | `repr(Contexto(...))` no contiene el token. |
| `test_reanudar_sin_token_falla` | Sin token, o sin contexto, no se llama a `archivar_documento` y el hilo sigue pendiente. |
| `test_el_error_no_contiene_el_token`, `test_error_obo_no_contiene_el_token`, `test_error_no_contiene_el_secreto` ([`tests/identidad/`](../backend/tests/identidad/)) | Ni el mensaje, ni el `repr`, ni la traza, ni el log de un error llevan el token o el secreto. |

## El lado del navegador

[`auth/msal.ts`](../frontend/src/auth/msal.ts) crea una `PublicClientApplication` con
`VITE_WEB_CLIENT_ID`, la autoridad del tenant y `redirectUri: location.origin`. La caché de MSAL va en
`sessionStorage`. El inicio de sesión es `loginRedirect` con el ámbito
`api://<VITE_API_CLIENT_ID>/Expedientes.Usar`; MSAL usa el flujo de código de autorización con PKCE, sin
secreto. Antes de cada llamada, [`api/cliente.ts`](../frontend/src/api/cliente.ts) pide el token con
`acquireTokenSilent` y, si Entra exige interacción (`InteractionRequiredAuthError`), redirige con
`acquireTokenRedirect`.

### La pantalla «Mi token»

[`MiToken.tsx`](../frontend/src/pantallas/MiToken.tsx) llama a `GET /yo` y enseña, en una tabla con su
explicación, las claims que **la API** ha leído del token: `oid`, `nombre`, `roles`, `grupos`, `scopes`,
`aud` y `exp`. El token en sí no se muestra ni viaja de vuelta: el esquema `Yo` solo tiene esas claims
(`test_yo_no_devuelve_token`). Sirve para comprobar de un vistazo por qué alguien ve o no ve un
documento: si le falta el rol `Abogado` o no está en el grupo del expediente.

## Variables de configuración

| Variable | Dónde se usa |
| --- | --- |
| `ENTRA_TENANT_ID` | Emisor, JWKS y autoridad de MSAL (API, worker y gestor). |
| `API_CLIENT_ID` | Audiencia de la API, client id de MSAL y `azp` que acepta el gestor en los tokens de aplicación. |
| `API_CLIENT_SECRET` | Secreto de MSAL. Solo lo necesitan la API y el worker: en Docker Compose el gestor lo recibe vacío. |
| `GESTOR_CLIENT_ID` | Audiencia del gestor y ámbitos `api://<id>/.default` y `api://<id>/Documentos.Gestionar`. |
| `WEB_CLIENT_ID` | La escribe el script; el backend no la lee. La SPA usa `VITE_WEB_CLIENT_ID`. |
| `GRUPO_MERCANTIL_ID`, `GRUPO_LABORAL_ID` | Grupo de cada expediente ficticio al cargarlo (`datos.generar`). |
| `GESTOR_URL_RECURSO` | URL que el servidor MCP anuncia como recurso protegido. |
| `CORS_ORIGENES` | Orígenes exactos que admite la API (la web). |
| `VITE_TENANT_ID`, `VITE_WEB_CLIENT_ID`, `VITE_API_CLIENT_ID`, `VITE_API_URL` | Configuración de MSAL y URL de la API en `frontend/.env.local`. |

Los ajustes del backend los lee `Ajustes` ([`config.py`](../backend/src/expedientes/config.py)) del
entorno y de `.env`. La plantilla es [`.env.example`](../.env.example), sin valores de Entra.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`identidad/tokens_entra.py`](../backend/src/expedientes/identidad/tokens_entra.py) | `ValidadorEntra`, `Identidad`, `ErrorToken` y `dependencia_identidad`. |
| [`identidad/proveedor.py`](../backend/src/expedientes/identidad/proveedor.py) | `ProveedorTokens`: `token_agente` y `token_obo` con MSAL. |
| [`api/app.py`](../backend/src/expedientes/api/app.py) | Dependencias `identidad_actual`, `abogado` y `token_usuario`; `_pedir_obo` y `_reanudar`. |
| [`agente/grafo.py`](../backend/src/expedientes/agente/grafo.py) | `Contexto`, `archivar_con_obo` y `reanudar`. |
| [`gestor/servidor_mcp.py`](../backend/src/expedientes/gestor/servidor_mcp.py) | `VerificadorEntra` y `Llamante`. |
| [`config.py`](../backend/src/expedientes/config.py) | `Ajustes` con las variables de Entra. |
| [`scripts/entra-crear.sh`](../scripts/entra-crear.sh), [`entra-borrar.sh`](../scripts/entra-borrar.sh), [`lib-graph.sh`](../scripts/lib-graph.sh) | Alta y baja en Entra ID por Microsoft Graph. |
| [`frontend/src/auth/msal.ts`](../frontend/src/auth/msal.ts), [`api/cliente.ts`](../frontend/src/api/cliente.ts) | MSAL en la SPA y obtención del token antes de cada llamada. |
| [`frontend/src/pantallas/MiToken.tsx`](../frontend/src/pantallas/MiToken.tsx) | Pantalla «Mi token». |
| [`backend/tests/identidad/`](../backend/tests/identidad/) | Tests del validador, de la dependencia y del proveedor, con una clave RSA de prueba y sin red. |

<!-- navegacion -->

---

[← 5. Validación determinista y evaluación](05-validacion-y-evaluacion.md) · [Índice](README.md) · [7. El gestor documental y el servidor MCP →](07-gestor-documental-y-mcp.md)

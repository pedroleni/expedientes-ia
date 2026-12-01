# 17. El gestor en TypeScript

Este apartado describe una segunda implementación del gestor documental, escrita en Node y TypeScript,
que ofrece el mismo contrato que la de Python y se puede poner en su lugar sin tocar la API, el agente ni
la web. Vive en otro repositorio. Explica por qué existe, por qué está aparte, en qué difiere, qué
librerías usa, cómo valida el token con `jose`, cómo se comprueba que extrae el mismo texto de los PDF,
cómo se arranca y cómo se prueba contra el cliente real. La decisión está en el ADR
[0006](adr/0006-gestor-en-typescript.md).

## Por qué Node y TypeScript en esta pieza

El gestor es la frontera de confianza del sistema (ver [el gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md)):
no depende de LangGraph ni de nada del agente. Solo valida un token, aplica permisos por grupo,
guarda PDF y busca en Postgres. Es la pieza con menos acoplamiento a Python y, a la vez, la que habla un
protocolo abierto (MCP) y una API REST pequeña. Por eso es la candidata natural para comprobar que el
contrato es de verdad independiente del lenguaje.

| Motivo | Qué aporta |
| --- | --- |
| Hay un SDK oficial de MCP para TypeScript (`@modelcontextprotocol/sdk`). | El servidor se monta con la misma librería de referencia que usan otros clientes. |
| Un servicio pequeño, sin estado entre peticiones. | Se puede reescribir entero y compararlo con el original. |
| Dos implementaciones del mismo contrato. | Cualquier ambigüedad del contrato sale a la luz al tener que cumplirlo dos veces. |

> [!NOTE]
> La implementación en Python sigue siendo la que se arranca por defecto. La de TypeScript es una
> alternativa que se activa con `make arrancar-ts` y, en local, comparte con ella la base de datos.

## Otro sistema, en otro repositorio

El gestor en TypeScript vive en su propio repositorio,
[`expedientes-gestor-ts`](https://github.com/pedroleni/expedientes-gestor-ts). Para `make arrancar-ts` y
`make tests-ts` tiene que estar clonado en la carpeta hermana de esta (`../expedientes-gestor-ts`). En este
apartado sus ficheros se nombran como texto, con rutas relativas a la raíz de ese repositorio.

Este apartado lo cuenta visto desde aquí. El detalle de cada pieza (el servidor MCP, la validación del token,
la bandeja, los datos, la seguridad, los tests y sus decisiones) está en
[su propia documentación](https://github.com/pedroleni/expedientes-gestor-ts/blob/main/docs/README.md).

La separación sigue la frontera del sistema. El gestor es «el otro sistema» al que la API y el agente
llaman: tiene su propio lenguaje, sus propias dependencias, su propia imagen, su propia puerta
(`npm run puerta`) y su propia CI. Lo que lo une a este repositorio es solo el contrato:

| Punto de contacto | Lado de `expedientes-ia` | Lado de `expedientes-gestor-ts` |
| --- | --- | --- |
| Herramientas MCP | `ClienteGestorMCP` del agente. | El servidor MCP de `src/mcp/servidor-mcp.ts`. |
| `POST /bandeja` | `_enviar_a_bandeja` de la API. | `src/bandeja.ts`. |
| Token de Entra ID | La API pide el token OBO y el worker, el de aplicación. | `ValidadorEntra` de `src/identidad/validador.ts`. |
| Esquema `gestor` de Postgres | La parte del gestor de `backend/sql/001_esquema.sql`. | `sql/gestor.sql`, con el mismo SQL. |

Además de eso, este repositorio solo conserva lo que necesita para usar el gestor y para probarlo con su
propio cliente: `docker-compose.ts.yml`, `make arrancar-ts`, `make tests-ts` y los dos scripts de
`backend/pruebas_interop/`. El servidor de pruebas que arranca esa prueba (`src/servidor-pruebas.ts`) es
del otro repositorio, porque es parte del gestor.

## El mismo contrato

Los demás servicios ven el mismo contrato: las rutas, los códigos de estado, los mensajes de la bandeja
(`MENSAJES_422`), los textos de error de las herramientas (`permiso_denegado`, `documento_no_encontrado`,
`ya_archivado_en_otro_expediente`) y los nombres y esquemas de las herramientas. Donde las dos
implementaciones difieren, la de TypeScript es más estricta o solo cambia un texto que ningún cliente del
sistema lee (la API y `ClienteGestorMCP` deciden por el código de estado y por `permiso_denegado`):

| Dónde | Python | TypeScript |
| --- | --- | --- |
| Caducidad (`exp`) en `/mcp` | El verificador no rellena `expires_at`, así que el SDK no mira la caducidad y vale el margen de 60 s del validador. | `requireBearerAuth` exige `expiresAt` y rechaza el token en cuanto pasa `exp`, sin margen. En `/bandeja` los dos aplican el margen. |
| Excepción inesperada dentro de una herramienta | El cliente recibe «Error executing tool …» sin el mensaje, pero el SDK escribe la traza completa en el log. | El cliente recibe `error_interno` y en el log queda solo el tipo del error (`herramienta` en `servidor-mcp.ts`). |
| Cabecera `Authorization` en `/mcp` | Todo lo que va tras «Bearer » es el token: `Bearer <token> basura` no valida y da 401. | `cabeceraBearerEstricta` exige `Bearer <token>` sin más espacios y da 401 antes de validar; sin ella, `requireBearerAuth` se quedaría con el segundo trozo y aceptaría ese caso. |
| Textos de error HTTP | `error_description` del 401 de `/mcp` siempre «Authentication required»; los 400, 404 y 500, los de FastAPI y Starlette. | `error_description` con el motivo del SDK («Token no válido», «Missing Authorization header»…); los 400, 404 y 500, los de Express y `errorInesperado`. Los códigos de estado son los mismos. |

```mermaid
flowchart LR
    api["API<br/>FastAPI"] -->|"POST /bandeja<br/>token OBO"| gestor
    agente["Agente<br/>cliente MCP"] -->|"/mcp<br/>Streamable HTTP"| gestor
    subgraph gestor["Gestor documental"]
        py["Implementación Python<br/>FastAPI y SDK de Python"]
        ts["Implementación TypeScript<br/>Express y SDK de TypeScript"]
    end
    py --> bd[("Postgres<br/>esquema gestor")]
    ts --> bd
```

| Ruta | Qué es | Autenticación |
| --- | --- | --- |
| `GET /salud` | Responde `{"estado": "ok"}`. | Ninguna. |
| `POST /bandeja` | Recibe el PDF (campo `archivo`) y responde 201 con `{"documento_id": ...}`. | Token delegado con el ámbito `Documentos.Gestionar`. |
| `/mcp` | Servidor MCP con `leer_documento`, `buscar_expedientes`, `describir_expedientes` y `archivar_documento`. | Token de acceso de Entra ID validado antes de llegar a ninguna herramienta. |
| `/.well-known/oauth-protected-resource/mcp` | Metadatos del recurso protegido (RFC 9728). | Ninguna. |

Las reglas de cada herramienta, las mismas que en Python, son:

| Herramienta | Quién puede llamarla | Regla |
| --- | --- | --- |
| `leer_documento` | Agente o persona | Una persona solo si comparte grupo con el documento; si no existe, a una persona se le responde `permiso_denegado`, no «no encontrado». |
| `buscar_expedientes` | Solo el agente | Hasta cinco candidatos, dentro de los grupos guardados con el documento. |
| `describir_expedientes` | Agente o persona | La persona solo ve los expedientes de sus grupos. |
| `archivar_documento` | Solo una persona | El grupo del expediente tiene que estar entre los de la persona y entre los del documento. Es idempotente. |

El `Llamante` (en `src/mcp/llamante.ts`) se construye solo desde la
identidad que devolvió la validación del token. Es inmutable y copia los conjuntos de ámbitos, roles y
grupos; `llamanteDe` solo acepta una instancia creada por el propio gestor, así que nada que llegue en
un JSON puede hacerse pasar por él.

## Las librerías

| Librería | Para qué se usa |
| --- | --- |
| `express` 5 | El servidor HTTP: `/salud`, `/bandeja`, los metadatos y `/mcp`. |
| `@modelcontextprotocol/sdk` | El servidor MCP (`McpServer`), el transporte `StreamableHTTPServerTransport`, el middleware `requireBearerAuth` y los metadatos del recurso protegido. |
| `jose` | Verifica la firma del JWT con las claves públicas de Entra ID (`createRemoteJWKSet`, `jwtVerify`). |
| `pg` y `pgvector` | La conexión a Postgres y el tipo `vector` para la búsqueda por similitud. |
| `unpdf` | La extracción del texto de los PDF. |
| `multer` | La lectura del formulario `multipart` de `POST /bandeja`, con un límite de 10 MB. |
| `zod` | Los esquemas de entrada y de salida de las herramientas MCP. |
| `@azure/identity` | La credencial de identidad gestionada para pedir embeddings a Azure OpenAI sin clave. |
| `vitest` y `supertest` | Las pruebas, contra una base de datos real. |

La estructura de `src/` del repositorio del gestor sigue la del gestor de Python:

| Ruta | Qué contiene |
| --- | --- |
| `servidor.ts` | El punto de entrada de producción: llama a `arrancarGestor()`. |
| `arranque.ts` | `arrancarGestor`, el arranque que comparten `servidor.ts` y `servidor-pruebas.ts`: ajustes, esquema bajo el cerrojo consultivo y escucha en el puerto 8001 (variable `PUERTO`). |
| `servidor-pruebas.ts` y `base-de-test.ts` | Solo para pruebas y fuera de `dist/`: arranca con un JWKS falso y un embebedor determinista, y solo contra una base cuyo nombre contiene «test». |
| `app.ts` | `crearApp`: monta las rutas y el middleware, sin abrir conexiones. |
| `bandeja.ts` | `POST /bandeja`. |
| `mcp/` | El servidor MCP y el `Llamante`. |
| `identidad/validador.ts` | La validación del token. |
| `dominio/` | El repositorio SQL, los extractores de números de procedimiento y NIF, la extracción de texto y los embeddings. |
| `config.ts` y `db.ts` | Los mismos ajustes y la misma preparación de la base que en Python. |

## Una petición MCP, de principio a fin

El transporte no guarda sesión: en cada petición `POST /mcp` se crea un servidor y un transporte nuevos
(`sessionIdGenerator: undefined`) y se cierran al terminar. Es lo mismo que hace el cliente de Python,
que abre una conexión por llamada. `GET` y `DELETE` sobre `/mcp` responden 405, porque sin sesión no hay
flujo de eventos que abrir ni sesión que cerrar.

```mermaid
sequenceDiagram
    participant C as Cliente MCP
    participant E as Express
    participant B as requireBearerAuth
    participant V as ValidadorEntra
    participant H as Herramienta
    participant P as Postgres
    C->>E: POST /mcp con Bearer
    E->>E: cabecera Bearer y un token
    E->>B: comprobar el token
    B->>V: verificarTokenGestor
    V-->>B: Identidad o null
    B-->>C: 401 si no vale
    B->>E: Llamante en authInfo
    E->>E: Host y Origin permitidos
    E->>H: servidor y transporte nuevos
    H->>H: permisos con el Llamante
    H->>P: consulta SQL
    P-->>H: filas
    H-->>C: resultado o permiso_denegado
```

Antes de llegar al transporte hay tres barreras, en este orden: la forma de la cabecera
(`cabeceraBearerEstricta`, 401 si no es `Bearer <token>`), el token (`requireBearerAuth`, 401) y una
protección contra DNS rebinding (`seguridadDelTransporte`), que responde 421 si el `Host` no está en
`GESTOR_HOSTS_PERMITIDOS` y 403 si llega una cabecera `Origin`. Si un error llega al manejador de Express
con la respuesta ya empezada, `errorInesperado` corta la conexión en lugar de pasárselo a Express, que lo
escribiría entero en la consola.

Un permiso denegado devuelve un error de herramienta con el texto `permiso_denegado` y ningún dato. Un
fallo inesperado devuelve `error_interno`: el mensaje de la excepción no sale ni al cliente ni al log,
porque podría contener argumentos o texto de un documento, y solo se registra el tipo del error.

## Cómo valida el token con `jose`

`ValidadorEntra` (en `src/identidad/validador.ts`) valida tokens de acceso v2 de Entra ID. `jose`
comprueba la firma, y el resto de reglas las aplica el propio código, porque `jose` es más permisiva por
defecto que PyJWT: acepta `aud` como lista y no mira si `iat` está en el futuro. El objetivo es que los
dos validadores acepten y rechacen los mismos tokens; en `/mcp`, además, el SDK rechaza un token en cuanto
pasa su `exp`, sin margen (ver la tabla de diferencias de arriba).

```mermaid
flowchart TD
    token["Token Bearer"] --> cab{"Cabecera:<br/>tres partes, RS256 y kid"}
    cab -->|"no"| rechazo["ErrorToken<br/>mensaje genérico"]
    cab -->|"sí"| firma{"jwtVerify con el JWKS de Entra<br/>firma, algoritmo y claims obligatorias"}
    firma -->|"no"| rechazo
    firma -->|"sí"| fechas{"iat, nbf y exp<br/>con 60 s de margen"}
    fechas -->|"no"| rechazo
    fechas -->|"sí"| emisor{"iss exacto y aud igual<br/>al client id del gestor"}
    emisor -->|"no"| rechazo
    emisor -->|"sí"| tenant{"tid igual al tenant"}
    tenant -->|"no"| rechazo
    tenant -->|"sí"| ident["Identidad<br/>oid, scopes, roles, grupos"]
    ident --> gestor{"verificarTokenGestor"}
    gestor -->|"sin ámbitos ni roles,<br/>o aplicación con azp distinto<br/>del client id de la API"| nulo["null: 401"]
    gestor -->|"correcto"| ok["Llamante"]
```

- **Solo RS256.** La cabecera tiene que traer `kid`. Estas comprobaciones baratas se hacen antes de ir a
  por la clave, que puede implicar una llamada de red.
- **Claims obligatorias:** `exp`, `iat`, `nbf`, `iss`, `aud`, `tid` y `oid`.
- **Margen de reloj** de 60 segundos para `exp`, `nbf` e `iat`.
- **JWKS con caché de cinco minutos** y plazo de 10 segundos, como el `PyJWKClient` de Python. Si Entra
  no responde, el motivo interno es `jwks` y se registra como aviso del servidor, no del token.
- **Tokens de aplicación.** Solo se aceptan los que pidió la API (`azp` igual a `API_CLIENT_ID`), de modo
  que ni un token de otra aplicación ni un ID token con roles pasan por el agente.
- **Ámbitos.** El `scp` se parte por los mismos blancos que `str.split()` de Python, que no coinciden con
  los de `\s` de JavaScript; así un mismo `scp` da los mismos ámbitos en los dos gestores.
- **El token nunca aparece** en excepciones ni en el log. Un `ErrorToken` lleva el mensaje
  «Token no válido» y un `motivo` interno de una lista cerrada (`caducado`, `audiencia`, `firma`…) que
  solo sirve para el log y los tests.

En `POST /bandeja` el token se valida antes de leer el cuerpo y, además de ser válido, tiene que traer el
ámbito `Documentos.Gestionar`: 401 sin token o con un token no válido y 403 si falta el ámbito. Los
tokens de aplicación no traen `scp`, así que siempre reciben 403. Los grupos que podrán ver el documento
son los del token de quien lo sube, nunca un dato de la petición.

## La paridad del PDF

Los extractores de números de procedimiento y NIF tienen que dar exactamente el mismo resultado que en
Python, y la extracción del texto, el mismo texto salvo espacios: si no, el mismo PDF produciría
candidatos distintos según el gestor que lo reciba. Hay dos diferencias entre los lenguajes que el código
resuelve de forma explícita:

- `\b` de JavaScript es ASCII y el de Python es Unicode. En `src/dominio/extractores.ts` se imita con
  lookarounds sobre letras, números y «_» (`\p{L}`, `\p{N}`).
- La extracción de texto usa `unpdf` en lugar de `pypdf`. Une las páginas con un salto de línea, quita
  el carácter nulo (Postgres no lo admite) y distingue dos errores: `no_es_pdf` y `sin_texto`.

La paridad no se da por supuesta, se comprueba con un fichero generado por Python:

```mermaid
flowchart LR
    pdf["12 PDF de demostración<br/>backend/datos/pdf"] --> gen["generar_paridad.py<br/>con pypdf"]
    pdf -->|"copia"| copia["pruebas/pdf<br/>en el repositorio del gestor"]
    gen --> json["paridad-pdf.json<br/>texto, procedimientos y NIF"]
    json --> prueba["texto.test.ts<br/>vitest"]
    copia --> unpdf["unpdf"]
    unpdf --> prueba
    prueba --> res{"¿Mismos números y NIF?<br/>¿Mismo texto salvo espacios?"}
```

[`generar_paridad.py`](../backend/pruebas_interop/generar_paridad.py) se queda en este repositorio,
porque necesita el código de Python. Recorre los PDF de demostración, usa las funciones reales del backend
(`extraer_texto`, `extraer_numeros_procedimiento`, `extraer_nifs`) y guarda lo que obtiene en
`pruebas/paridad-pdf.json` del repositorio del gestor, que lo versiona junto a una copia de los 12 PDF en
`pruebas/pdf/`. Las pruebas de `src/dominio/texto.test.ts` de ese repositorio cargan el JSON y comparan con
lo que extrae `unpdf` de la copia: los números de procedimiento y los NIF, exactos; el texto, igual después
de juntar cada tramo de blancos en un solo espacio, porque `unpdf` y `pypdf` no colocan igual los saltos de
línea y los espacios.

> [!IMPORTANT]
> `paridad-pdf.json` es una fotografía de lo que hacía Python cuando se generó. Si cambian los PDF de
> demostración o el extractor de Python, hay que volver a copiar los PDF al repositorio del gestor y
> ejecutar `generar_paridad.py` desde el entorno del backend
> (`cd backend && uv run python pruebas_interop/generar_paridad.py`), que por defecto escribe en
> `../expedientes-gestor-ts/pruebas/paridad-pdf.json`.

## Cómo se arranca

```bash
make arrancar-ts
```

Ejecuta `docker compose -f docker-compose.yml -f docker-compose.ts.yml up -d --build`. El fichero
[`docker-compose.ts.yml`](../docker-compose.ts.yml) solo sobrescribe el servicio `gestor`: construye la
imagen con el `Dockerfile` del repositorio del gestor (`context: ../expedientes-gestor-ts`) y cambia el
`command`. El resto de servicios, los puertos y las variables de entorno son los mismos. Si la carpeta
hermana no existe, la construcción falla.

El `Dockerfile` tiene dos etapas y usa como contexto la raíz de su repositorio. La primera instala las
dependencias y compila con `tsc`; la segunda instala solo las de producción, copia lo compilado y su
esquema `sql/gestor.sql` (`ESQUEMA_SQL=/app/sql/gestor.sql`) y ejecuta `node dist/servidor.js` con el
usuario `node`, en el puerto 8001.

Al arrancar, `arrancarGestor` (en `src/arranque.ts`, al que llama `src/servidor.ts`) hace lo mismo que el
gestor de Python:

1. Lee los ajustes (`leerAjustes`) con las mismas variables y valores por defecto que `config.py`.
2. Con `PROVEEDOR_IA=azure`, se niega a arrancar si hay una clave o un token de Azure OpenAI en el
   entorno (`comprobarConfigAzure`), como en el ADR [0005](adr/0005-proveedor-de-ia-intercambiable.md).
3. Aplica su esquema, `sql/gestor.sql` (idempotente), dentro de un cerrojo consultivo no bloqueante
   (`pg_try_advisory_lock` en bucle, con la misma clave que en Python), para que API, worker y gestor
   no se pisen al arrancar a la vez. Solo crea lo suyo: las extensiones `vector` y `pgcrypto`, el
   esquema `gestor`, `gestor.expedientes` con su índice HNSW y `gestor.documentos`. La API y el worker
   aplican el esquema completo, con las mismas tablas y el mismo `IF NOT EXISTS`, bajo el mismo cerrojo.
4. Escucha, y cierra el servidor y el pool al recibir `SIGTERM` o `SIGINT`. Si algo falla antes de
   escuchar, sale con código 1 y escribe solo el mensaje del error.

Los embeddings de la consulta de búsqueda se calculan con Ollama (`nomic-embed-text`, con el prefijo
`search_query: `) o con Azure OpenAI con token de Entra y sin clave. En los dos casos el vector tiene 768
dimensiones; si no, falla.

## La prueba con el cliente Python

El agente no cambia, así que la prueba más exigente es usar su propio cliente contra el gestor nuevo.
Por eso la prueba está en este repositorio, aunque el servidor que arranca sea del otro.
[`interop_gestor_ts.py`](../backend/pruebas_interop/interop_gestor_ts.py) arranca con `npx tsx` el
`src/servidor-pruebas.ts` del repositorio hermano (con un JWKS falso y un embebedor determinista; no se usa
nunca en producción), carga los datos con el repositorio de Python y, con el entorno de `backend/`, crea un
`ClienteGestorMCP` real sin tocarlo. Busca el repositorio del gestor en `../expedientes-gestor-ts` (o en
`GESTOR_TS_DIR`) y solo trabaja contra una base cuyo nombre contiene «test». Hace 13 comprobaciones, en
este orden:

1. `leer_documento` como agente.
2. `leer_documento` como persona del grupo.
3. `leer_documento` como persona de otro grupo: `PermisoDenegado`.
4. `buscar_expedientes` con coincidencia exacta y filtro de grupos.
5. `buscar_expedientes` por similitud.
6. `describir_expedientes` como agente.
7. `describir_expedientes` como persona.
8. `archivar_documento` como agente: `PermisoDenegado`.
9. `archivar_documento` como persona, con un token OBO.
10. `archivar_documento` otra vez: `ya_estaba`.
11. `archivar_documento` en otro expediente: `ErrorGestor`.
12. Un token no válido: `ErrorGestor`.
13. `POST /bandeja` con httpx y el token de la persona, como `_enviar_a_bandeja` de la API: 201 y un uuid.

Si algo no cuadra por el transporte, se corrige el servidor de TypeScript, nunca el cliente de Python.

`make tests-ts` ejecuta esta prueba contra la base `expedientes_test_ts`. Aparte, el repositorio del
gestor tiene sus propias pruebas con vitest, que usan una base de datos real (`DATABASE_URL_TEST`; por
defecto, `expedientes_test_ts` en el puerto 5433). Cubren la validación del token, la matriz de permisos de
las herramientas, la bandeja, el repositorio, los extractores, los embeddings y la paridad del PDF. Las
ejecutan su puerta (`npm run puerta`: tipos, ESLint, vitest y `build`) y su CI, no las de este
repositorio. La prueba de interoperabilidad no entra en ninguna puerta ni en ninguna CI (ver
[Calidad, tests y CI](14-calidad-tests-y-ci.md)).

## Limitaciones

| Limitación | Consecuencia |
| --- | --- |
| Hay dos implementaciones del mismo contrato, en dos repositorios. | Un cambio en el contrato hay que hacerlo en los dos, y las pruebas de interoperabilidad son lo que avisa de que se han separado. Nada obliga a ejecutarlas: no están en ninguna CI. |
| En local, los dos gestores comparten el Postgres de este repositorio y la misma base que la API y el worker. | El gestor TS no tiene su propia pila: para arrancarlo o probarlo hace falta el Postgres de `docker-compose.yml`. En producción tendría su propia base. |
| `docker-compose.ts.yml` y `make tests-ts` dependen de la carpeta hermana. | Si `expedientes-gestor-ts` no está en `../expedientes-gestor-ts`, `make arrancar-ts` no construye la imagen y la prueba de interoperabilidad no arranca (salvo con `GESTOR_TS_DIR`). |
| `unpdf` y `pypdf` no son el mismo extractor. | La paridad se comprueba con los 12 PDF de demostración, no con cualquier PDF: otro documento podría dar un texto algo distinto. |
| `paridad-pdf.json` y la copia de los PDF se actualizan a mano. | Si se olvida regenerarlos, la prueba compara contra una versión antigua de Python. |
| El gestor en TypeScript no se despliega en Azure con los scripts actuales. | Sigue siendo una alternativa para local y para las pruebas. |
| El esquema `gestor` está escrito dos veces: en `backend/sql/001_esquema.sql` y en `sql/gestor.sql` del otro repositorio. | Un cambio en esas tablas hay que hacerlo en los dos ficheros; si no, el gestor TS arrancaría sobre una base nueva con un esquema distinto. |

## Dónde está en el código

En este repositorio:

| Fichero | Qué contiene |
| --- | --- |
| [`docker-compose.ts.yml`](../docker-compose.ts.yml) | Sustituye el servicio `gestor` por el de TypeScript, construido desde `../expedientes-gestor-ts`. |
| [`Makefile`](../Makefile) | Los objetivos `arrancar-ts` y `tests-ts`. |
| [`backend/pruebas_interop/interop_gestor_ts.py`](../backend/pruebas_interop/interop_gestor_ts.py) | La prueba con el `ClienteGestorMCP` real: 13 comprobaciones. |
| [`backend/pruebas_interop/generar_paridad.py`](../backend/pruebas_interop/generar_paridad.py) | Genera `paridad-pdf.json` con el código de Python. |
| [`scripts/base-test-ts.sh`](../scripts/base-test-ts.sh) | Crea la base `expedientes_test_ts` de la prueba si no existe. |

En el repositorio `expedientes-gestor-ts` (rutas desde su raíz):

| Fichero | Qué contiene |
| --- | --- |
| `README.md` | Qué es, el contrato, cómo se arranca y se prueba, y las variables de entorno. |
| `src/servidor.ts` | El punto de entrada de producción. |
| `src/arranque.ts` | `arrancarGestor`: ajustes, el cerrojo de la base, la escucha y la parada ordenada. |
| `src/servidor-pruebas.ts` | El arranque solo para pruebas, con JWKS falso y embebedor determinista. |
| `src/base-de-test.ts` | `comprobarBaseDeTest`: que el nombre de la base contenga «test». |
| `src/app.ts` | `crearApp`: rutas, `cabeceraBearerEstricta`, `requireBearerAuth`, protección del transporte, el manejador MCP sin sesión y `errorInesperado`. |
| `src/bandeja.ts` | `POST /bandeja`: token, límite de 10 MB, nombre seguro y extracción. |
| `src/mcp/servidor-mcp.ts` | Las cuatro herramientas y sus permisos. |
| `src/mcp/llamante.ts` | El `Llamante` inmutable y `llamanteDe`. |
| `src/identidad/validador.ts` | `ValidadorEntra`, `verificarTokenGestor` y `ErrorToken`. |
| `src/dominio/repositorio.ts` | El acceso SQL: guardar, obtener, buscar, describir y archivar. |
| `src/dominio/texto.ts` | `extraerTexto` con `unpdf`. |
| `src/dominio/extractores.ts` | Números de procedimiento y NIF. |
| `src/dominio/embeddings.ts` | Embeddings con Ollama o Azure OpenAI. |
| `sql/gestor.sql` | El esquema `gestor`. |
| `pruebas/paridad-pdf.json` y `pruebas/pdf/` | La fotografía de Python y la copia de los 12 PDF de demostración. |
| `Dockerfile` | La imagen en dos etapas. |
| `scripts/puerta.sh` y `.github/workflows/ci.yml` | Su puerta y su CI. |

<!-- navegacion -->

---

[← 16. Decisiones, limitaciones y siguientes pasos](16-decisiones-y-limitaciones.md) · [Índice](README.md) · [18. El LLM como juez →](18-llm-como-juez.md)

# 18. El gestor en TypeScript

Este apartado describe una segunda implementación del gestor documental, escrita en Node y TypeScript,
que ofrece exactamente el mismo contrato que la de Python y se puede poner en su lugar sin tocar la API,
el agente ni la web. Explica por qué existe, qué librerías usa, cómo valida el token con `jose`, cómo se
comprueba que extrae el mismo texto de los PDF, cómo se arranca y cómo se prueba contra el cliente real.
La decisión está en el ADR [0006](adr/0006-gestor-en-typescript.md).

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
> alternativa que se activa con `make arrancar-ts` y comparte con ella la base de datos y el esquema.

## El mismo contrato

Todo lo que ven los demás servicios es idéntico: las rutas, los códigos de estado, los textos de error y
los nombres de las herramientas. El código de TypeScript lo declara en cada fichero con un «porta» que
nombra su equivalente en Python.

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

El `Llamante` (en [`llamante.ts`](../gestor-ts/src/mcp/llamante.ts)) se construye solo desde la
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

La estructura de `gestor-ts/src` sigue la del gestor de Python:

| Ruta | Qué contiene |
| --- | --- |
| `servidor.ts` | El arranque: ajustes, esquema bajo el cerrojo consultivo y escucha en el puerto 8001 (variable `PUERTO`). |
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

Antes de llegar al transporte hay dos barreras más, en este orden: primero el token (401) y después una
protección contra DNS rebinding (`seguridadDelTransporte`), que responde 421 si el `Host` no está en
`GESTOR_HOSTS_PERMITIDOS` y 403 si llega una cabecera `Origin`.

Un permiso denegado devuelve un error de herramienta con el texto `permiso_denegado` y ningún dato. Un
fallo inesperado devuelve `error_interno`: el mensaje de la excepción no sale ni al cliente ni al log,
porque podría contener argumentos o texto de un documento, y solo se registra el tipo del error.

## Cómo valida el token con `jose`

[`ValidadorEntra`](../gestor-ts/src/identidad/validador.ts) valida tokens de acceso v2 de Entra ID. `jose`
comprueba la firma, y el resto de reglas las aplica el propio código, porque `jose` es más permisiva por
defecto que PyJWT: acepta `aud` como lista y no mira si `iat` está en el futuro. El objetivo es que los
dos gestores acepten y rechacen los mismos tokens.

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

Los extractores de números de procedimiento y NIF y la extracción del texto tienen que dar el mismo
resultado que en Python: si no, el mismo PDF produciría candidatos distintos según el gestor que lo
reciba. Hay dos diferencias entre los lenguajes que el código resuelve de forma explícita:

- `\b` de JavaScript es ASCII y el de Python es Unicode. En
  [`extractores.ts`](../gestor-ts/src/dominio/extractores.ts) se imita con lookarounds sobre letras,
  números y «_» (`\p{L}`, `\p{N}`).
- La extracción de texto usa `unpdf` en lugar de `pypdf`. Une las páginas con un salto de línea, quita
  el carácter nulo (Postgres no lo admite) y distingue dos errores: `no_es_pdf` y `sin_texto`.

La paridad no se da por supuesta, se comprueba con un fichero generado por Python:

```mermaid
flowchart LR
    pdf["12 PDF de demostración<br/>backend/datos/pdf"] --> gen["generar_paridad.py<br/>con pypdf"]
    gen --> json["paridad-pdf.json<br/>texto, procedimientos y NIF"]
    json --> prueba["texto.test.ts<br/>vitest"]
    pdf --> unpdf["unpdf"]
    unpdf --> prueba
    prueba --> res{"¿Mismo texto,<br/>mismos números y NIF?"}
```

[`generar_paridad.py`](../gestor-ts/pruebas/generar_paridad.py) recorre los PDF de demostración, usa las
funciones reales del backend (`extraer_texto`, `extraer_numeros_procedimiento`, `extraer_nifs`) y guarda
lo que obtiene en [`paridad-pdf.json`](../gestor-ts/pruebas/paridad-pdf.json). Las pruebas de
`gestor-ts/src/dominio/texto.test.ts` cargan ese fichero y comparan con lo que extrae `unpdf`.

> [!IMPORTANT]
> `paridad-pdf.json` es una fotografía de lo que hacía Python cuando se generó. Si cambian los PDF de
> demostración o el extractor de Python, hay que volver a ejecutar `generar_paridad.py` desde el entorno
> del backend (`cd backend && uv run python ../gestor-ts/pruebas/generar_paridad.py`).

## Cómo se arranca

```bash
make arrancar-ts
```

Ejecuta `docker compose -f docker-compose.yml -f docker-compose.ts.yml up -d --build`. El fichero
[`docker-compose.ts.yml`](../docker-compose.ts.yml) solo sobrescribe el servicio `gestor`: construye la
imagen con [`gestor-ts/Dockerfile`](../gestor-ts/Dockerfile) (el contexto es la raíz del repositorio) y
cambia el `command`. El resto de servicios, los puertos y las variables de entorno son los mismos.

El `Dockerfile` tiene dos etapas. La primera instala las dependencias y compila con `tsc`; la segunda
instala solo las de producción, copia lo compilado y el esquema `backend/sql/001_esquema.sql`
(`ESQUEMA_SQL=/app/sql/001_esquema.sql`) y ejecuta `node dist/servidor.js` con el usuario `node`, en el
puerto 8001.

Al arrancar, [`servidor.ts`](../gestor-ts/src/servidor.ts) hace lo mismo que el gestor de Python:

1. Lee los ajustes (`leerAjustes`) con las mismas variables y valores por defecto que `config.py`.
2. Con `PROVEEDOR_IA=azure`, se niega a arrancar si hay una clave o un token de Azure OpenAI en el
   entorno (`comprobarConfigAzure`), como en el ADR [0005](adr/0005-proveedor-de-ia-intercambiable.md).
3. Aplica el esquema (idempotente) dentro de un cerrojo consultivo no bloqueante
   (`pg_try_advisory_lock` en bucle, con la misma clave que en Python), para que API, worker y gestor
   no se pisen al arrancar a la vez.
4. Escucha, y cierra el servidor y el pool al recibir `SIGTERM` o `SIGINT`.

Los embeddings de la consulta de búsqueda se calculan con Ollama (`nomic-embed-text`, con el prefijo
`search_query: `) o con Azure OpenAI con token de Entra y sin clave. En los dos casos el vector tiene 768
dimensiones; si no, falla.

## La prueba con el cliente Python

El agente no cambia, así que la prueba más exigente es usar su propio cliente contra el gestor nuevo.
[`interop_cliente_python.py`](../gestor-ts/pruebas/interop_cliente_python.py) arranca un servidor de
pruebas de TypeScript (con un JWKS falso y un embebedor determinista; no se usa nunca en producción) y,
con el entorno de `backend/`, crea un `ClienteGestor` real y comprueba:

- `leer_documento` como agente;
- `buscar_expedientes`, con los candidatos esperados;
- `describir_expedientes`;
- `archivar_documento` como persona, con un token OBO;
- `archivar_documento` como agente, que tiene que dar `PermisoDenegado`.

Si algo no cuadra por el transporte, se corrige el servidor de TypeScript, nunca el cliente de Python.

Aparte, `gestor-ts` tiene sus propias pruebas con vitest, que usan una base de datos real
(`DATABASE_URL_TEST`; por defecto, `expedientes_test` en el puerto 5433) y se ejecutan con
`make tests-ts`. Cubren la validación del token, la matriz de permisos de las herramientas, la bandeja,
el repositorio, los extractores, los embeddings y la paridad del PDF. La puerta de calidad y la CI tienen
un job `gestor-ts` con la comprobación de tipos, ESLint y estas pruebas.

## Limitaciones

| Limitación | Consecuencia |
| --- | --- |
| Hay dos implementaciones del mismo contrato. | Un cambio en el contrato hay que hacerlo en las dos, y las pruebas de interoperabilidad son lo que avisa de que se han separado. |
| `unpdf` y `pypdf` no son el mismo extractor. | La paridad se comprueba con los 12 PDF de demostración, no con cualquier PDF: otro documento podría dar un texto algo distinto. |
| `paridad-pdf.json` se genera a mano. | Si se olvida regenerarlo, la prueba compara contra una versión antigua de Python. |
| El gestor en TypeScript no se despliega en Azure con los scripts actuales. | Sigue siendo una alternativa para local y para las pruebas. |

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`gestor-ts/src/servidor.ts`](../gestor-ts/src/servidor.ts) | El arranque, el cerrojo de la base y la parada ordenada. |
| [`gestor-ts/src/app.ts`](../gestor-ts/src/app.ts) | `crearApp`: rutas, `requireBearerAuth`, protección del transporte y el manejador MCP sin sesión. |
| [`gestor-ts/src/bandeja.ts`](../gestor-ts/src/bandeja.ts) | `POST /bandeja`: token, límite de 10 MB, nombre seguro y extracción. |
| [`gestor-ts/src/mcp/servidor-mcp.ts`](../gestor-ts/src/mcp/servidor-mcp.ts) | Las cuatro herramientas y sus permisos. |
| [`gestor-ts/src/mcp/llamante.ts`](../gestor-ts/src/mcp/llamante.ts) | El `Llamante` inmutable y `llamanteDe`. |
| [`gestor-ts/src/identidad/validador.ts`](../gestor-ts/src/identidad/validador.ts) | `ValidadorEntra`, `verificarTokenGestor` y `ErrorToken`. |
| [`gestor-ts/src/dominio/repositorio.ts`](../gestor-ts/src/dominio/repositorio.ts) | El acceso SQL: guardar, obtener, buscar, describir y archivar. |
| [`gestor-ts/src/dominio/texto.ts`](../gestor-ts/src/dominio/texto.ts) | `extraerTexto` con `unpdf`. |
| [`gestor-ts/src/dominio/extractores.ts`](../gestor-ts/src/dominio/extractores.ts) | Números de procedimiento y NIF. |
| [`gestor-ts/src/dominio/embeddings.ts`](../gestor-ts/src/dominio/embeddings.ts) | Embeddings con Ollama o Azure OpenAI. |
| [`gestor-ts/pruebas/generar_paridad.py`](../gestor-ts/pruebas/generar_paridad.py) | Genera `paridad-pdf.json` con el código de Python. |
| [`gestor-ts/pruebas/interop_cliente_python.py`](../gestor-ts/pruebas/interop_cliente_python.py) | La prueba con el `ClienteGestor` real. |
| [`gestor-ts/Dockerfile`](../gestor-ts/Dockerfile) | La imagen en dos etapas. |
| [`docker-compose.ts.yml`](../docker-compose.ts.yml) | Sustituye el servicio `gestor` por el de TypeScript. |

<!-- navegacion -->

---

[← 16. Decisiones, limitaciones y siguientes pasos](16-decisiones-y-limitaciones.md) · [Índice](README.md) · [19. Glosario →](19-glosario.md)

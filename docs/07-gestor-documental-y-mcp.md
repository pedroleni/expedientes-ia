# 7. El gestor documental y el servidor MCP

Este apartado describe el gestor documental: el servicio que guarda los documentos y los expedientes y
que decide, con el token de cada llamada, quién puede leer, buscar o archivar. Cubre su servidor MCP y
sus cuatro herramientas, la bandeja REST por la que entran los PDF, la búsqueda híbrida con pgvector y
el cliente MCP con el que el agente le habla. La decisión de fondo está en el ADR
[0004](adr/0004-mcp-con-permisos-en-el-gestor.md).

> [!NOTE]
> Existe una segunda implementación de este gestor en TypeScript, con el mismo contrato, en su propio
> repositorio (`expedientes-gestor-ts`, en la carpeta hermana), que se activa con `make arrancar-ts`. Se
> describe en [El gestor en TypeScript](17-gestor-en-typescript.md).

## Qué es y por qué es un servicio aparte

En un despacho real, los documentos vivirían en un gestor documental corporativo. Aquí ese papel lo
hace un **gestor simulado**: una aplicación FastAPI propia
([`gestor/app.py`](../backend/src/expedientes/gestor/app.py)) con las tablas del esquema `gestor`
(`gestor.expedientes` y `gestor.documentos`).

Es un servicio aparte, con su propia audiencia en Entra ID (`expedientes-gestor`), porque es la
**frontera de confianza**: el agente trabaja con texto que no controla y con la salida de un modelo, así
que los permisos no pueden depender de lo que el agente diga. El gestor valida el token en cada
petición y decide con sus claims y con sus propios datos (los grupos guardados con cada documento). Ni la
API ni el agente pueden saltarse esa comprobación, porque no tocan los documentos de otra forma.

La aplicación tiene tres entradas:

| Ruta | Qué es | Autenticación |
| --- | --- | --- |
| `GET /salud` | Comprobación de vida. | Ninguna. |
| `POST /bandeja` | Recepción de un PDF en nombre de una persona. | Token de Entra con el ámbito `Documentos.Gestionar`. |
| `/mcp` | Servidor MCP con las cuatro herramientas. | Token de Entra validado por `VerificadorEntra`. |

## Quién llama a qué

```mermaid
flowchart LR
    W["Worker<br/>grafo del agente"]
    API["API FastAPI"]
    subgraph GES["Gestor documental, puerto 8001"]
        B["POST /bandeja"]
        M["Servidor MCP<br/>ruta /mcp"]
    end
    PG[("Postgres<br/>esquema gestor")]
    EMB["Modelo de embeddings<br/>Ollama o Azure OpenAI"]

    W -->|"token de aplicación<br/>leer_documento<br/>buscar_expedientes<br/>describir_expedientes"| M
    API -->|"OBO de quien sube"| B
    API -->|"OBO de quien mira o decide<br/>leer_documento<br/>describir_expedientes<br/>archivar_documento"| M
    M -->|"embebe la consulta"| EMB
    B --> PG
    M --> PG
```

- **El worker** usa el token de aplicación de la API (rol `Documentos.Leer`) en los nodos
  `leer_documento`, `buscar_candidatos`, `proponer` y `validar`.
- **La API** usa el OBO de la persona: para subir el PDF a la bandeja, para enseñar un documento con su
  texto y sus candidatos (`leer_documento` y `describir_expedientes`) y, dentro del nodo
  `archivar_con_obo`, para archivar.
- La SPA nunca llega al gestor. Cómo se obtiene cada token está en
  [Identidad: Entra ID y On-Behalf-Of](06-identidad-entra-y-obo.md).

## El servidor MCP

[`crear_servidor`](../backend/src/expedientes/gestor/servidor_mcp.py) monta un `MCPServer` (SDK de MCP
para Python, versión 2) llamado `gestor-documental`:

```python
servidor = MCPServer(
    NOMBRE_SERVIDOR,
    instructions=(...),
    token_verifier=VerificadorEntra(validador, ajustes.api_client_id),
    auth=AuthSettings(
        issuer_url=validador.emisor,
        resource_server_url=ajustes.gestor_url_recurso,
        required_scopes=None,
        # El `aud` de Entra es el client id del gestor, no esta URL: la audiencia
        # ya la comprueba `ValidadorEntra`.
        validate_token_resource=False,
    ),
)
```

- **Transporte Streamable HTTP.** `servidor.streamable_http_app(...)` crea la aplicación MCP en la ruta
  por defecto, `/mcp`, y `crear_app` la monta en `/` al final, después de `/salud` y `/bandeja`. Como
  va montada dentro de FastAPI, su lifespan no se ejecuta solo: el de la app del gestor arranca
  `servidor.session_manager.run()`.
- **Hosts permitidos.** `TransportSecuritySettings(allowed_hosts=ajustes.lista_hosts_gestor)` protege
  contra el DNS rebinding: una petición con otra cabecera `Host` recibe 421
  (`test_el_gestor_solo_atiende_los_hosts_configurados`). El SDK lo comprueba después del token: sin
  un token válido, la respuesta es antes un 401. Por defecto valen `gestor:8001`,
  `localhost:8001` y `127.0.0.1:8001`; en Azure, el nombre interno del gestor con y sin `:443`. No se
  configura `allowed_origins`, así que el SDK rechaza con 403 cualquier petición que traiga cabecera
  `Origin`, como las de un navegador.
- **`TokenVerifier`.** `VerificadorEntra` valida el token con `ValidadorEntra` (audiencia
  `gestor_client_id`) en un hilo aparte, porque consultar el JWKS es bloqueante. Devuelve `None` (y el
  SDK responde 401) si el token no vale, si no trae ni ámbitos ni roles, o si es de aplicación y su `azp`
  no es la API. Si vale, entrega al SDK un `AccessToken` con `groups`, `roles`, `oid` y `es_aplicacion`.
- **Recurso protegido.** `AuthSettings` anuncia `GESTOR_URL_RECURSO` como recurso protegido y el emisor
  de Entra como servidor de autorización. El 401 lleva en `WWW-Authenticate` la URL de sus metadatos,
  `<origen>/.well-known/oauth-protected-resource/mcp`
  (`test_la_url_del_recurso_sale_de_la_configuracion`). `required_scopes=None`: el SDK no filtra por
  ámbito, cada herramienta decide.

## Las herramientas

| Herramienta | Argumentos | Devuelve | Quién puede | Errores |
| --- | --- | --- | --- | --- |
| `leer_documento` | `documento_id` | `DocumentoLeido`: `documento_id`, `texto`, `numeros_procedimiento`, `nifs`. | El agente, cualquier documento. Una persona, si comparte grupo con el documento. | `permiso_denegado`; `documento_no_encontrado` (solo al agente). |
| `buscar_expedientes` | `documento_id`, `numero_procedimiento` (o `null`), `nifs` (hasta 50), `consulta` | `ResultadoBusqueda`: hasta 5 `candidatos` con `id`, `numero_procedimiento`, `titulo`, `nifs`, `grupo` y `puntuacion`. | Solo el agente. Busca entre los expedientes de los grupos del documento. | `permiso_denegado`. |
| `describir_expedientes` | `expediente_ids` (hasta 50) | `ExpedientesDescritos`: los `expedientes` pedidos que existan, en el mismo orden, con `puntuacion` 0. | El agente, todos. Una persona, solo los de sus grupos. | `permiso_denegado`. |
| `archivar_documento` | `documento_id`, `expediente_id`, `tipo_documento` (`demanda`, `contestacion`, `sentencia`, `auto`, `providencia`, `diligencia`, `escrito`, `contrato` u `otro`) | `ResultadoArchivo`: `archivado` y `ya_estaba`. | Solo una persona, si el grupo del expediente está entre los suyos y entre los del documento. | `permiso_denegado` (también si el documento no existe); `ya_archivado_en_otro_expediente`. |

Las tres primeras se declaran con `ToolAnnotations(read_only_hint=True)`. `archivar_documento` lleva
`read_only_hint=False`, `destructive_hint=False` e `idempotent_hint=True`. Las anotaciones son pistas
para el cliente; los permisos no dependen de ellas.

`archivar_documento` es idempotente de verdad: [`repositorio.archivar`](../backend/src/expedientes/gestor/repositorio.py)
bloquea la fila con `SELECT … FOR UPDATE`. Si el documento ya está en ese expediente, devuelve
`ya_estaba: true` sin tocar nada; si está en otro, falla con `DocumentoYaArchivado` y no lo mueve. Al
archivar guarda `archivado_por` (el `oid` de la persona) y `archivado_en`.

## Cómo decide el gestor ante cada llamada

`llamante_actual()` reconstruye un `Llamante` a partir del token ya validado, y cada herramienta
pregunta por `es_agente` (aplicación con `Documentos.Leer`) o `es_persona` (delegado con
`Documentos.Gestionar`). Nunca usa un dato de la petición para decidir quién llama.

```mermaid
flowchart TD
    A["Petición a /mcp"] --> V{"¿Token válido para el gestor?<br/>VerificadorEntra"}
    V -->|"no"| E401["401 con resource_metadata"]
    V -->|"sí"| H{"¿Host permitido?"}
    H -->|"no"| E421["421"]
    H -->|"sí"| K{"¿Quién llama?"}
    K -->|"aplicación con Documentos.Leer"| AG["Agente"]
    K -->|"delegado con Documentos.Gestionar"| PE["Persona"]
    K -->|"otro"| D["permiso_denegado"]
    AG -->|"archivar"| D
    AG -->|"leer, buscar o describir"| OKA["Responde<br/>búsqueda limitada a los<br/>grupos del documento"]
    PE -->|"buscar"| D
    PE -->|"describir"| OKD["Solo expedientes<br/>de sus grupos"]
    PE -->|"leer"| GL{"¿Comparte grupo<br/>con el documento?"}
    GL -->|"no, o no existe"| D
    GL -->|"sí"| OKL["Texto, números y NIF"]
    PE -->|"archivar"| GA{"¿Grupo del expediente en los<br/>suyos y en los del documento?"}
    GA -->|"no"| D
    GA -->|"sí"| ARC["Archiva a nombre de su oid"]
```

### Errores sin datos

Un rechazo es un error de herramienta con un código fijo y nada más:

```python
def _error(codigo: str) -> CallToolResult:
    """Error de herramienta con un código fijo y ningún dato más."""
    return CallToolResult(content=[TextContent(type="text", text=codigo)], is_error=True)
```

No lleva `structured_content` ni un segundo bloque (`_denegado` en
[`test_permisos_mcp.py`](../backend/tests/gestor/test_permisos_mcp.py) lo comprueba así). A una persona
no se le dice si un documento existe: un documento inexistente y uno ajeno dan el mismo
`permiso_denegado` (`test_persona_no_sabe_si_un_documento_existe`). El log solo dice en qué herramienta
y qué tipo de llamante («sin identidad», «aplicación» o «persona»), nunca el token
(`test_el_token_no_aparece_en_logs_ni_respuestas`). Si una herramienta falla de forma inesperada, el SDK
devuelve un error genérico («Error executing tool …») y el texto de la excepción se queda en el
servidor.

## Permisos por grupo

Cada documento guarda en `gestor.documentos.grupos_permitidos` los grupos que podrán verlo. Salen de la
claim `groups` del token OBO de quien lo sube, ya validado, y nunca de un campo de la petición
(`test_bandeja_guarda_grupos_del_token`). Desde ese momento:

- **Leer** (persona): sus grupos tienen que cruzarse con `grupos_permitidos`.
- **Buscar** (agente): solo entre los expedientes cuyo `grupo` está en `grupos_permitidos`. El filtro va
  en el `WHERE` de la consulta, antes de ordenar.
- **Archivar** (persona): el grupo del expediente tiene que estar entre los suyos **y** entre los del
  documento (`test_persona_no_archiva_en_expediente_ajeno_al_documento`).

**El agente no puede ampliar los grupos con argumentos.** `buscar_expedientes` no tiene ningún parámetro
de grupos: quien llama solo indica el documento, y el gestor lee sus grupos de la tabla. El número, los
NIF y la consulta solo cambian el orden dentro de lo visible. Pasar los grupos como argumento permitiría
pedir los de otro equipo (ADR 0004, alternativas).

> [!NOTE]
> La separación por equipos se aplica a las personas y a la búsqueda de candidatos, no a la lectura del
> agente. La identidad del agente puede leer cualquier documento y describir cualquier expediente
> (`describir_expedientes` sin filtro de grupos). Lo que no puede es archivar.

## La bandeja REST: `POST /bandeja`

La API reenvía aquí el PDF que sube una persona, con el OBO de esa persona. La dependencia
`dependencia_identidad(validador, ambito="Documentos.Gestionar")` valida el token **antes** de leer el
cuerpo.

```mermaid
flowchart TD
    R["POST /bandeja con el OBO"] --> T{"¿Token válido?"}
    T -->|"no hay o no vale"| X401["401"]
    T -->|"sin Documentos.Gestionar,<br/>por ejemplo de aplicación"| X403["403"]
    T -->|"sí"| L{"¿Content-Length?"}
    L -->|"falta"| X411["411"]
    L -->|"más de 10 MB y margen"| X422a["422 supera 10 MB<br/>o falta el archivo"]
    L -->|"bien"| F["Lee el campo archivo<br/>como mucho 1 archivo y 10 campos"]
    F -->|"sin archivo o más de 10 MB"| X422a
    F --> P{"¿Empieza por<br/>la cabecera de PDF?"}
    P -->|"no"| X422b["422 no es un PDF"]
    P -->|"sí"| X["extraer_texto con pypdf<br/>en un hilo aparte"]
    X -->|"ilegible"| X422b
    X -->|"sin capa de texto"| X422c["422 el PDF no tiene texto"]
    X -->|"texto"| G["guardar_documento"]
    G --> OK["201 con documento_id"]
```

- **Límites.** Se exige `Content-Length`; si supera 10 MB más 64 KB de margen para el multipart, se
  rechaza sin leer nada. Después se leen como mucho 10 MB + 1 byte del campo `archivo` y se vuelve a
  comprobar. Los mensajes de los 422 están en español y la API los reenvía a la web (recortados a 200
  caracteres).
- **Nombre seguro.** `_nombre_seguro` se queda solo con el nombre (sin rutas, también con `\`), quita
  los caracteres no imprimibles, recorta a 255 caracteres y, si queda vacío, usa `documento.pdf`. Así,
  `../../demanda-nordelia.pdf` se guarda como `demanda-nordelia.pdf`.
- **Texto.** [`extraer_texto`](../backend/src/expedientes/gestor/texto.py) une el texto de todas las
  páginas con pypdf, en `asyncio.to_thread` porque es CPU. Cualquier fallo al leer el PDF se trata como
  «no es un PDF». Quita el carácter nulo, que Postgres no admite en columnas de texto. Un escaneo sin
  capa de texto se rechaza: no hay OCR.
- **Números de procedimiento y NIF.** `guardar_documento` los extrae del texto con los extractores
  deterministas de [`agente/extractores.py`](../backend/src/expedientes/agente/extractores.py)
  (`\b\d{1,5}/\d{4}\b` para el número; DNI o CIF, normalizados a mayúsculas y sin guiones). Así el gestor
  tiene su propia copia y no depende de lo que diga quien llama.
- **Lo que se guarda.** El PDF (`bytea`), el texto, los números, los NIF, `grupos_permitidos`,
  `subido_por` (el `oid`) y `estado = 'bandeja'`. Responde solo `{"documento_id": ...}`.

En la bandeja **no se calculan embeddings**. Los vectores son de los expedientes y de la consulta, como
se ve en la búsqueda.

## La búsqueda híbrida

`repositorio.buscar_expedientes` combina coincidencia exacta y similitud semántica en una sola consulta,
siempre dentro de los grupos del documento:

```mermaid
flowchart LR
    D["documento_id"] --> GP["grupos_permitidos<br/>del documento"]
    GP --> W["WHERE e.grupo = ANY(...)<br/>solo expedientes visibles"]
    N["numero_procedimiento<br/>y NIF"] --> EX["exacto: mismo número<br/>o NIF de alguna parte"]
    C["consulta"] --> EMB["embedding de la consulta"]
    EMB --> SIM["similitud coseno con<br/>resumen_embedding"]
    W --> EX
    W --> SIM
    EX --> ORD["ORDER BY exacto, similitud, id<br/>LIMIT 5"]
    SIM --> ORD
    ORD --> R["Candidatos: 1.0 si es exacto,<br/>si no, la similitud"]
```

```sql
WITH visibles AS (
    SELECT e.id, e.numero_procedimiento, e.titulo, e.partes, e.grupo,
           (
               (%(numero)s::text IS NOT NULL AND e.numero_procedimiento = %(numero)s::text)
               OR EXISTS (
                   SELECT 1
                   FROM jsonb_array_elements(e.partes) AS parte
                   WHERE upper(replace(replace(parte ->> 'nif', '-', ''), ' ', ''))
                         = ANY(%(nifs)s::text[])
               )
           ) AS exacto,
           coalesce(1 - (e.resumen_embedding <=> %(consulta)s::vector), 0) AS similitud
    FROM gestor.expedientes AS e
    JOIN gestor.documentos AS d ON d.id = %(documento)s
    WHERE e.grupo = ANY(d.grupos_permitidos)
)
SELECT id, numero_procedimiento, titulo, partes, grupo, exacto, similitud
FROM visibles
ORDER BY exacto DESC, similitud DESC, id
LIMIT %(limite)s
```

- **Vectores.** `gestor.expedientes.resumen_embedding` es `vector(768)` con un índice HNSW
  (`vector_cosine_ops`). Se calcula al cargar los expedientes (`datos.generar --cargar`, con el prefijo
  `search_document: `), y `insertar_expediente` rechaza un vector de otra dimensión.
- **Consulta.** El gestor embebe la `consulta` al buscar, con `embeddings.embeber(texto, "search_query: ")`.
  Con Ollama (`nomic-embed-text`) el prefijo distingue consulta de documento
  (`test_buscar_embebe_la_consulta_con_prefijo_de_consulta`); con Azure OpenAI no se añade y se piden
  768 dimensiones (`test_embeddings_azure_768_sin_prefijo`, en `tests/test_proveedor_ia.py`). Con
  `PROVEEDOR_IA=azure`, el gestor comprueba la configuración al arrancar y no arranca si falta algo o si
  hay una clave de API en el entorno.
- **Qué envía el agente.** El nodo `buscar_candidatos` manda el primer número de procedimiento del
  texto, sus NIF y los primeros 2.000 caracteres del texto con los NIF enmascarados como consulta.

## El cliente MCP del agente

[`ClienteGestorMCP`](../backend/src/expedientes/agente/cliente_gestor.py) implementa el puerto
`ClienteGestor` del grafo. Cada llamada abre una conexión nueva (`httpx2.AsyncClient` con la cabecera
`Authorization: Bearer <token>` y un `Client` de MCP sobre `streamable_http_client`) contra
`GESTOR_URL` + `/mcp`, llama a la herramienta y la cierra. El token solo vive en la cabecera de esa
conexión, y cada llamada lleva el que le corresponde: el del agente para leer y el OBO para archivar.

```mermaid
flowchart TD
    L["_llamar: conexión nueva<br/>con el token de esa llamada"] --> Q{"¿Conecta y responde?"}
    Q -->|"no: red, 401 o protocolo"| EG1["ErrorGestor<br/>solo con los tipos de excepción"]
    Q -->|"sí"| ER{"¿is_error?"}
    ER -->|"sí, permiso_denegado"| PD["PermisoDenegado"]
    ER -->|"sí, otro código"| EG2["ErrorGestor"]
    ER -->|"no"| SC["structured_content<br/>o el JSON del texto"]
    SC -->|"lista de candidatos rota"| EG2
    PD --> API1["API: 404 al ver un documento<br/>403 al archivar"]
    EG1 --> API2["API: 502, o el documento sin texto<br/>worker: hilo en error"]
    EG2 --> API2
```

- Los mensajes de error **nunca llevan el texto original**: de un fallo de conexión solo se guardan los
  nombres de los tipos de excepción (también los de un `ExceptionGroup`), y se lanza `from None` para no
  encadenar la original, que podría repetir argumentos con texto del documento
  (`test_gestor_inalcanzable_no_muestra_el_token`).
- Si la lista de candidatos no valida con `Candidato`, el `ErrorGestor` tampoco se encadena: el error de
  validación repetiría los datos recibidos, NIF incluidos.
- Un `ya_archivado_en_otro_expediente` llega a la API como `ErrorGestor`, y la API responde 502.

## Lo que queda registrado

El gestor no escribe en `app.auditoria`: esa tabla la llenan la API (paso `subido`), los nodos del
grafo (`leido`, `candidatos_buscados`, `propuesta`, `validado`, `esperando_revision`, `decision`,
`archivado` o `rechazado`) y el worker (`error`, si el grafo falla). Ver [Datos y persistencia](09-datos-y-persistencia.md).

Lo que sí deja el gestor:

- En `gestor.documentos`: `subido_por` y `creado` al recibir; `estado`, `expediente_id`,
  `tipo_documento`, `archivado_por` y `archivado_en` al archivar.
- En el log: «Documento … recibido en la bandeja», «Documento … archivado en …», cada permiso denegado
  con la herramienta y el tipo de llamante, y cada token rechazado con su motivo. Nunca el token ni el
  texto.

## Limitaciones

- Los grupos del documento son **todos** los de quien lo sube, en el momento de subirlo. Si alguien está
  en dos equipos, el documento queda visible para los dos; si cambian sus grupos después, el documento
  no cambia. Los permisos dependen de que los grupos se fijen bien al subirlo (ADR 0004).
- La identidad del agente lee cualquier documento y describe cualquier expediente.
- Cada llamada valida un JWT y abre una conexión MCP nueva (ADR 0004).
- No hay OCR: un PDF sin capa de texto se rechaza.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`gestor/app.py`](../backend/src/expedientes/gestor/app.py) | App FastAPI del gestor: `/salud`, `POST /bandeja`, montaje del servidor MCP y `TransportSecuritySettings`. |
| [`gestor/servidor_mcp.py`](../backend/src/expedientes/gestor/servidor_mcp.py) | `VerificadorEntra`, `Llamante`, `crear_servidor` y las cuatro herramientas. |
| [`gestor/repositorio.py`](../backend/src/expedientes/gestor/repositorio.py) | `guardar_documento`, `obtener_documento`, `buscar_expedientes`, `describir_expedientes`, `archivar` e `insertar_expediente`. |
| [`gestor/texto.py`](../backend/src/expedientes/gestor/texto.py) | `extraer_texto` con pypdf. |
| [`agente/cliente_gestor.py`](../backend/src/expedientes/agente/cliente_gestor.py) | `ClienteGestorMCP` y la traducción de errores. |
| [`agente/puertos.py`](../backend/src/expedientes/agente/puertos.py) | Puerto `ClienteGestor`, `PermisoDenegado` y `ErrorGestor`. |
| [`embeddings.py`](../backend/src/expedientes/embeddings.py) | `embeber` con Ollama o Azure OpenAI y sus prefijos. |
| [`sql/001_esquema.sql`](../backend/sql/001_esquema.sql) | Tablas `gestor.expedientes` y `gestor.documentos` e índice HNSW. |
| [`tests/gestor/`](../backend/tests/gestor/) | Permisos de cada herramienta por HTTP con tokens firmados, bandeja, repositorio y configuración. |
| [`tests/agente/test_cliente_gestor.py`](../backend/tests/agente/test_cliente_gestor.py) | Cliente MCP contra un gestor en memoria. |

<!-- navegacion -->

---

[← 6. Identidad: Entra ID y On-Behalf-Of](06-identidad-entra-y-obo.md) · [Índice](README.md) · [8. Seguridad →](08-seguridad.md)

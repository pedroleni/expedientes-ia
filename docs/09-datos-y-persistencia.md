# 9. Datos y persistencia

Todo el estado del sistema vive en una sola base de datos PostgreSQL 17 con pgvector. Este apartado
describe sus esquemas y tablas, la cola de trabajos y los hilos de decisión, las tablas del checkpointer
de LangGraph, cómo se prepara la base al arrancar, los embeddings y los datos ficticios con los que se
prueba el sistema.

## Una base, dos esquemas

Se usa la imagen `pgvector/pgvector:pg17` (véase `docker-compose.yml`): Postgres 17 con la extensión
`vector`. El esquema ([001_esquema.sql](../backend/sql/001_esquema.sql)) crea además `pgcrypto` y dos
esquemas.

**Por qué una sola base.** El sistema necesita a la vez búsqueda por similitud, una cola, estado de
hilos, auditoría y los checkpoints del grafo. Con Postgres todo eso son tablas: hay una sola cosa que
desplegar, respaldar y vigilar, el estado de cada hilo se puede inspeccionar con SQL y la creación del
hilo, su auditoría y su trabajo se hacen en **una transacción** (véase la cola, más abajo). La
alternativa (una base vectorial, una cola de mensajes y un almacén de estado) habría multiplicado las
piezas para un volumen que no las pide. El coste es que todo depende de una instancia y, en el caso del
checkpointer, del formato de sus tablas ([ADR 0003](adr/0003-langgraph-con-checkpointer-postgres.md)).

| Esquema | Contenido | Quién lo usa |
| --- | --- | --- |
| `gestor` | `expedientes` y `documentos`: el gestor documental simulado. | El servicio **gestor** (a través de `gestor/repositorio.py`). La API y el worker no lo consultan: piden los datos al gestor por MCP o REST. La carga de datos y la evaluación usan el repositorio directamente. |
| `app` | `trabajos`, `hilos` y `auditoria`. | La **API** (crea hilos y trabajos, reserva decisiones, lee la línea de tiempo) y el **worker** (toma trabajos y actualiza hilos y auditoría). |
| `public` (por defecto) | Las tablas del checkpointer de LangGraph. | La **API** y el **worker**, a través de `AsyncPostgresSaver`. |

```mermaid
flowchart LR
    API["API"] -->|"hilos, trabajos,<br/>auditoría"| APP[("esquema app")]
    WK["Worker"] -->|"trabajos, hilos,<br/>auditoría"| APP
    API -->|"checkpoints"| CP[("tablas del<br/>checkpointer")]
    WK -->|"checkpoints"| CP
    GE["Gestor documental"] -->|"expedientes,<br/>documentos"| GES[("esquema gestor")]
    API -.->|"MCP / REST con OBO"| GE
    WK -.->|"MCP con token de aplicación"| GE
```

La separación en esquemas refleja la separación de responsabilidades: lo que sabe «el despacho»
(`gestor`) no se mezcla con lo que sabe la aplicación sobre su propio flujo (`app`). Los permisos del
gestor se aplican en el servicio, no en la base: todos los servicios se conectan con el mismo usuario de
Postgres (véase [Seguridad](08-seguridad.md)).

## Modelo de datos

```mermaid
erDiagram
    EXPEDIENTES ||--o{ DOCUMENTOS : "archiva (FK expediente_id)"
    DOCUMENTOS ||..o| HILOS : "documento_id (lógica)"
    DOCUMENTOS ||..o{ TRABAJOS : "documento_id (lógica)"
    DOCUMENTOS ||..o{ AUDITORIA : "documento_id (lógica)"
    HILOS ||..o{ CHECKPOINTS : "thread_id = documento_id"
    CHECKPOINTS ||..o{ CHECKPOINT_WRITES : "thread_id, checkpoint_ns, checkpoint_id"

    EXPEDIENTES {
        text id PK
        text numero_procedimiento UK
        text titulo
        jsonb partes
        text grupo
        text resumen
        vector resumen_embedding
    }
    DOCUMENTOS {
        uuid id PK
        text nombre_archivo
        bytea pdf
        text texto
        text_array numeros_procedimiento
        text_array nifs
        text_array grupos_permitidos
        text subido_por
        text estado
        text expediente_id FK
        text tipo_documento
        text archivado_por
        timestamptz archivado_en
        timestamptz creado
    }
    TRABAJOS {
        bigserial id PK
        uuid documento_id
        text estado
        int intentos
        text error
        timestamptz creado
    }
    HILOS {
        uuid documento_id PK
        text nombre_archivo
        text subido_por
        text estado
        text expediente_propuesto
        jsonb candidatos
        text_array grupos_decision
        timestamptz actualizado
    }
    AUDITORIA {
        bigserial id PK
        uuid documento_id
        text paso
        text actor
        jsonb detalle
        timestamptz cuando
    }
    CHECKPOINTS {
        text thread_id PK
        text checkpoint_ns PK
        text checkpoint_id PK
        jsonb checkpoint
        jsonb metadata
    }
    CHECKPOINT_WRITES {
        text thread_id PK
        text checkpoint_ns PK
        text checkpoint_id PK
        text task_id PK
        int idx PK
        text channel
        bytea blob
    }
```

En el diagrama, `text_array` es `text[]` en SQL y `vector` es `vector(768)`. Las relaciones con línea
discontinua son **lógicas**: no hay clave foránea entre `app.*` y `gestor.documentos`, porque son dos
esquemas con ciclos de vida distintos, ni entre las tablas del checkpointer. Solo
`gestor.documentos.expediente_id` es una clave foránea real. De las tablas del checkpointer solo se
dibujan algunas columnas; `checkpoint_blobs` y `checkpoint_migrations` también existen y no se dibujan.

### `gestor.expedientes`

| Columna | Tipo | Para qué sirve |
| --- | --- | --- |
| `id` | `text` PK | Identificador legible (`EXP-001`). |
| `numero_procedimiento` | `text` único, no nulo | Número del procedimiento (`214/2026`). Es lo primero que se busca en un documento. |
| `titulo` | `text` | Título del expediente (partes y objeto). |
| `partes` | `jsonb` | Lista de `{"nombre", "nif"}`. De aquí salen los NIF con los que se compara el documento. |
| `grupo` | `text` | Grupo de Entra con acceso al expediente. Es la unidad de permiso. |
| `resumen` | `text` | Resumen que se convierte en vector. |
| `resumen_embedding` | `vector(768)` | Embedding del resumen para la búsqueda por similitud. Admite nulo. |

### `gestor.documentos`

| Columna | Tipo | Para qué sirve |
| --- | --- | --- |
| `id` | `uuid` PK, `gen_random_uuid()` | Id del documento; es también el `thread_id` del grafo. |
| `nombre_archivo` | `text` | Nombre del PDF subido, ya saneado. |
| `pdf` | `bytea` | El PDF original. |
| `texto` | `text` | Texto extraído del PDF. |
| `numeros_procedimiento` | `text[]` | Números de procedimiento que el gestor extrae del texto al guardarlo. |
| `nifs` | `text[]` | NIF extraídos del texto, normalizados. |
| `grupos_permitidos` | `text[]` | Grupos que pueden ver el documento: los del token de quien lo subió. |
| `subido_por` | `text` | `oid` de quien subió el documento (o `sistema` en la evaluación). |
| `estado` | `text`, por defecto `bandeja` | `bandeja` o `archivado`. |
| `expediente_id` | `text` FK a `gestor.expedientes` | Expediente donde se archivó. Nulo mientras está en la bandeja. |
| `tipo_documento` | `text` | Tipo con el que se archivó. |
| `archivado_por` | `text` | `oid` de quien lo archivó. |
| `archivado_en` | `timestamptz` | Cuándo se archivó. |
| `creado` | `timestamptz`, por defecto `now()` | Fecha de subida. |

### `app.trabajos`

| Columna | Tipo | Para qué sirve |
| --- | --- | --- |
| `id` | `bigserial` PK | Orden de la cola: se toma el menor `id` pendiente. |
| `documento_id` | `uuid` | Documento a procesar. |
| `estado` | `text`, por defecto `pendiente` | `pendiente`, `en_curso`, `hecho` o `error`. |
| `intentos` | `int`, por defecto 0 | Cuántas veces se ha tomado el trabajo. |
| `error` | `text` | Tipo y mensaje del fallo, recortado a 500 caracteres. |
| `creado` | `timestamptz` | Cuándo se encoló. |

### `app.hilos`

| Columna | Tipo | Para qué sirve |
| --- | --- | --- |
| `documento_id` | `uuid` PK | Hilo del documento (un hilo por documento). |
| `nombre_archivo` | `text` | Nombre para mostrar en la bandeja. |
| `subido_por` | `text` | `oid` de quien subió el documento. |
| `estado` | `text` | Véase la sección de hilos. |
| `expediente_propuesto` | `text` | Expediente que propuso el agente (sin FK: es un dato de la propuesta). |
| `candidatos` | `jsonb`, por defecto `[]` | Candidatos como `{id, grupo, puntuacion}`. |
| `grupos_decision` | `text[]` | Grupos que pueden decidir: al crear el hilo, los de quien subió; en `preparar_revision`, si hay candidatos, se sustituyen por los grupos de los candidatos. |
| `actualizado` | `timestamptz` | Última modificación. Identifica además la reserva y marca su caducidad. |

### `app.auditoria`

| Columna | Tipo | Para qué sirve |
| --- | --- | --- |
| `id` | `bigserial` PK | Orden de los eventos. |
| `documento_id` | `uuid` | Documento al que se refiere. |
| `paso` | `text` | Qué ocurrió: `subido`, `leido`, `candidatos_buscados`, `propuesta`, `validado`, `esperando_revision`, `decision`, `archivado`, `rechazado` o `error`. |
| `actor` | `text` | Quién: `agente` o el `oid` de la persona. |
| `detalle` | `jsonb` | Datos del paso. Nunca texto del documento ni tokens. |
| `cuando` | `timestamptz` | Momento del evento. |

## Índices

| Índice | Sobre | Para qué |
| --- | --- | --- |
| claves primarias | todas las tablas | Acceso por id. |
| `numero_procedimiento` (único) | `gestor.expedientes` | Un número de procedimiento no se repite. |
| `expedientes_embedding_hnsw` | `gestor.expedientes` USING `hnsw (resumen_embedding vector_cosine_ops)` | Búsqueda aproximada de vecinos más cercanos por distancia coseno. pgvector solo lo usa con un `ORDER BY` por la distancia y `LIMIT`; la consulta de `buscar_expedientes` ordena antes por `exacto`, así que hoy no lo aprovecha. |
| `auditoria_documento` | `app.auditoria (documento_id, id)` | Leer la línea de tiempo de un documento en orden. |

No hay índices sobre `app.trabajos(estado)` ni `app.hilos(estado)`: con el volumen de este laboratorio no
hacen falta, y si crecieran, la cola y la bandeja serían lo primero que indexar. Las tablas del
checkpointer crean los suyos (`thread_id`) al prepararse.

La búsqueda de candidatos (`buscar_expedientes`) no ordena solo por similitud. Ordena así: primero
las coincidencias exactas por número de procedimiento o por NIF de alguna parte (puntuación 1,0) y
después el resto por similitud coseno (`1 - (resumen_embedding <=> consulta)`). Antes de ordenar filtra por
`e.grupo = ANY(d.grupos_permitidos)`: nunca devuelve expedientes fuera de los grupos del documento.

## Auditoría solo de inserción

`app.auditoria` tiene un disparador `BEFORE UPDATE OR DELETE ... FOR EACH ROW` que ejecuta
`app.auditoria_inmutable()`, la cual lanza una excepción («La auditoría no se puede modificar ni
borrar»). Cada paso del agente y cada decisión humana se registra con su actor.

```mermaid
flowchart LR
    A["INSERT"] -->|"permitido"| T[("app.auditoria")]
    B["UPDATE o DELETE<br/>de la aplicación"] -->|"el disparador lanza<br/>una excepción"| X["rechazado"]
    C["TRUNCATE"] -.->|"no dispara<br/>disparadores de fila"| T
    D["Propietario de la tabla:<br/>DISABLE TRIGGER o DROP"] -.-> T
```

Qué protege: un error de la aplicación (o una consulta mal escrita) no puede alterar ni borrar la
auditoría.

Qué **no** protege: el propietario de la tabla puede desactivar o eliminar el disparador; `TRUNCATE` no
dispara los disparadores de fila (los tests lo usan precisamente para limpiar la tabla); y en local la
aplicación se conecta con el usuario `expedientes`, que es el administrador de la instancia. Tampoco
garantiza que lo escrito sea cierto. En producción, la aplicación escribiría con un rol que solo tenga
`INSERT` sobre la tabla.

## La cola `app.trabajos`

Cuando la API recibe un documento, crea en **una transacción** la fila de `app.hilos`, el evento
`subido` de la auditoría y la fila de `app.trabajos`. El worker no puede ver un hilo a medias.

```mermaid
stateDiagram-v2
    [*] --> pendiente: la API encola
    pendiente --> en_curso: el worker lo toma (intentos + 1)
    en_curso --> hecho: el grafo llega a la pausa humana
    en_curso --> error: el grafo falla
    en_curso --> pendiente: recuperación al arrancar el worker
    hecho --> [*]
    error --> [*]
```

- **Toma.** El worker ejecuta un único `UPDATE ... WHERE id = (SELECT id ... WHERE estado = 'pendiente'
  ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id, documento_id`. `FOR UPDATE SKIP LOCKED`
  bloquea la fila elegida e ignora las que otro proceso ya tiene bloqueadas: dos workers nunca toman el
  mismo trabajo y ninguno espera al otro.
- **Fin.** `hecho` no significa «archivado»: significa que la parte del agente terminó y el hilo espera a
  una persona. Si el grafo lanza una excepción, el trabajo y el hilo quedan en `error` y se audita; no se
  relanza, para que un documento roto no pare la cola. No hay reintento automático de los `error`.
- **Recuperación.** Al arrancar, `recuperar_trabajos_en_curso` devuelve a `pendiente` los trabajos que
  quedaron `en_curso` (un worker caído). Al retomarlos, el grafo continúa desde su último checkpoint:
  no repite la llamada al modelo. Esta recuperación **asume un solo worker**: con varios, devolvería a la
  cola trabajos que otro está procesando.

## Los hilos `app.hilos`

El hilo es lo que ve la interfaz: una fila por documento con su estado, el expediente propuesto y los
grupos que pueden decidir.

```mermaid
stateDiagram-v2
    [*] --> procesando: la API crea el hilo
    procesando --> pendiente_revision: preparar_revision
    procesando --> error: falla el grafo
    pendiente_revision --> decidiendo: reserva atómica
    decidiendo --> archivado: aprobar o corregir
    decidiendo --> rechazado: rechazar
    decidiendo --> pendiente_revision: error o liberación
    decidiendo --> decidiendo: reserva caducada, otra petición toma el relevo
    archivado --> [*]
    rechazado --> [*]
    error --> [*]
```

`decidiendo` es un estado interno: hacia fuera la API lo muestra como `pendiente_revision` y con
`puede_decidir` en falso mientras la reserva esté vigente.

### Reserva atómica de la decisión

Dos personas (o dos pestañas) pueden pulsar «Aprobar» a la vez. La API lo resuelve con un único
`UPDATE ... RETURNING`:

```sql
UPDATE app.hilos SET estado = 'decidiendo', actualizado = now()
WHERE documento_id = %s
  AND (estado = 'pendiente_revision'
       OR (estado = 'decidiendo' AND actualizado < now() - interval '5 minutes'))
RETURNING ...
```

```mermaid
sequenceDiagram
    participant A as Petición A
    participant B as Petición B
    participant PG as Postgres
    participant G as Grafo
    A->>PG: UPDATE ... RETURNING
    B->>PG: UPDATE ... RETURNING
    PG-->>A: fila reservada
    PG-->>B: ninguna fila
    B-->>B: 409 El documento ya no está pendiente
    A->>G: reanudar con la decisión y el OBO
    G-->>A: hilo archivado o rechazado
    A->>PG: liberar (solo si sigue con su reserva)
```

Solo una petición recibe la fila. La reserva se identifica por su valor de `actualizado`:

- **Liberación.** Al terminar (o si algo falla) la API devuelve el hilo a `pendiente_revision`, pero solo
  si `estado = 'decidiendo'` y `actualizado` coincide con el de su reserva (`_liberar`). Si el grafo ya
  cerró el hilo, o otra petición tomó el relevo, no hace nada.
- **Caducidad.** Una reserva de más de cinco minutos (`PLAZO_RESERVA`) se considera abandonada y otra
  petición puede tomarla. Es un plazo fijo: una decisión que tardara más podría cruzarse con otra.
- **Sin transacción larga.** No se reanuda el grafo dentro de una transacción, porque sus nodos escriben
  en `app.hilos` con otras conexiones. La atomicidad está en la reserva, no en una transacción abierta.

## Las tablas del checkpointer

`AsyncPostgresSaver` crea al prepararse (`preparar_checkpointer` llama a `setup()`) tablas sin esquema,
en `public`. El `thread_id` es el id del documento.

| Tabla | Qué guarda |
| --- | --- |
| `checkpoint_migrations` | Versión de las migraciones del propio checkpointer. |
| `checkpoints` | Un checkpoint por paso del grafo: su identificador, el padre (`parent_checkpoint_id`), el contenido (`checkpoint`, JSONB) y metadatos. |
| `checkpoint_blobs` | Los valores de los canales del estado (por ejemplo, la propuesta o la validación) serializados, por versión. |
| `checkpoint_writes` | Escrituras pendientes de cada tarea, que permiten reanudar un paso. |

Lo que se guarda es el **estado mínimo** del grafo: id del documento, referencias a candidatos (`id`,
`grupo`, `puntuacion`), la propuesta (con las citas como posiciones), la validación, la decisión y el
resultado. Lo que **no** se guarda:

- El texto del documento y los NIF: cada nodo los vuelve a pedir al gestor.
- Los tokens, incluido el OBO, que viaja en el `context` de la ejecución (véase el
  [ADR 0002](adr/0002-token-fuera-del-checkpoint.md)). Un test lo comprueba buscándolo en estas tablas,
  en `app.hilos` y `app.auditoria`.

Con una excepción documentada: dos textos libres sí se guardan, el `motivo` del modelo (con los NIF
enmascarados) y el `comentario` de quien decide. Al leer un checkpoint solo se reconstruyen los tipos del
estado (`TIPOS_DEL_ESTADO`) y los seguros de LangGraph.

## Preparación de la base al arrancar

El esquema se aplica **al arrancar**, no con una herramienta de migraciones: `aplicar_esquema` ejecuta en
orden todos los `backend/sql/*.sql`, que son idempotentes (`CREATE ... IF NOT EXISTS`,
`CREATE OR REPLACE`). El problema es que API, worker y gestor arrancan a la vez y los tres ejecutan esa
preparación sobre la misma base; el checkpointer, además, lanza `CREATE INDEX CONCURRENTLY`.

La solución es un **cerrojo consultivo** de Postgres (`cerrojo_de_arranque` en
[db.py](../backend/src/expedientes/db.py)): solo un proceso prepara la base a la vez.

```mermaid
sequenceDiagram
    participant API as API
    participant WK as Worker
    participant GE as Gestor
    participant PG as Postgres
    API->>PG: pg_try_advisory_lock
    WK->>PG: pg_try_advisory_lock
    GE->>PG: pg_try_advisory_lock
    PG-->>API: true
    PG-->>WK: false
    PG-->>GE: false
    API->>PG: aplicar_esquema
    API->>PG: checkpointer.setup
    WK-->>PG: pausa de 0,2 s y reintento
    GE-->>PG: pausa de 0,2 s y reintento
    API->>PG: pg_advisory_unlock
    PG-->>WK: true
    WK->>PG: aplicar_esquema y checkpointer.setup
    WK->>PG: pg_advisory_unlock
    PG-->>GE: true
    GE->>PG: aplicar_esquema
    GE->>PG: pg_advisory_unlock
```

Detalles del mecanismo:

- **`pg_try_advisory_lock` con pausas, no `pg_advisory_lock`.** Una sentencia bloqueada esperando el
  cerrojo mantiene abierta su instantánea, y el `CREATE INDEX CONCURRENTLY` del proceso que ya lo tiene
  espera a que acabe. Ese ciclo pasa por la aplicación y Postgres no lo detecta: el arranque se colgaría
  para siempre (`test_arranque.py` lo reproduce). Se reintenta cada 0,2 s (`PAUSA_CERROJO_SEGUNDOS`).
- **Plazo.** Si pasan 60 s (`PLAZO_CERROJO_SEGUNDOS`) sin conseguirlo, lanza `ErrorArranque`.
- **Conexión propia.** El cerrojo vive en una conexión aparte, fuera del pool, ociosa mientras dura: no
  bloquea el índice ni le quita conexiones al pool con las que se prepara la base. La clave es un número
  fijo (`CLAVE_CERROJO_ARRANQUE`).
- **Quién prepara qué.** API y worker usan `preparar_persistencia` (cerrojo, esquema y checkpointer). El
  gestor usa `preparar_esquema` (cerrojo y esquema; no usa el checkpointer).

## Configuración del pool

| Función | La usan | Configuración |
| --- | --- | --- |
| `nuevo_pool` / `crear_pool` | Gestor, carga de datos, evaluación | 1 a 10 conexiones, filas como diccionarios, `autocommit`. `nuevo_pool` lo deja sin abrir, para abrirlo en el lifespan. |
| `crear_pool_checkpointer` | API y worker | Lo mismo, más `prepare_threshold=0` (sentencias preparadas desde la primera ejecución, que pide `AsyncPostgresSaver`) y `check=AsyncConnectionPool.check_connection`, que comprueba cada conexión antes de entregarla para recuperarse si Postgres se reinicia. |

Como el pool va en `autocommit`, las transacciones son explícitas (`conexion.transaction()`), por ejemplo
al crear el hilo o al archivar. `aplicar_esquema` ejecuta cada fichero con `prepare=False`, porque lleva
varias sentencias y no se pueden preparar. El pool es compartido: cada operación toma su propia conexión,
de modo que las peticiones no se esperan entre sí.

## Embeddings

Los expedientes se buscan por similitud entre el texto del documento y el resumen de cada expediente.
Ambos se convierten en vectores de **768 dimensiones** con [embeddings.py](../backend/src/expedientes/embeddings.py).

```mermaid
flowchart LR
    R["Resumen del expediente"] -->|"search_document: + texto"| EM["embeber"]
    Q["Texto del documento<br/>(NIF enmascarados, primeros 2000 caracteres)"] -->|"search_query: + texto"| EM
    EM -->|"proveedor_ia = ollama"| OL["Ollama /api/embed<br/>modelo nomic-embed-text"]
    EM -->|"proveedor_ia = azure"| AZ["Azure OpenAI<br/>despliegue de embeddings<br/>dimensions = 768"]
    OL --> V["vector de 768"]
    AZ --> V
    V --> DB[("gestor.expedientes<br/>resumen_embedding")]
    V -->|"consulta"| BQ["buscar_expedientes<br/>distancia coseno"]
    DB --> BQ
```

| | Ollama (local) | Azure OpenAI |
| --- | --- | --- |
| Modelo | `modelo_embeddings`, por defecto `nomic-embed-text` | El despliegue indicado en `azure_openai_despliegue_embeddings` (el código no fija un modelo concreto) |
| Dimensión | 768 | 768, pedida con el parámetro `dimensions` |
| Prefijos | `search_document: ` al indexar resúmenes y `search_query: ` al buscar | Ninguno (el prefijo es propio de nomic) |
| Autenticación | Ninguna | Token Bearer de Entra con identidad gestionada; sin clave |

Si la respuesta no trae un vector de 768 posiciones, `embeber` lanza `ValueError`; el repositorio hace la
misma comprobación (`_literal_vector`) antes de guardar o consultar. Cambiar de modelo de embeddings con
otra dimensión exige reindexar los expedientes ([ADR 0005](adr/0005-proveedor-de-ia-intercambiable.md)).
Los resúmenes se indexan con `search_document: ` al cargar los datos (`datos/generar.py`); las consultas,
tanto las del gestor como las de la evaluación, usan `search_query: `.

## Datos ficticios

[generar.py](../backend/datos/generar.py) es la fuente de todos los datos de demostración. Todo es
inventado: empresas, personas, números de procedimiento y documentos de identidad. Los NIF y CIF tienen
formato y dígito de control válidos pero no corresponden a nadie.

| Qué genera | Dónde | Detalle |
| --- | --- | --- |
| 8 expedientes | `backend/datos/expedientes.json` | Cuatro mercantiles (EXP-001 a EXP-004) y cuatro laborales (EXP-005 a EXP-008), con `partes` (nombre y NIF), grupo, resumen y título. |
| 12 PDF | `backend/datos/pdf/` | Un documento por caso de la evaluación, escritos con `fpdf2`. La fecha de creación del PDF es fija, de modo que salen idénticos en cada ejecución. |
| Casos de evaluación | `backend/datos/evaluacion.jsonl` | Una línea por PDF (véase [Validación y evaluación](05-validacion-y-evaluacion.md)). |

En `expedientes.json` el grupo es un nombre (`mercantil`, `laboral`). Al cargar, se sustituye por el id
del grupo de Entra de las variables `GRUPO_MERCANTIL_ID` y `GRUPO_LABORAL_ID`; si faltan, el script
termina con un error.

```bash
python -m datos.generar                       # genera PDF, expedientes.json y evaluacion.jsonl
python -m datos.generar --cargar              # además, inserta los expedientes con sus embeddings
python -m datos.generar --subir-como-sistema  # además, sube los PDF a la bandeja como «sistema»
```

- **`make datos`** ejecuta `--cargar` desde el host contra el Postgres de Docker (puerto 5433 del host) y
  con el Ollama del host. Aplica el esquema, calcula el embedding de cada resumen y hace un *upsert* de
  cada expediente. **No sube los PDF**: en la demo, los documentos los sube una persona por la web.
- **`--subir-como-sistema`** lo usa `make evals`: sube los PDF con `subido_por = 'sistema'`. Si el PDF
  ya está subido y es idéntico, no lo vuelve a subir; si se regeneró con otro contenido, lo sustituye,
  para que la evaluación lea siempre el texto actual.

## Bases auxiliares: test y evaluación

| Base | Para qué | Cómo existe |
| --- | --- | --- |
| `expedientes` | La de la demo. | La crea Docker (`POSTGRES_DB`). |
| `expedientes_test` | Los tests de `backend/tests/`. | La crea [00_bases.sql](../backend/sql/init/00_bases.sql), montado en `docker-entrypoint-initdb.d`. Solo se ejecuta **al crear el volumen por primera vez**. En CI se crea como la base principal del servicio de Postgres. |
| `expedientes_eval` | `make evals`. | Nada en el repositorio la crea (tampoco el script de inicio): hay que tenerla creada antes de evaluar (véase [evaluaciones/README.md](../evaluaciones/README.md)). |

Los tests aplican el esquema una vez por sesión y vacían las tablas antes de cada test con
`TRUNCATE ... CASCADE`, incluida `app.auditoria` (no admite `DELETE`; véase más arriba). Los tests de
arranque crean una base nueva con nombre aleatorio y la borran al acabar, para probar el esquema sobre
una base vacía con los tres servicios arrancando a la vez. La evaluación usa su propia base para no
ensuciar la de la demo.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [001_esquema.sql](../backend/sql/001_esquema.sql) | Extensiones, esquemas, tablas, índices y disparador de la auditoría. |
| [00_bases.sql](../backend/sql/init/00_bases.sql) | Creación de `expedientes_test` al inicializar el volumen. |
| [db.py](../backend/src/expedientes/db.py) | Pools, `aplicar_esquema`, `cerrojo_de_arranque`, `preparar_esquema`. |
| [arranque.py](../backend/src/expedientes/arranque.py) | `preparar_persistencia` (cerrojo, esquema y checkpointer) y `construir_servicios`. |
| [worker.py](../backend/src/expedientes/worker.py) | Toma de trabajos con `SKIP LOCKED`, recuperación y marcado de errores. |
| [registro.py](../backend/src/expedientes/registro.py) | `RegistroPostgres`: inserción de auditoría y actualización de hilos. |
| [app.py](../backend/src/expedientes/api/app.py) | Creación del hilo y del trabajo, reserva y liberación de decisiones, consultas a `app.*`. |
| [repositorio.py](../backend/src/expedientes/gestor/repositorio.py) | Acceso a `gestor.*`: búsqueda de candidatos, archivado idempotente, inserción de expedientes. |
| [embeddings.py](../backend/src/expedientes/embeddings.py) | Embeddings con Ollama o Azure OpenAI y prefijos. |
| [ia_azure.py](../backend/src/expedientes/ia_azure.py) | Credenciales de Entra para Azure OpenAI y comprobación de configuración. |
| [grafo.py](../backend/src/expedientes/agente/grafo.py) | Checkpointer (`preparar_checkpointer`, `abrir_checkpointer`) y estado del grafo. |
| [generar.py](../backend/datos/generar.py) | Generación de PDF, expedientes y casos; carga en la base. |
| [docker-compose.yml](../docker-compose.yml) | Imagen de Postgres con pgvector y montaje del script de inicio. |
| [test_arranque.py](../backend/tests/test_arranque.py), [test_worker.py](../backend/tests/test_worker.py), [test_repositorio.py](../backend/tests/gestor/test_repositorio.py), [test_embeddings.py](../backend/tests/test_embeddings.py) | Tests de arranque concurrente, cola, repositorio y embeddings. |

<!-- navegacion -->

---

[← 8. Seguridad](08-seguridad.md) · [Índice](README.md) · [10. API REST →](10-api-rest.md)

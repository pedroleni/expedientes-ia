# 2. Arquitectura

Este apartado presenta las piezas del sistema, qué hace cada una, cómo se hablan y con qué identidad.
También explica dónde está el MCP y qué papel tiene, dónde se ejecuta el grafo, cómo se reparte la base
de datos, en qué se diferencian el entorno local y el de Azure, y cómo está organizado el repositorio.
Cada pieza tiene después su apartado propio.

## Vista general

Las piezas y por dónde pasan los datos:

```mermaid
flowchart TB
    persona(["Persona<br/>Ana o Luis"])
    web["Web<br/>React + MSAL"]
    api["API<br/>FastAPI<br/>con cliente MCP"]
    worker["Worker<br/>grafo de LangGraph<br/>con cliente MCP"]

    subgraph gestor["Gestor documental, puerto 8001"]
        bandeja["Bandeja REST<br/>POST /bandeja"]
        mcp["Servidor MCP<br/>ruta /mcp<br/>4 herramientas"]
    end

    db[("PostgreSQL 17 + pgvector")]
    llm["Modelo de lenguaje<br/>y embeddings"]

    persona --> web
    web -->|"HTTPS"| api
    api -->|"REST: sube el PDF"| bandeja
    api ==>|"MCP: lee, describe<br/>y archiva"| mcp
    worker ==>|"MCP: lee, busca<br/>y describe"| mcp
    api -->|"esquema app<br/>y checkpoints"| db
    worker -->|"cola, hilos<br/>y checkpoints"| db
    bandeja -->|"esquema gestor"| db
    mcp -->|"esquema gestor"| db
    worker -->|"propuesta"| llm
    mcp -->|"embedding<br/>de la consulta"| llm
```

Las flechas gruesas son llamadas MCP. El **servidor MCP** vive dentro del gestor documental, y los
**clientes MCP** están en la API y en el worker. Es la única puerta por la que el agente llega a los
documentos: nunca consulta las tablas del gestor. Qué herramienta se llama en cada momento, y quién
la llama, está en [Dónde está el MCP y qué hace](#dónde-está-el-mcp-y-qué-hace).

Y qué token pide cada una a Entra ID y con cuál llama a la siguiente:

```mermaid
sequenceDiagram
    participant W as Web
    participant E as Entra ID
    participant A as API
    participant K as Worker
    participant G as Gestor

    W->>E: 1 login con PKCE
    E-->>W: token de Ana, aud API, scp Expedientes.Usar
    W->>A: petición con el token de Ana
    A->>E: 2 On-Behalf-Of con el token de Ana
    E-->>A: token de Ana, aud gestor, scp Documentos.Gestionar
    A->>G: REST para subir el PDF, MCP para leer y archivar, con el OBO de Ana
    K->>E: 3 client credentials
    E-->>K: token del agente, aud gestor, rol Documentos.Leer
    K->>G: MCP para leer y buscar, con el token del agente
```

Hay cinco procesos. Los tres del backend (API, worker y gestor) salen de la **misma imagen de
Python**, cada uno con su orden de arranque, y comparten un único Postgres con esquemas separados.

## Las piezas

| Pieza | Arranque | Puerto | Responsabilidad | Identidad con la que actúa |
| --- | --- | --- | --- | --- |
| **Web** | Vite (`npm run dev`) en local; Static Web Apps en Azure | 5173 | Inicio de sesión, subida, bandeja, tarjeta de aprobación y «Mi token». | La de la persona (token delegado para la API). |
| **API** | `uvicorn expedientes.api.app:app` | 8000 (8010 en el host) | Valida el JWT, aplica roles y grupos, sube los PDF al gestor, crea el hilo y el trabajo, enseña la bandeja y la tarjeta, y reanuda el grafo cuando alguien decide. | La de la persona, mediante OBO, para todo lo que pide al gestor. |
| **Worker** | `python -m expedientes.worker` | Ninguno | Toma trabajos de la cola y ejecuta el grafo hasta la pausa humana. | Identidad de aplicación de solo lectura (`Documentos.Leer`). |
| **Gestor documental** | `uvicorn expedientes.gestor.app:app` | 8001 | Guarda documentos y expedientes, y los expone como herramientas MCP. Valida el token y los permisos por grupo en cada llamada. | Ninguna ante los demás servicios: es quien comprueba sus identidades. En Azure calcula los embeddings con la identidad gestionada. |
| **Gestor documental en TypeScript** (alternativa, en otro repositorio) | `make arrancar-ts`: sustituye al servicio `gestor` por `node dist/servidor.js`, con la imagen del repositorio hermano `expedientes-gestor-ts` | 8001 | El mismo contrato que el gestor de Python, con Express y el SDK de MCP para TypeScript. Ver [El gestor en TypeScript](17-gestor-en-typescript.md). | La misma que el gestor de Python. |
| **PostgreSQL** | `pgvector/pgvector:pg17` en local; Flexible Server en Azure | 5432 (5433 en el host) | Datos del gestor, cola, hilos, auditoría y checkpoints del grafo. | — |

El **modelo de lenguaje** y los **embeddings** son externos: Ollama en el host en local, y Azure OpenAI
con identidad gestionada en Azure. El worker solo llama al modelo de chat; el gestor solo calcula el
embedding de la consulta cuando busca expedientes. Los embeddings de los expedientes se calculan al
cargar los datos de demostración.

## Cómo se comunican

| Origen → destino | Protocolo | Autenticación | Para qué |
| --- | --- | --- | --- |
| Web → Entra ID | OAuth 2.0, código de autorización con PKCE | Cuenta de la persona (con MFA si la política del tenant lo exige) | Obtener un token con el ámbito `Expedientes.Usar` de la API. |
| Web → API | HTTPS, JSON (y multipart para subir) | `Authorization: Bearer` con el token de la persona | Todas las pantallas. |
| API → Entra ID | MSAL, On-Behalf-Of | Secreto de la API más el token de la persona | Cambiar el token de la persona por uno para el gestor (`Documentos.Gestionar`). |
| API → gestor | REST (`POST /bandeja`) y MCP | Token OBO de la persona | Subir el PDF; leer el documento y describir candidatos para la tarjeta; archivar al reanudar. |
| Worker → Entra ID | MSAL, client credentials | Secreto de la API | Token de aplicación para el gestor, con el rol `Documentos.Leer`. |
| Worker → gestor | MCP (Streamable HTTP en `/mcp`) | Token del agente | Leer el documento, buscar candidatos y describirlos. |
| API, worker → Postgres | psycopg 3 con pool | Usuario de la base | Cola, hilos, auditoría y checkpoints. |
| Gestor → Postgres | psycopg 3 con pool | Usuario de la base | Esquema `gestor`. |

No hay ninguna cola externa ni mensajería: **la cola es una tabla de Postgres** (`app.trabajos`) que
el worker consulta cada segundo cuando está vacía, y que reserva con `FOR UPDATE SKIP LOCKED`. Para el
volumen de un despacho basta, y evita añadir otra pieza que desplegar y vigilar.

La web tampoco recibe notificaciones: la bandeja se refresca cada 5 segundos y la tarjeta de un
documento que se está procesando, cada 2.

## Dónde está el MCP y qué hace

**MCP** (Model Context Protocol) es un protocolo estándar para que un agente use las operaciones de otro
sistema como herramientas. El servidor publica una lista de herramientas, cada una con su nombre y el
esquema de sus argumentos y de su respuesta, y el cliente las llama por HTTP. Aquí hay **un servidor y
dos clientes**:

| Pieza MCP | Dónde está | Qué hace |
| --- | --- | --- |
| **Servidor MCP** | Dentro del gestor documental, en la ruta `/mcp` ([`gestor/servidor_mcp.py`](../backend/src/expedientes/gestor/servidor_mcp.py)). | Publica cuatro herramientas: `leer_documento`, `buscar_expedientes`, `describir_expedientes` y `archivar_documento`. En cada llamada valida el token, averigua quién llama y aplica los permisos por grupo antes de tocar la base. |
| **Cliente MCP del worker** | Dentro del worker, al servicio de los nodos del grafo ([`agente/cliente_gestor.py`](../backend/src/expedientes/agente/cliente_gestor.py)). | Lee el documento, busca candidatos y los describe, siempre con el token del agente, que es de solo lectura. |
| **Cliente MCP de la API** | Dentro de la API. Es la misma clase, `ClienteGestorMCP`. | Lee el documento y describe los candidatos para enseñar la tarjeta, y archiva cuando alguien decide, siempre con el OBO de esa persona. |

```mermaid
flowchart LR
    subgraph worker["Worker"]
        nodos["Nodos del grafo<br/>leer, buscar,<br/>proponer y validar"]
        cw["Cliente MCP"]
        nodos --> cw
    end

    subgraph api["API"]
        rutas["Tarjeta del documento<br/>y nodo archivar_con_obo"]
        ca["Cliente MCP"]
        rutas --> ca
    end

    subgraph gestor["Gestor documental"]
        srv{"Servidor MCP /mcp<br/>valida el token<br/>y decide quién llama"}
        h1["leer_documento"]
        h2["buscar_expedientes"]
        h3["describir_expedientes"]
        h4["archivar_documento"]
    end

    pg[("Postgres<br/>esquema gestor")]

    cw ==>|"token del agente<br/>Documentos.Leer"| srv
    ca ==>|"OBO de la persona<br/>Documentos.Gestionar"| srv
    srv -->|"agente o persona"| h1
    srv -->|"solo el agente"| h2
    srv -->|"agente o persona"| h3
    srv -->|"solo una persona"| h4
    h1 --> pg
    h2 --> pg
    h3 --> pg
    h4 --> pg
```

Cuándo se llama a cada herramienta:

| Momento | Proceso | Herramientas MCP | Con qué token |
| --- | --- | --- | --- |
| Nodo `leer_documento` | Worker | `leer_documento` | El del agente |
| Nodo `buscar_candidatos` | Worker | `leer_documento` y `buscar_expedientes` | El del agente |
| Nodos `proponer` y `validar` | Worker | `leer_documento` y `describir_expedientes` | El del agente |
| Abrir la tarjeta de un documento | API | `leer_documento` y `describir_expedientes` | El OBO de quien la abre |
| Nodo `archivar_con_obo`, al aprobar o corregir | API | `archivar_documento` | El OBO de quien decide |

Varios nodos vuelven a pedir el documento porque el estado del grafo no guarda su texto: cada nodo lo
lee del gestor cuando lo necesita. Subir el PDF no pasa por MCP: la API lo envía a la bandeja REST
(`POST /bandeja`).

> [!IMPORTANT]
> **El modelo de lenguaje no llama a MCP.** Las herramientas las llama el código de los nodos del grafo,
> siempre en el mismo orden. El modelo solo recibe el texto, con los NIF enmascarados, y los candidatos
> que ya trajo MCP, y devuelve una propuesta en JSON. Por eso una instrucción oculta en un PDF no puede
> hacer que el agente archive: el modelo no tiene herramientas, y el token del agente no permite
> `archivar_documento`.

Así es una llamada, por ejemplo la búsqueda de candidatos:

```mermaid
sequenceDiagram
    participant N as Nodo buscar_candidatos
    participant C as Cliente MCP
    participant S as Servidor MCP del gestor
    participant DB as Postgres

    N->>C: buscar_expedientes con el token del agente
    C->>S: abre una conexión a /mcp con Authorization Bearer
    S->>S: VerificadorEntra valida el token, si no vale responde 401
    S->>S: ¿quién llama? aplicación con Documentos.Leer, es el agente
    S->>DB: busca solo en los grupos guardados con el documento
    DB-->>S: hasta 5 candidatos
    S-->>C: resultado estructurado, o permiso_denegado sin datos
    C-->>N: lista de candidatos, o PermisoDenegado
    Note over C,S: el cliente cierra la conexión, y el token<br/>solo ha vivido en su cabecera
```

Se usa MCP, y no SQL ni una API REST a medida, porque el gestor hace de sistema externo: el agente no ve
sus tablas, solo herramientas descritas que cualquier cliente MCP entiende, y los permisos los aplica el
gestor, no el agente (ADR [0004](adr/0004-mcp-con-permisos-en-el-gestor.md)). Los argumentos, permisos y
errores de cada herramienta están en [El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md).

## Dónde se ejecuta el grafo

El grafo de LangGraph se ejecuta en **dos procesos distintos**, según el momento. Los dos comparten el
mismo checkpointer en Postgres, y el `thread_id` del grafo es el id del documento.

```mermaid
sequenceDiagram
    participant W as Worker
    participant DB as Postgres
    participant API as API
    participant G as Gestor

    W->>DB: toma el trabajo de la cola
    W->>G: MCP leer_documento, buscar_expedientes y describir_expedientes, con el token del agente
    Note over W: leer_documento, buscar_candidatos,<br/>proponer, validar, preparar_revision
    W->>DB: checkpoint y hilo en pendiente_revision
    Note over W,DB: revision_humana llama a interrupt()<br/>y el worker queda libre
    API->>DB: reserva el hilo con un UPDATE atómico
    API->>API: reanuda con Command(resume) y el OBO en el contexto
    API->>G: si aprueba o corrige, MCP archivar_documento con el OBO de quien decide
    API->>DB: checkpoint final, hilo cerrado y auditoría
```

- **El worker** ejecuta desde el principio hasta `revision_humana`, donde `interrupt()` detiene el
  grafo. El estado queda en Postgres y el worker pasa al siguiente trabajo.
- **La API** reanuda el grafo dentro de la petición `POST /hilos/{documento_id}/decision`. Así el token
  OBO de quien decide nunca sale de esa petición: viaja en el contexto de ejecución, que LangGraph no
  guarda (ver [ADR 0002](adr/0002-token-fuera-del-checkpoint.md)).

El detalle está en [El agente](04-agente-langgraph.md) y en
[Funcionamiento paso a paso](03-funcionamiento-paso-a-paso.md).

## Los datos

Un solo Postgres con tres zonas:

| Zona | Dueño | Qué guarda |
| --- | --- | --- |
| Esquema `gestor` | Gestor documental | Expedientes (con el embedding de su resumen) y documentos: el PDF, su texto, los NIF y números de procedimiento extraídos, los grupos que pueden verlo y, una vez archivado, en qué expediente, quién lo archivó y cuándo. |
| Esquema `app` | API y worker | La cola (`trabajos`), el estado de cada documento para la bandeja (`hilos`) y la auditoría de pasos y decisiones (`auditoria`), que no admite `UPDATE` ni `DELETE`. |
| Tablas del checkpointer | LangGraph (API y worker) | El estado del grafo de cada documento en cada paso. |

```mermaid
flowchart LR
    api["API"]
    worker["Worker"]
    gestor["Gestor"]

    subgraph pg["PostgreSQL"]
        esquema_gestor[("gestor.expedientes<br/>gestor.documentos")]
        esquema_app[("app.trabajos<br/>app.hilos<br/>app.auditoria")]
        checkpoints[("checkpoints<br/>de LangGraph")]
    end

    gestor --> esquema_gestor
    api --> esquema_app
    worker --> esquema_app
    api --> checkpoints
    worker --> checkpoints
    api -.->|"solo por MCP o REST"| gestor
    worker -.->|"solo por MCP"| gestor
```

Separar los esquemas imita la frontera real: el gestor sería otro sistema con su propia base, y el
agente nunca ve sus tablas, solo sus herramientas MCP. Detalle en
[Datos y persistencia](09-datos-y-persistencia.md).

## Local y Azure

El código es el mismo; cambian la plataforma y el proveedor de IA, que se elige con `PROVEEDOR_IA`.

| | Local | Azure |
| --- | --- | --- |
| Orquestación | Docker Compose | Container Apps (un entorno, tres apps con la misma imagen) |
| Web | Servidor de desarrollo de Vite | Static Web Apps |
| Base de datos | Contenedor `pgvector/pgvector:pg17` | PostgreSQL Flexible Server 17 con `vector` |
| Modelo y embeddings | Ollama en el host: `qwen2.5:7b` y `nomic-embed-text` | Azure OpenAI: `gpt-4.1-mini` y `text-embedding-3-small` (768 dimensiones) |
| Credenciales de IA | Ninguna | Identidad gestionada; el servicio no arranca si encuentra una clave de API |
| Secretos | `.env` no versionado | Key Vault, leído con la identidad gestionada |
| Red | Puertos publicados solo en `127.0.0.1` | API con entrada externa HTTPS; gestor solo interno; worker sin entrada |
| Identidad de usuarios | El mismo tenant de Entra ID | El mismo tenant de Entra ID |

```mermaid
flowchart TB
    subgraph local["En el host: Docker Compose, solo en 127.0.0.1"]
        l_web["web :5173<br/>Vite"]
        l_api["api :8010"]
        l_gestor["gestor :8001"]
        l_worker["worker"]
        l_pg[("postgres :5433")]
        l_ollama["Ollama en el host :11434<br/>qwen2.5:7b y nomic-embed-text"]
        l_web --> l_api
        l_api -->|"MCP y REST"| l_gestor
        l_worker -->|"MCP"| l_gestor
        l_api --> l_pg
        l_worker --> l_pg
        l_gestor --> l_pg
        l_worker --> l_ollama
        l_gestor --> l_ollama
    end

    subgraph azure["En Azure: grupo de recursos rg-expedientes-demo"]
        a_web["Static Web Apps"]
        a_api["ca-api<br/>entrada externa HTTPS"]
        a_gestor["ca-gestor<br/>solo entrada interna"]
        a_worker["ca-worker<br/>sin entrada"]
        a_pg[("PostgreSQL<br/>Flexible Server")]
        a_oai["Azure OpenAI<br/>sin claves"]
        a_kv["Key Vault"]
        a_id["Identidad gestionada"]
        a_web --> a_api
        a_api -->|"MCP y REST"| a_gestor
        a_worker -->|"MCP"| a_gestor
        a_api --> a_pg
        a_worker --> a_pg
        a_gestor --> a_pg
        a_worker --> a_oai
        a_gestor --> a_oai
        a_id -.->|"lee secretos"| a_kv
        a_id -.->|"llama sin clave"| a_oai
    end
```

Detalle en [Desarrollo en local](12-desarrollo-local.md) y [Despliegue en Azure](13-despliegue-en-azure.md).

## Configuración

Todos los servicios leen su configuración de variables de entorno con `pydantic-settings` (la clase
`Ajustes` de [`config.py`](../backend/src/expedientes/config.py)). En local salen del `.env`; en Azure,
de la configuración de cada Container App, con los secretos como referencias a Key Vault. No hay
ficheros de configuración distintos por entorno.

## Decisiones que dan forma a la arquitectura

| ADR | Decisión |
| --- | --- |
| [0001](adr/0001-identidades-separadas-y-obo.md) | El agente lee con una identidad de aplicación de solo lectura; archivar exige el token OBO de una persona. |
| [0002](adr/0002-token-fuera-del-checkpoint.md) | El token OBO viaja en el contexto de ejecución, nunca en el estado ni en los checkpoints. |
| [0003](adr/0003-langgraph-con-checkpointer-postgres.md) | LangGraph con checkpointer de Postgres para la pausa humana, en vez de una máquina de estados hecha a mano. |
| [0004](adr/0004-mcp-con-permisos-en-el-gestor.md) | El gestor expone MCP y aplica él los permisos; no se fía de quien lo llama. |
| [0005](adr/0005-proveedor-de-ia-intercambiable.md) | Proveedor de IA intercambiable: Ollama en local y Azure OpenAI con identidad gestionada, sin claves. |
| [0006](adr/0006-gestor-en-typescript.md) | El gestor documental también existe en TypeScript, con el mismo contrato MCP; el agente no nota la diferencia. |
| [0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md) | Un LLM como juez de los motivos, que solo bloquea si está calibrado con etiquetas humanas; lo determinista bloquea siempre. |

## Estructura del repositorio

```text
expedientes-ia/
├── backend/
│   ├── src/expedientes/
│   │   ├── api/            API (FastAPI): rutas y esquemas
│   │   ├── agente/         grafo, modelos, proponedor, validación, extractores y cliente MCP
│   │   ├── gestor/         gestor documental: servidor MCP, bandeja REST y repositorio
│   │   ├── identidad/      validación de tokens de Entra y tokens de aplicación y OBO
│   │   ├── worker.py       bucle de la cola
│   │   ├── db.py           pools, esquema y cerrojo de arranque
│   │   ├── config.py       ajustes desde variables de entorno
│   │   ├── embeddings.py   embeddings con Ollama o Azure OpenAI
│   │   └── ia_azure.py     credencial de identidad gestionada para Azure OpenAI
│   ├── sql/                esquema de la base y bases auxiliares
│   ├── datos/              expedientes y PDF ficticios, generador y conjunto de evaluación
│   ├── tests/              pytest
│   ├── pruebas_interop/    prueba del cliente MCP contra el gestor TS y generador de su paridad
│   ├── evaluar.py          evaluación del agente
│   └── Dockerfile          una imagen para API, worker y gestor
├── frontend/               React + Vite + MSAL
├── infra/                  Bicep del despliegue en Azure
├── scripts/                Entra ID, Azure y puerta de calidad
├── evaluaciones/           último resultado de la evaluación
├── docs/                   esta documentación, los ADR y las normas de clean code
├── .github/workflows/      CI y comprobación de la revisión de clean code
├── .claude/agents/         agente de revisión de clean code
├── docker-compose.yml
├── docker-compose.ts.yml   sustituye el gestor por el de TypeScript (repositorio hermano)
└── Makefile
```

El gestor documental en TypeScript no está en este árbol: es otro sistema, en otro lenguaje, y vive en su
propio repositorio, `expedientes-gestor-ts`, en la carpeta hermana de esta (ver
[El gestor en TypeScript](17-gestor-en-typescript.md)).

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`docker-compose.yml`](../docker-compose.yml) | Los servicios en local y sus puertos. |
| [`backend/Dockerfile`](../backend/Dockerfile) | La imagen común de API, worker y gestor. |
| [`api/app.py`](../backend/src/expedientes/api/app.py) | Rutas de la API, reserva de hilos y reanudación del grafo. |
| [`worker.py`](../backend/src/expedientes/worker.py) | El bucle que toma trabajos de la cola. |
| [`agente/grafo.py`](../backend/src/expedientes/agente/grafo.py) | El grafo, `reanudar()` y el checkpointer. |
| [`gestor/app.py`](../backend/src/expedientes/gestor/app.py) | La aplicación del gestor: bandeja REST y montaje del servidor MCP. |
| [`config.py`](../backend/src/expedientes/config.py) | Todas las variables de configuración. |
| [`infra/main.bicep`](../infra/main.bicep) | Los recursos de Azure. |

<!-- navegacion -->

---

[← 1. Visión general](01-vision-general.md) · [Índice](README.md) · [3. Funcionamiento paso a paso →](03-funcionamiento-paso-a-paso.md)

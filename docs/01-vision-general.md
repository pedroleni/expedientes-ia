# 1. Visión general

Este apartado cuenta qué es `expedientes-ia`, qué problema resuelve y cuál es su idea central: la IA
propone, el código valida y una persona decide. También resume qué se ve desde fuera, qué queda fuera
del alcance y con qué tecnologías está hecho. El resto de la documentación entra en cada pieza.

## Qué es

`expedientes-ia` es un sistema de **archivo asistido de documentos jurídicos**. A un despacho llegan
escritos, resoluciones, contratos y requerimientos, y cada uno tiene que acabar en el expediente
correcto. El sistema lee el documento, busca los expedientes que encajan y propone dónde archivarlo,
con las frases del documento que lo justifican. Archivar, sin embargo, siempre lo decide una persona.

> [!IMPORTANT]
> Es un **laboratorio con datos ficticios**. Los expedientes, las partes, los NIF y los PDF de
> `backend/datos/` están inventados. No es un producto ni debe usarse con documentos reales.

## El problema

Clasificar a mano cientos de documentos es lento y repetitivo. Pero dejar que un modelo de lenguaje
los archive solo tiene dos riesgos serios:

- **Los errores tienen consecuencias.** Un escrito archivado en el expediente equivocado puede acabar
  delante de otro cliente o perderse para un plazo procesal. Un modelo de lenguaje se equivoca, y
  además lo hace con seguridad: en la evaluación de este proyecto, el modelo local propuso un
  expediente con un 95 % de confianza en cuatro documentos que no se podían dar por buenos, porque les
  faltaba el número de procedimiento o porque sus datos apuntaban a dos expedientes distintos (ver
  [Validación y evaluación](05-validacion-y-evaluacion.md)).
- **Los documentos son confidenciales.** Cada equipo del despacho solo puede ver lo suyo, y cualquier
  acción tiene que poder atribuirse a una persona concreta.

El sistema automatiza la parte tediosa (leer, buscar candidatos, proponer y justificar) y deja la
decisión, los permisos y la trazabilidad donde tienen que estar.

## La idea central: la IA propone, el código valida, una persona decide

| Actor | Qué hace | Qué **no** puede hacer |
| --- | --- | --- |
| **El agente** (LangGraph y un modelo de lenguaje) | Lee el documento, busca expedientes candidatos y propone uno, con su tipo, su confianza y citas literales. | Archivar. Su identidad en Entra ID solo tiene permiso de lectura. |
| **El código** (validación determinista) | Comprueba que el expediente está entre los candidatos, que el número de procedimiento y los NIF coinciden, que cada cita aparece literal en el texto y que no hay instrucciones ocultas. | Dar por buena una propuesta que no pasa todas las reglas: la manda a revisión con sus motivos. |
| **La persona** (con su cuenta de Entra ID) | Aprueba, corrige o rechaza desde una bandeja de revisión. Archiva con su propio token, mediante On-Behalf-Of. | Ver o decidir documentos de un equipo al que no pertenece. |

```mermaid
flowchart LR
    pdf["PDF subido"] --> agente["El agente propone<br/>expediente, tipo,<br/>confianza y citas"]
    agente --> codigo{"El código valida<br/>candidatos, procedimiento,<br/>NIF, citas, confianza<br/>e inyección"}
    codigo -->|"pasa todas las reglas"| bandeja["Bandeja de revisión"]
    codigo -->|"falla alguna"| motivos["Bandeja de revisión<br/>con los motivos"]
    bandeja --> pausa(("Pausa<br/>estado en Postgres"))
    motivos --> pausa
    pausa --> persona{"Decide una persona<br/>de ese equipo"}
    persona -->|"aprobar o corregir"| archivado["Archivado con el token<br/>OBO de esa persona"]
    persona -->|"rechazar"| cerrado["Cerrado sin archivar"]
    archivado --> auditoria[("Auditoría<br/>solo de inserción")]
    cerrado --> auditoria
```

Aunque todas las reglas pasen, el documento llega igualmente a la bandeja: hoy el código no archiva
nada por su cuenta. Validar sirve para que la persona sepa en qué fijarse.

Mientras la persona no contesta, el proceso del agente está **en pausa**. No hay ningún proceso
esperando en memoria: el estado del grafo está guardado en Postgres, así que la pausa sobrevive a
reinicios y puede durar horas o días. Cuando la persona decide, el grafo continúa justo donde se
quedó.

## Qué se ve desde fuera

Hay dos usuarios de prueba en Entra ID: **Ana**, del equipo Mercantil, y **Luis**, del equipo
Laboral.

1. Ana entra en la web con su cuenta de Microsoft (con MFA, si la política del tenant lo exige).
2. Sube un PDF. Unos segundos después, el documento aparece en su bandeja.
3. Abre la tarjeta del documento. Ve:
   - el expediente que propone la IA, el tipo de documento y la confianza;
   - las citas que lo justifican, resaltadas sobre el texto;
   - si va a revisión, los motivos («El número de procedimiento no coincide con el del expediente»,
     «Posible instrucción oculta en el documento»…);
   - una línea de tiempo con los pasos del agente.
4. **Aprueba** la propuesta, la **corrige** eligiendo otro expediente o la **rechaza**.
5. El documento se archiva a nombre de Ana y cada paso queda en una tabla de auditoría que no admite
   cambios ni borrados.

Luis, que es de otro equipo, no ve nada de esto: su bandeja está vacía y, si abre el enlace del
documento de Ana, recibe «Documento no encontrado», no «Prohibido». Así no sabe ni siquiera que el
documento existe.

```mermaid
flowchart LR
    subgraph mercantil["Equipo Mercantil"]
        ana(["Ana<br/>rol Abogado"])
    end
    subgraph laboral["Equipo Laboral"]
        luis(["Luis<br/>rol Abogado"])
    end
    doc["Documento subido por Ana<br/>grupos: Mercantil"]

    ana -->|"lo ve en su bandeja<br/>y puede decidir"| doc
    luis -.->|"bandeja vacía<br/>y 404 si abre el enlace"| doc
```

En la web hay además una pantalla, «Mi token», que enseña las claims del token de Entra ID con el que
la web llama a la API. Sirve para ver de dónde salen los permisos.

## Qué queda fuera del alcance

- **No archiva nada solo.** Todo pasa por una persona. El archivado automático de lo que el código
  valida es el siguiente paso natural, con una identidad aparte; el rol de Entra ID ya está definido,
  pero no se asigna a nadie (ver [Decisiones y limitaciones](16-decisiones-y-limitaciones.md)).
- **No hace OCR.** Solo lee PDF con texto.
- **El gestor documental es simulado.** En un despacho real sería un sistema existente. Aquí es un
  servicio propio con su base de datos, que expone sus operaciones como herramientas MCP.
- **No es multiinquilino ni está dimensionado para producción.** Hay un solo worker y una sola
  réplica de cada servicio.

## Qué piezas técnicas reúne

- Un **agente con pausa humana persistente**: un grafo de LangGraph que se detiene con `interrupt()`
  y se reanuda con `Command(resume=…)`, con el estado en Postgres.
- **Identidades separadas y On-Behalf-Of**: el agente lee con una identidad de aplicación de solo
  lectura, y la persona archiva con un token OBO que la representa.
- Un **servidor MCP** que es la única vía para leer y archivar los documentos y que valida el token y
  los permisos por grupo en cada llamada.
- **Validación determinista** de todo lo que dice el modelo, y una **evaluación** con métricas sobre
  un conjunto etiquetado. Un segundo modelo, el **LLM como juez**, puntúa además lo que las reglas no ven
  (si el motivo justifica la propuesta o nombra a personas); no decide por sí solo: lo hace una puerta
  determinista ([El LLM como juez](18-llm-como-juez.md)).
- **Dos entornos con el mismo código**: en local con Ollama y Docker Compose, y en Azure con Container
  Apps, Azure OpenAI e identidad gestionada, sin claves.
- **Calidad**: más de 280 tests de backend, tests de frontend, una puerta automática, CI en GitHub
  Actions, un agente de revisión de clean code en las PR y registros de decisiones de arquitectura
  (ADR).

## El stack

```mermaid
flowchart TB
    subgraph presentacion["Presentación"]
        react["React 19 + TypeScript + Vite"]
        msal["MSAL"]
        query["TanStack Query + Zod"]
    end
    subgraph servicios["Servicios (Python 3.12)"]
        fastapi["API FastAPI"]
        worker["Worker"]
        mcp["Gestor con servidor MCP"]
    end
    subgraph agente["Agente"]
        langgraph["LangGraph<br/>interrupt y checkpointer"]
        validacion["Validación determinista"]
    end
    subgraph ia["Modelos"]
        ollama["Ollama en local"]
        aoai["Azure OpenAI en Azure"]
    end
    subgraph datos["Datos"]
        pg[("PostgreSQL 17<br/>+ pgvector")]
    end
    subgraph identidad["Identidad"]
        entra["Entra ID<br/>PKCE, OBO, client credentials"]
    end

    presentacion --> servicios
    servicios --> agente
    agente --> ia
    servicios --> datos
    presentacion -.-> identidad
    servicios -.-> identidad
```

| Capa | Tecnología | Para qué |
| --- | --- | --- |
| Web | React 19, TypeScript, Vite | La aplicación de una sola página: subida, bandeja, tarjeta de aprobación y «Mi token». |
| Inicio de sesión | MSAL (`@azure/msal-browser`, `@azure/msal-react`) | Login con Entra ID mediante código de autorización con PKCE, sin secreto en el navegador. |
| Datos en la web | TanStack Query, Zod | Caché y refresco de las consultas; validación de cada respuesta de la API. |
| API | Python 3.12, FastAPI, Pydantic | Valida el JWT, aplica roles y grupos, encola el trabajo y reanuda las decisiones. |
| Agente | LangGraph 1.x, `langgraph-checkpoint-postgres` | El grafo, la pausa humana y el estado persistido. |
| Modelo de lenguaje | Ollama (`qwen2.5:7b`) en local; Azure OpenAI (`gpt-4.1-mini`) en Azure | Propone el expediente con salida estructurada (JSON Schema) y temperatura 0. |
| Embeddings | `nomic-embed-text` en local; `text-embedding-3-small` en Azure | Búsqueda semántica de expedientes, con vectores de 768 dimensiones. |
| Herramientas del agente | SDK de MCP para Python (Streamable HTTP) | El gestor documental expone leer, buscar, describir y archivar como herramientas. |
| Identidad | Microsoft Entra ID, MSAL para Python, PyJWT | Tokens, roles, grupos, client credentials y On-Behalf-Of. |
| Base de datos | PostgreSQL 17 con pgvector, psycopg 3 | Documentos, expedientes, cola, hilos, auditoría y checkpoints del grafo. |
| Local | Docker Compose | Postgres, gestor, API, worker y web, publicados solo en `127.0.0.1`. |
| Azure | Container Apps, PostgreSQL Flexible Server, Key Vault, Container Registry, Static Web Apps, Azure OpenAI, Bicep | El mismo sistema en la nube, con identidad gestionada y secretos en Key Vault. |
| Calidad | pytest, ruff, vitest, ESLint, `tsc`, GitHub Actions | Tests, estilo, tipos y CI. |

## Por dónde seguir

- Para ver las piezas y cómo se conectan: [Arquitectura](02-arquitectura.md).
- Para seguir un documento desde que se sube hasta que se archiva:
  [Funcionamiento paso a paso](03-funcionamiento-paso-a-paso.md).
- Para arrancarlo: [Desarrollo en local](12-desarrollo-local.md).

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`README.md`](../README.md) | Resumen del proyecto, el recorrido del token y cómo arrancarlo. |
| [`backend/src/expedientes/`](../backend/src/expedientes/) | Todo el backend: API, worker, agente, gestor e identidad. |
| [`frontend/src/`](../frontend/src/) | La web. |
| [`backend/datos/`](../backend/datos/) | Los expedientes y los PDF ficticios, y el conjunto de evaluación. |
| [`docs/adr/`](adr/) | Las decisiones de arquitectura. |

<!-- navegacion -->

---

[Índice](README.md) · [2. Arquitectura →](02-arquitectura.md)

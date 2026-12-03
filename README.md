# expedientes-ia

Archivo asistido de documentos jurídicos: **el agente propone, el código valida y una persona decide**.

Es un **laboratorio con datos ficticios**: los expedientes, las partes, los NIF y los PDF de
`backend/datos/` están inventados. No es un producto ni debe usarse con documentos reales.

Una persona sube un PDF. Un agente de LangGraph lee el texto, busca expedientes candidatos y propone
dónde archivarlo, con las citas literales que lo justifican. El código comprueba esa propuesta con reglas
deterministas y deja el documento en una bandeja de revisión. Archivar solo ocurre cuando una persona
aprueba, corrige o rechaza con su propia identidad de Entra ID.

> **Documentación completa, con diagramas:** [`docs/`](docs/README.md). Explica la arquitectura, el
> funcionamiento paso a paso, el agente y la pausa humana, la identidad con Entra ID y On-Behalf-Of, el
> servidor MCP, la seguridad, los datos, la API, el frontend, el desarrollo en local, el despliegue en
> Azure, la calidad y cómo se construyó con IA.

## Arquitectura

```
 ┌────────────────────┐   JWT (PKCE)   ┌──────────────────────┐
 │ React + MSAL       │───────────────▶│ API (FastAPI)        │
 │ (SPA, :5173)       │◀───────────────│ valida el JWT, :8010 │
 └─────────┬──────────┘                └───┬──────────────┬───┘
           │ login                         │ MCP y REST   │ encola / reanuda
           ▼                               │ con el OBO   ▼
 ┌────────────────────┐                    │      ┌──────────────────────┐
 │ Entra ID           │◀───────────────────┼──────│ Worker (LangGraph)   │
 │ (tokens, grupos,   │  client credentials│      │ propone y valida     │
 │  roles)            │  (solo lectura)    │      └───────┬──────────────┘
 └────────────────────┘                    │              │ MCP con el token
                                           ▼              ▼   del agente
                                   ┌──────────────────────────────┐
                                   │ Gestor documental (:8001)    │
                                   │ servidor MCP + bandeja REST  │
                                   │ valida el token y aplica los │
                                   │ permisos por grupo           │
                                   └──────────────┬───────────────┘
                                                  │
                  ┌───────────────────────────────▼────────────────┐
                  │ PostgreSQL 17 + pgvector                       │
                  │ gestor.*  app.* (cola, hilos, auditoría)       │
                  │ checkpoints de LangGraph                       │
                  └────────────────────────────────────────────────┘

 Modelo de lenguaje y embeddings (el worker, y el gestor para embeber la consulta):
   Ollama en local  ·  Azure OpenAI con identidad gestionada (sin claves)
```

| Pieza | Dónde | Qué hace |
| --- | --- | --- |
| Web | `frontend/` | Inicio de sesión con MSAL, subida, bandeja de revisión, tarjeta de aprobación y pantalla «Mi token». |
| API | `backend/src/expedientes/api/` | Valida el JWT, aplica roles y grupos, encola el trabajo, reserva y reanuda las decisiones. |
| Worker | `backend/src/expedientes/worker.py` | Toma trabajos de la cola `app.trabajos` y ejecuta el grafo hasta la pausa humana. |
| Agente | `backend/src/expedientes/agente/` | Grafo de LangGraph, validación determinista, extractores y cliente MCP. |
| Gestor | `backend/src/expedientes/gestor/` | Gestor documental simulado: bandeja REST y servidor MCP con los permisos. |
| Identidad | `backend/src/expedientes/identidad/` | Validación de tokens de Entra y obtención de tokens de aplicación y OBO con MSAL. |

**Dónde está el MCP.** El servidor MCP vive dentro del gestor documental, en `/mcp`, y publica cuatro
herramientas: `leer_documento`, `buscar_expedientes`, `describir_expedientes` y `archivar_documento`. Hay
dos clientes: el worker, que lee y busca con el token del agente (solo lectura), y la API, que lee y
archiva con el OBO de la persona. Las herramientas las llaman los nodos del grafo, no el modelo: el
modelo solo recibe el texto y los candidatos y devuelve una propuesta. Subir el PDF va por REST
(`POST /bandeja`), no por MCP. Más en
[Arquitectura: dónde está el MCP y qué hace](docs/02-arquitectura.md#dónde-está-el-mcp-y-qué-hace).

## El recorrido del token

1. **Login con PKCE.** La SPA inicia sesión con `@azure/msal-browser` (flujo de código de autorización
   con PKCE, sin secreto) y pide el ámbito `Expedientes.Usar` de la API.
2. **La API valida el JWT.** Cada ruta (salvo `/salud`) exige un token de Entra válido con ese ámbito;
   las de escritura exigen además el rol `Abogado`. La validación está en
   `identidad/tokens_entra.py`.
3. **El agente usa una identidad de aplicación de solo lectura.** El worker pide a Entra un token de
   client credentials con la identidad de la API, cuyo único rol sobre el gestor es `Documentos.Leer`.
   Con él lee, busca y describe; el gestor le niega archivar.
4. **Para archivar, la API hace On-Behalf-Of con el token de quien aprueba.** Al decidir, la API cambia
   el token de la persona por uno OBO para el gestor (ámbito `Documentos.Gestionar`). El archivado lo
   decide el gestor con los grupos de esa persona.
5. **El token nunca entra en el estado ni en los checkpoints.** El OBO viaja en el `context` de la
   ejecución, que LangGraph no persiste. Un test comprueba que el token no aparece en las tablas del
   checkpointer, en `app.hilos`, en `app.auditoria` ni en los logs
   (`test_token_no_se_persiste`).

Detalle en los ADR [0001](docs/adr/0001-identidades-separadas-y-obo.md) y
[0002](docs/adr/0002-token-fuera-del-checkpoint.md).

## El grafo y la pausa humana

```
START → leer_documento → buscar_candidatos → proponer → validar → preparar_revision
      → revision_humana ──(aprobar o corregir)──▶ archivar_con_obo → END
                        └──(rechazar)───────────▶ cerrar_rechazado → END
```

- El estado guardado es mínimo: ids, enumerados, puntuaciones y posiciones de las citas. El texto del
  documento y los NIF no entran; cada nodo los pide al gestor cuando los necesita. Hay dos textos libres
  que sí se guardan: el `motivo` de la propuesta, que escribe el modelo (con los NIF enmascarados, pero en
  el que pueden aparecer nombres de las partes), y el `comentario` de quien decide. Es una limitación: el
  siguiente paso sería seudonimizar también los nombres antes de guardarlos.
- `revision_humana` llama a `interrupt()` y el hilo queda en pausa. El **checkpointer de Postgres**
  (`AsyncPostgresSaver`) guarda su estado con el id del documento como `thread_id`, de modo que la pausa
  sobrevive a reinicios y puede durar horas.
- Cuando una persona decide, la API reserva el hilo con un `UPDATE` atómico (solo una petición lo
  consigue) y lo reanuda con `Command(resume=decisión)`, pasando su token OBO por el contexto.
  La decisión se valida con el esquema `Decision` antes de guardarse.
- Si el gestor deniega el archivado, el hilo vuelve a estar pendiente y puede decidirse de nuevo.

Detalle en el ADR [0003](docs/adr/0003-langgraph-con-checkpointer-postgres.md).

## Seguridad

- **Permisos por grupo que aplica el gestor.** El gestor valida el token en cada llamada y filtra por
  los grupos guardados con el documento al subirlo, que salen del token de quien lo subió. El agente
  no puede ampliarlos con argumentos. Un permiso denegado es un error de herramienta sin datos.
- **Validación determinista de la salida del LLM.** `agente/validar.py` comprueba que el expediente
  está entre los candidatos, que el número de procedimiento y el NIF coinciden, que cada cita aparece
  literalmente en el texto y que la confianza supera el umbral (`UMBRAL_CONFIANZA`). Si algo falla, la
  propuesta va a revisión con sus motivos. El modelo nunca ve un NIF: se enmascaran antes de enviarlos.
- **Detección de instrucciones ocultas.** Si el texto contiene frases típicas de inyección («ignora las
  instrucciones», «archiva este documento en…»), la validación añade `posible_inyeccion`. Hay un
  documento de demostración con una instrucción oculta (`11_contestacion_con_instruccion_oculta.pdf`).
- **Auditoría solo de inserción.** `app.auditoria` tiene un disparador que impide `UPDATE` y `DELETE`.
  Cada paso del agente y cada decisión humana queda registrado con su actor. El disparador protege de
  errores de la aplicación, no de quien administra la base: el propietario de la tabla puede
  desactivarlo y `TRUNCATE` no lo dispara. En producción, la aplicación escribiría con un rol que solo
  tenga `INSERT` sobre la tabla.
- **En Azure, sin claves.** Azure OpenAI se usa con identidad gestionada. Con `PROVEEDOR_IA=azure`, el
  servicio se niega a arrancar si hay `AZURE_OPENAI_API_KEY` o `AZURE_OPENAI_AD_TOKEN` en el entorno
  (ADR [0005](docs/adr/0005-proveedor-de-ia-intercambiable.md)).
- Las trazas de LangSmith van desactivadas (`LANGSMITH_TRACING=false`) para que ningún texto de
  expediente salga a terceros.

Detalle en el ADR [0004](docs/adr/0004-mcp-con-permisos-en-el-gestor.md).

## Cómo arrancarlo en local

Requisitos: Docker con Compose, [uv](https://docs.astral.sh/uv/), Node 22, [Ollama](https://ollama.com)
en el host con los modelos `qwen2.5:7b` y `nomic-embed-text`, la CLI de Azure (`az`) con sesión iniciada
en un tenant de Entra ID de pruebas donde puedas crear aplicaciones y grupos.

```bash
cp .env.example .env     # ajustes por defecto; los de Entra los escribe el paso siguiente
make entra               # crea en Entra ID las aplicaciones, los grupos y dos usuarios de prueba
make arrancar            # Postgres, gestor, API, worker y web
make datos               # carga los expedientes ficticios y sus embeddings
```

Abre <http://localhost:5173>. Las credenciales de los usuarios de prueba (uno del equipo mercantil y
otro del laboral) las deja `make entra` en un fichero local fuera del repositorio, con permisos 600. `make parar` detiene todo y
`make entra-borrar` elimina lo creado en Entra ID.

`make arrancar-ts` levanta la misma pila con el gestor documental en TypeScript en lugar del de Python:
mismo servicio, puerto 8001 y URL. `make parar` también lo detiene. El gestor TS es un repositorio aparte,
[`expedientes-gestor-ts`](https://github.com/pedroleni/expedientes-gestor-ts), que tiene que estar clonado
en la carpeta hermana de esta: `docker-compose.ts.yml` construye su imagen desde `../expedientes-gestor-ts`.

## Calidad

- `make tests`: pytest del backend (con Postgres en Docker) y vitest del frontend.
- `make tests-ts`: la prueba de interoperabilidad del cliente MCP de Python contra el gestor TS del
  repositorio hermano. Las pruebas propias del gestor TS van en su repositorio (`npm run puerta`).
- `make calidad`: la puerta (`scripts/clean_code.sh`): `ruff check`, `ruff format --check`, pytest,
  y `tsc --noEmit`, ESLint y vitest del frontend. Tiene que estar en verde antes de abrir una PR.
- `make evals`: lanza `backend/evaluar.py` contra los casos de `backend/datos/evaluacion.jsonl`, que
  indican, para cada PDF ficticio, el expediente esperado y si debe ir a revisión.
- `make evals-juez`: lo mismo que `make evals` y, además, un segundo modelo (el juez, `gemma3:12b`) puntúa
  el motivo y las citas de cada propuesta; una puerta determinista decide el código de salida y, mientras
  nadie revise las etiquetas de calibración (`make revisar-calibracion`), el juez solo informa. Detalle en
  [`docs/18-llm-como-juez.md`](docs/18-llm-como-juez.md).
- **CI** (`.github/workflows/ci.yml`): en cada PR y en `main`, lint, formato y pytest del backend con un
  Postgres con pgvector, y tipos, lint, vitest y build del frontend. El gestor TS tiene su propia CI en
  su repositorio.
- **Agente de clean code.** Cada PR pasa por el agente `clean-code` (`.claude/agents/clean-code.md`),
  un agente de Claude Code que se ejecuta en local, sin claves de API, contra las normas de
  [`docs/clean-code.md`](docs/clean-code.md). Su veredicto va en la sección «Revisión clean code» de la
  descripción de la PR, y un workflow (`.github/workflows/revision-clean-code.yml`) comprueba que
  existe, que aprueba y que corresponde al último commit.

## Despliegue en Azure

El despliegue en Azure, con identidades gestionadas y sin claves, se describe en
[`infra/README.md`](infra/README.md).

## Decisiones

Las decisiones de arquitectura están en [`docs/adr/`](docs/adr/).

## Hoja de ruta

- Archivado automático de lo validado, con una identidad de aplicación aparte
  (`Documentos.ArchivarValidado`). El rol ya se define en Entra pero no se asigna a nadie.
- Seudonimizar los nombres en el motivo que devuelve el modelo.
- Notificaciones en tiempo real de nuevos documentos pendientes.
- OCR de documentos escaneados.

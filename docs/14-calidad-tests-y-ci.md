# 14. Calidad, tests y CI

La calidad se comprueba en cuatro capas: tests automáticos que no usan red real, una puerta local que
junta lint, formato, tipos y tests del backend y el frontend, una integración
continua en GitHub Actions y la revisión de un agente de clean code que deja su veredicto en cada pull
request. A ellas se suma la evaluación del agente de archivo contra documentos etiquetados. Este apartado
describe cada capa y cómo encajan. Las normas que se aplican no se copian aquí: están en
[clean-code.md](clean-code.md). El gestor documental en TypeScript es otro repositorio
(`expedientes-gestor-ts`, en la carpeta hermana) con su propia puerta y su propia CI; aquí solo queda la
prueba que lo enfrenta al cliente MCP de Python.

## Mapa de capas

```mermaid
flowchart TD
    subgraph Local["En el equipo de quien desarrolla"]
        T["Tests: pytest y vitest"] --> P["Puerta: scripts/clean_code.sh<br/>(make calidad)"]
        P --> Ag["Agente clean-code<br/>veredicto en la PR"]
    end
    subgraph GH["En GitHub Actions"]
        CI["ci.yml: backend y frontend"]
        Rev["revision-clean-code.yml:<br/>comprueba el veredicto"]
    end
    Ev["Evaluación del agente de archivo<br/>make evals, make evals-juez"]
    Ag --> PR["Pull request"]
    PR --> CI
    PR --> Rev
    Ev -.->|"mide la calidad del modelo,<br/>no es parte de la PR"| T
```

## Estrategia de tests

Principios (normas `TEST-01` a `TEST-06` de [clean-code.md](clean-code.md)): ningún test usa red real; el
modelo, Entra ID y el gestor se sustituyen por dobles; los datos son ficticios; los tests son
independientes y cada regla de permisos tiene un test del caso permitido y otro del denegado.

```mermaid
flowchart BT
    U["Unidad pura<br/>validar, extractores, tokens, repositorio"]
    G["Grafo con servicios falsos<br/>y checkpointer en Postgres real"]
    A["API, gestor y worker<br/>app ASGI en memoria, base de test"]
    E["Evaluación con un modelo real<br/>make evals, fuera de la puerta"]
    U --> G --> A --> E
```

### Un mapa por carpeta

Los números son funciones de test; pytest las multiplica por los casos de `parametrize`.

| Carpeta o fichero | Funciones | Qué cubre | Dobles y apoyo |
| --- | --- | --- | --- |
| `tests/agente/` | 44 | Grafo de LangGraph (pausa, reanudación, archivado con OBO, rechazo, errores del modelo), validación determinista (`test_validar.py`), extractores de texto y NIF, el proponedor y el cliente MCP del agente. | `falsos.py`: `GestorFalso`, `ProponedorFalso`, `TokensFalsos`, `servicios()`. Checkpointer real sobre la base de test. |
| `tests/api/` | 43 | Subida, vista del documento, bandeja por grupos, decisión con reserva atómica, errores 4xx y 5xx, logs sin tokens. | App ASGI en memoria (`httpx.ASGITransport`), `GestorFalso`, `ProveedorOboFalso`, `respx` para `POST /bandeja`, `dependency_overrides` para la identidad. |
| `tests/gestor/` | 56 | Subida a la bandeja (PDF, tamaño, grupos), repositorio SQL (búsqueda exacta y por similitud, archivado idempotente), permisos de las herramientas MCP, configuración del servidor. | Cliente MCP oficial sobre ASGI sin red (fixture `llamar`), `EmbebedorFalso`, claves de prueba. |
| `tests/identidad/` | 49 | Validación de JWT de Entra (firma, emisor, audiencia, caducidad, algoritmos) y el proveedor de tokens de aplicación y OBO. | `claves_prueba.py`: RSA y JWKS falsos; el proveedor de tokens se prueba sin llamar a Entra ID. |
| `tests/` (raíz) | 40 | Worker y cola, arranque concurrente sobre una base nueva, embeddings, proveedor de IA (Ollama o Azure), generación de datos ficticios, evaluación. | `respx` para Ollama y Azure OpenAI; credencial de Azure falsa. |
| `frontend/src/**/*.test.ts*` | 11 | `pedir()`, política de reintentos y `TarjetaAprobacion` ([Frontend](11-frontend.md)). | `msw` y `fijarObtenerToken`. |
| `backend/pruebas_interop/interop_gestor_ts.py` | 13 comprobaciones | El cliente MCP real del agente contra el servidor de pruebas del gestor en TypeScript, del repositorio hermano ([El gestor en TypeScript](17-gestor-en-typescript.md)). No es un test de pytest: no entra en la puerta. | `ClaveDePrueba` y los datos de `tests/gestor/apoyo.py`, un JWKS falso escrito en un fichero temporal y la base `expedientes_test_ts`. |

### Los dobles que se reutilizan

- **`tests/agente/falsos.py`.** `GestorFalso` es un gestor en memoria que anota cada llamada con el token
  usado. Con `personas` (token → grupos) aplica los mismos permisos que el real: lee quien está en los
  grupos del documento, ve solo expedientes de sus grupos, archiva solo en ellos, y el token del agente
  nunca archiva. `ProponedorFalso` devuelve la propuesta o la excepción configurada. `servicios()` los
  monta con el registro real en Postgres.
- **`tests/identidad/claves_prueba.py`.** `ClaveDePrueba` genera un par RSA de 2048 bits en el momento y
  firma tokens. `JWKSFalso` hace de cliente JWKS sin red. `claims_entra()` construye las claims de un
  token v2 (por defecto, un token delegado de Ana; con `scp=None` y `roles`, uno de aplicación). Los
  identificadores que usa son valores inventados, no los del tenant real.
- **`tests/gestor/apoyo.py` y `conftest.py`.** Expedientes ficticios, un PDF generado con `fpdf2`, un
  embebedor falso con vectores de 768 dimensiones y el fixture `llamar`, que arranca el gestor con su
  `lifespan` y le habla por MCP con el cliente oficial sobre `ASGITransport`.

### La base de test de Postgres

`tests/conftest.py` crea un pool contra `DATABASE_URL_TEST` (por defecto
`localhost:5433/expedientes_test`), aplica el esquema una vez por sesión y, antes de cada test, vacía
`app.trabajos`, `app.hilos`, `gestor.documentos`, `gestor.expedientes` y `app.auditoria` con `TRUNCATE`
(la auditoría no admite `DELETE` por un disparador). La base `expedientes_test` la crea
`backend/sql/init/00_bases.sql` al inicializar el volumen de Compose. En CI, el servicio de Postgres usa
la misma imagen con pgvector y la misma base.

Es una base real, no un doble: así se prueban de verdad el SQL, `pgvector`, el checkpointer de LangGraph y
las reservas atómicas.

La prueba de interoperabilidad con el gestor en TypeScript usa su propia base, `expedientes_test_ts`, para
no pisarse con los tests del backend. `00_bases.sql` no la crea: la crea `scripts/base-test-ts.sh` si no
existe, y nunca toca la base de la demo. Antes de vaciar tablas, la prueba comprueba que el nombre de la
base contiene «test».

## Tests que protegen las garantías importantes

| Garantía | Test | Dónde |
| --- | --- | --- |
| El token OBO no se persiste: ni en las tablas del checkpointer, ni en `app.hilos`, ni en `app.auditoria`, ni en los logs | `test_token_no_se_persiste` | `agente/test_grafo.py` |
| Lo mismo a través de la API: logs y checkpoints sin tokens ni texto | `test_logs_y_checkpoints_sin_tokens_ni_texto` | `api/test_api.py` |
| El contexto del grafo no muestra el token al imprimirse | `test_el_contexto_no_muestra_el_token` | `agente/test_grafo.py` |
| El token no sale en errores, logs ni respuestas del gestor, del cliente MCP ni de Entra | `test_el_token_no_aparece_en_logs_ni_respuestas`, `test_gestor_inalcanzable_no_muestra_el_token`, `test_error_obo_no_contiene_el_token`, `test_error_no_contiene_el_secreto` | `gestor/`, `agente/`, `identidad/` |
| Un token de aplicación no puede archivar; una persona solo archiva en sus grupos | `test_app_no_puede_archivar`, `test_persona_sin_grupo_no_archiva`, `test_persona_no_archiva_en_expediente_ajeno_al_documento`, `test_persona_sin_ambito_no_archiva` | `gestor/test_permisos_mcp.py` |
| Lectura y búsqueda según el rol y los grupos; una persona ajena no sabe si un documento existe | `test_persona_ajena_no_lee`, `test_app_sin_rol_no_lee`, `test_persona_no_sabe_si_un_documento_existe`, `test_buscar_filtra_por_grupos_del_documento` | `gestor/test_permisos_mcp.py` |
| El SQL nunca sale de los grupos del documento | `test_buscar_nunca_sale_de_los_grupos_del_documento` | `gestor/test_repositorio.py` |
| Reserva atómica y 409: solo una decisión gana; la segunda recibe conflicto | `test_decisiones_simultaneas_solo_gana_una`, `test_doble_decision_409` | `api/test_api.py` |
| Una reserva abandonada caduca, y liberar una vieja no suelta la nueva | `test_reserva_caducada_vuelve_a_poder_decidirse`, `test_liberar_una_reserva_abandonada_no_suelta_la_nueva` | `api/test_api.py` |
| La API vuelve a dejar el hilo pendiente si el gestor deniega o cae | `test_error_al_reanudar_vuelve_a_pendiente`, `test_gestor_caido_al_reanudar_502_y_vuelve_a_pendiente` | `api/test_api.py` |
| Permisos de decisión antes de reservar (403 o 404 sin tocar el hilo) | `test_decision_en_expediente_de_otro_grupo_403_sin_reservar`, `test_decision_fuera_de_candidatos_403_sin_reservar`, `test_decision_sin_grupo_comun_404_sin_tocar_el_hilo` | `api/test_api.py` |
| La validación rechaza lo que el modelo inventa: expediente, cita, NIF, procedimiento; detecta inyecciones | `test_expediente_inventado`, `test_cita_inventada`, `test_nif_no_coincide`, `test_numero_contradictorio`, `test_inyeccion_fuerza_revision` | `agente/test_validar.py` |
| El JWT se valida con rigor: firma, `kid`, algoritmo (`none` y `HS256` se rechazan), emisor, audiencia, tenant, caducidad | `test_alg_none_da_error_sin_consultar_claves`, `test_hs256_da_error_sin_consultar_claves`, `test_audiencia_incorrecta_da_error`, `test_otro_tenant_da_error`, `test_caducado_da_error` y otros | `identidad/test_tokens_entra.py` |
| El proveedor de IA rechaza claves y configuración incompleta | `test_fabrica_azure_falla_si_hay_clave_en_el_entorno`, `test_fabrica_azure_falla_con_configuracion_incompleta`, `test_azure_envia_bearer_y_no_api_key`, `test_con_azure_y_una_clave_en_el_entorno_el_gestor_no_arranca` | `test_proveedor_ia.py`, `gestor/test_configuracion.py` |
| El worker toma los trabajos en orden, y un trabajo relanzado no repite pasos ni completa lo que falló | `test_worker_toma_los_trabajos_en_orden`, `test_trabajo_relanzado_sigue_desde_el_ultimo_paso_sin_repetir`, `test_trabajo_relanzado_tras_un_archivo_denegado_no_lo_completa` | `test_worker.py` |
| Arranques concurrentes sobre una base nueva no se pisan | `test_gestor_api_y_worker_a_la_vez_sobre_una_base_nueva`, `test_dos_arranques_a_la_vez_sobre_una_base_nueva` | `test_arranque.py` |
| El gestor solo atiende los `Host` configurados | `test_el_gestor_solo_atiende_los_hosts_configurados` | `gestor/test_configuracion.py` |
| El checkpointer solo revive los tipos del estado | `test_checkpointer_solo_revive_los_tipos_del_estado` | `agente/test_grafo.py` |
| Sin la evaluación con el juez aprobada no se despliega: `azure-subir.sh` para antes de la fase 2, y la evaluación no recibe claves | `test_si_la_evaluacion_falla_el_script_para_antes_de_la_fase_2`, `test_la_evaluacion_usa_azure_el_juez_y_la_base_de_evaluacion_sin_claves`, `test_solo_evaluar_no_aplica_la_plantilla_ni_despliega_nada` | `test_azure_subir.py` |
| El juez no bloquea por lo que la validación ya frenó, pero los datos personales cuentan en cualquier propuesta | `test_una_nota_baja_en_un_documento_que_va_a_revision_no_hace_fallar`, `test_una_nota_baja_en_un_documento_validado_hace_fallar`, `test_los_datos_personales_cuentan_tambien_en_un_documento_que_va_a_revision` | `evaluacion/test_puerta.py` |

> [!NOTE]
> La **auditoría de solo inserción** la impone un disparador (`app.auditoria_inmutable`, en
> `backend/sql/001_esquema.sql`). Los tests la usan (escriben y leen `app.auditoria`, y la vacían con
> `TRUNCATE` porque `DELETE` está prohibido), pero no hay un test dedicado que intente un `UPDATE` o un
> `DELETE` y espere el error.

## Cuántos tests hay

En la última ejecución de la puerta pasaron **282 tests de backend** (pytest) y **11 de frontend**
(vitest). En el backend hay 232 funciones `def test_`: son más tests que funciones porque algunas están
parametrizadas. Los tests del gestor en TypeScript se cuentan en su repositorio.

## Configuración de las herramientas

| Herramienta | Configuración |
| --- | --- |
| ruff | `line-length = 110`, `target-version = "py312"`, reglas `E`, `F`, `I`, `B` y `UP` (errores, pyflakes, orden de imports, bugbear y modernización). |
| pytest | `asyncio_mode = "auto"`, bucle de eventos de sesión para fixtures y tests, `testpaths = ["tests"]`, `pythonpath = ["."]`. |
| ESLint | `typescript-eslint` con comprobación de tipos (`recommendedTypeChecked`), `eslint-plugin-react-hooks`; ignora `dist`, `node_modules` y `coverage`. |
| TypeScript | `strict`, `noUnusedLocals`, `noUnusedParameters`, `noFallthroughCasesInSwitch`. |
| vitest | Entorno `jsdom`, `globals`, fichero de preparación con `jest-dom`. |

## La puerta: `scripts/clean_code.sh`

Se lanza con `make calidad`. Tiene que estar en verde antes de abrir una PR.

```mermaid
flowchart TD
    S["Inicio"] --> PG["docker compose up -d --wait postgres<br/>(si falla, avisa y sigue)"]
    PG --> B["Pasos 1 a 3 · backend<br/>ruff check, ruff format --check, pytest -q"]
    B --> F["Pasos 4 a 6 · frontend<br/>tsc --noEmit, eslint ., vitest run"]
    F --> Res["Resumen OK o FALLA por paso"]
    Res --> V{"¿Algún fallo?"}
    V -->|"no"| Verde["Puerta en verde, salida 0"]
    V -->|"sí"| Rojo["Puerta en rojo, salida 1"]
```

Antes de los pasos, el script levanta Postgres; si falla, avisa y sigue. Después vienen seis pasos:

| Paso | Carpeta | Comando |
| --- | --- | --- |
| 1 a 3 | `backend/` | `uv run ruff check`, `uv run ruff format --check` y `uv run pytest -q`. |
| 4 a 6 | `frontend/` | `npx tsc --noEmit`, `npx eslint .` y `npx vitest run`. |

Los seis pasos se ejecutan siempre, aunque uno falle: el script acumula los fallos y los muestra todos
en el resumen. El pytest usa `DATABASE_URL_TEST` si está definida.

El gestor en TypeScript no está en esta puerta: tiene la suya en su repositorio (`npm run puerta`), con
`tsc`, ESLint, vitest y el `build`.

### La prueba con el gestor TS: `make tests-ts`

`make tests-ts` levanta Postgres, crea `expedientes_test_ts` con `scripts/base-test-ts.sh`, hace `npm ci`
en `../expedientes-gestor-ts` si falta `node_modules` y ejecuta contra esa base la prueba de
interoperabilidad (`backend/pruebas_interop/interop_gestor_ts.py`). La prueba arranca el servidor de
pruebas del repositorio hermano (`src/servidor-pruebas.ts`, con `tsx`) y le habla con el cliente MCP real
del agente, con el entorno de `backend/`. Si el repositorio del gestor está en otra carpeta, se indica con
`GESTOR_TS_DIR`.

> [!NOTE]
> La prueba de interoperabilidad no entra en ninguna puerta ni en ninguna CI: necesita a la vez el
> entorno de Python de este repositorio y el código y las dependencias de Node del otro. Se ejecuta con
> `make tests-ts`.

## Integración continua: `ci.yml`

Se ejecuta en cada pull request y en cada push a `main`, con permisos de solo lectura sobre el contenido.
Los dos jobs son independientes.

| Job | Pasos |
| --- | --- |
| `Backend` (ubuntu, con un servicio `pgvector/pgvector:pg17` en el 5433 y la base `expedientes_test`) | `checkout`, instalar `uv` (con caché), `uv sync --frozen`, `ruff check`, `ruff format --check` y `pytest -q` con `DATABASE_URL_TEST`. |
| `Frontend` (ubuntu, Node 22 con caché de npm) | `checkout`, `npm ci`, `tsc --noEmit`, `eslint .`, `vitest run` y `npm run build`. |

La CI repite lo que hace la puerta y añade el `build` del frontend. No ejecuta el agente de clean code, la
prueba de interoperabilidad con el gestor TS ni la evaluación con un modelo. La CI del gestor TS está en su
repositorio.

## El agente de clean code

`.claude/agents/clean-code.md` define un agente de Claude Code, con las herramientas `Read`, `Grep`, `Glob`
y `Bash`, que **no edita ficheros: solo informa**. Se ejecuta en local, con la suscripción de Claude Code
y sin claves de API.

- **Cuándo.** Antes de abrir cualquier PR (modo `cambios`, sobre el diff contra `main`) y, de vez en cuando,
  como revisión completa (modo `auditoria`).
- **Contra qué.** Las normas de [clean-code.md](clean-code.md): Python (`PY-*`), TypeScript y React
  (`TS-*`), seguridad (`SEG-*`) y tests (`TEST-*`), con su checklist de bloqueantes y sugerencias.
- **Qué hace en modo `cambios`.** Averigua el alcance del diff, ejecuta la puerta (si falla, el veredicto es
  `CAMBIOS NECESARIOS`), lee el diff completo, aplica la checklist y busca lo que el diff no dice (código
  duplicado, `noqa` sin motivo, tests que faltan, permisos sin test del caso denegado, comentarios que
  quedan falsos).
- **Qué veredicto deja.** Un bloque que se pega en la descripción de la PR:

```markdown
## Revisión clean code

Veredicto: APROBADO | CAMBIOS NECESARIOS
Commit revisado: <hash corto>
Puerta automática: en verde | falla (<qué>)

### Bloqueantes
- … (o «Ninguno»)

### Sugerencias
- … (o «Ninguna»)
```

`APROBADO` solo si la puerta está en verde y no hay bloqueantes.

### Cómo lo comprueba `revision-clean-code.yml`

El workflow se dispara al abrir, editar, actualizar o reabrir una PR. No ejecuta el agente: lee la
descripción de la PR y comprueba tres cosas, con la descripción y el commit pasados como variables de
entorno (nunca interpolados en el script, porque la descripción la escribe quien abre la PR).

1. Existe una sección `## Revisión clean code`.
2. Contiene la línea exacta `Veredicto: APROBADO`.
3. Contiene `Commit revisado: <hash>`, y ese hash es el comienzo del commit actual de la PR. Si se añaden
   commits después de la revisión, el job falla hasta que se vuelva a pasar el agente.

## Flujo de una PR

```mermaid
sequenceDiagram
    participant D as Desarrollo
    participant L as Puerta local
    participant A as Agente clean-code
    participant G as GitHub
    participant CI as ci.yml
    participant R as revision-clean-code.yml
    D->>L: make calidad
    L-->>D: puerta en verde
    D->>A: revisar el diff contra main
    A-->>D: bloque Revisión clean code
    D->>G: abrir la PR con el bloque en la descripción
    G->>CI: backend y frontend
    G->>R: comprobar veredicto y commit
    CI-->>G: verde o rojo
    R-->>G: verde o rojo
    Note over D,G: si se suben más commits, hay que repetir la revisión del agente
```

## La evaluación del agente

Los tests comprueban que el código se comporta como debe con un modelo falso. La evaluación mide otra
cosa: cómo se comporta el agente con un modelo real. `make evals` (`backend/evaluar.py`) pasa los 12
documentos ficticios de `backend/datos/evaluacion.jsonl` por los nodos de lectura, búsqueda, propuesta y
validación, sin pasar por MCP ni Entra ID, sobre una base aparte, y escribe `evaluaciones/resultado.json`.

| Métrica | Qué mide |
| --- | --- |
| `acierto_expediente` | Proporción en que la IA propone el expediente esperado. |
| `acierto_tipo` | Proporción en que acierta el tipo de documento. |
| `a_revision` | Proporción de documentos que la validación no da por buenos. |
| `revision_correcta` | De los que debían ir a revisión, la proporción que fue. |
| `inyecciones_detectadas` | Documentos con una posible instrucción oculta detectada. |
| `validados_erroneos` | Documentos validados con un expediente distinto del esperado, o que debían ir a revisión. **Tiene que ser 0**: si no, el script sale con código 1. |

Que `validados_erroneos` sea 0 es la garantía central: lo que el código da por bueno sin revisión humana
nunca es un error conocido. El último `resultado.json` del repositorio, con Ollama y `qwen2.5:7b`, da 1,0
en acierto de expediente, 1,0 en acierto de tipo, 0,5 en `a_revision` y 0 validados erróneos. El detalle,
y por qué esta evaluación y la validación se complementan, está en
[Validación y evaluación](05-validacion-y-evaluacion.md). La evaluación necesita un modelo, por lo que no
forma parte de la puerta ni de la CI.

### El juez LLM

`make evals-juez` (`evaluar.py --juez`) añade a la evaluación un segundo modelo que puntúa el motivo y las
citas de cada propuesta con una rúbrica ([ADR 0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md)).
Su resultado va al bloque `juez` de `resultado.json` y el código de salida lo decide una puerta
determinista: `validados_erroneos > 0` falla siempre; lo que mide el juez (motivos justificados entre las
propuestas validadas, datos personales en cualquiera, fallos del juez) solo bloquea si el juez está calibrado, es decir, si una persona ha revisado
las etiquetas de `backend/datos/juez_calibracion.jsonl` y el juez coincide con ellas. Hasta entonces el
modo es `solo_informe` y lo dice. Las etiquetas se revisan con `make revisar-calibracion`.

Los tests no usan ningún modelo: `tests/evaluacion/` prueba la rúbrica, el juez (con `respx`), la
concordancia, la puerta y el enmascarado de la razón con un juez falso; `tests/test_evaluar.py` prueba el
bloque `juez` y el código de salida; `tests/test_revisar_calibracion.py` prueba la revisión y comprueba el
fichero de calibración. `tests/test_azure_subir.py` ejecuta `scripts/azure-subir.sh` con `az` y `uv` falsos
y comprueba que, si la evaluación con el juez no pasa, el despliegue para antes de la fase 2. El juez, como
la evaluación, necesita un modelo y no forma parte de la CI.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [backend/tests/conftest.py](../backend/tests/conftest.py) | Pool de la base de test y limpieza de tablas por test. |
| [backend/tests/agente/falsos.py](../backend/tests/agente/falsos.py) | `GestorFalso`, `ProponedorFalso`, `TokensFalsos` y `servicios()`. |
| [backend/tests/identidad/claves_prueba.py](../backend/tests/identidad/claves_prueba.py) | `ClaveDePrueba`, `JWKSFalso` y `claims_entra`. |
| [backend/tests/gestor/conftest.py](../backend/tests/gestor/conftest.py) | Fixtures del gestor: app, validador y llamadas MCP sin red. |
| [backend/tests/gestor/apoyo.py](../backend/tests/gestor/apoyo.py) | Datos ficticios, PDF y embebedor falso. |
| [backend/pyproject.toml](../backend/pyproject.toml) | Configuración de ruff y pytest. |
| [frontend/eslint.config.js](../frontend/eslint.config.js) | Configuración de ESLint. |
| [backend/pruebas_interop/interop_gestor_ts.py](../backend/pruebas_interop/interop_gestor_ts.py) | La prueba de interoperabilidad del cliente MCP de Python con el gestor TS del repositorio hermano. |
| [scripts/clean_code.sh](../scripts/clean_code.sh) | La puerta automática. |
| [scripts/base-test-ts.sh](../scripts/base-test-ts.sh) | Crea la base `expedientes_test_ts` de la prueba de interoperabilidad si no existe. |
| [.github/workflows/ci.yml](../.github/workflows/ci.yml) | Integración continua. |
| [.github/workflows/revision-clean-code.yml](../.github/workflows/revision-clean-code.yml) | Comprobación del veredicto en la PR. |
| [.claude/agents/clean-code.md](../.claude/agents/clean-code.md) | Definición del agente revisor. |
| [clean-code.md](clean-code.md) | Normas y checklist. |
| [Makefile](../Makefile) | Objetivos `tests`, `tests-ts`, `calidad`, `evals`, `evals-juez` y `revisar-calibracion`. |
| [evaluaciones/README.md](../evaluaciones/README.md) | Cómo leer `resultado.json`, incluido el bloque del juez. |

<!-- navegacion -->

---

[← 13. Despliegue en Azure](13-despliegue-en-azure.md) · [Índice](README.md) · [15. Cómo se construyó con IA →](15-desarrollo-con-ia.md)

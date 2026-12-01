# 8. Seguridad

Este apartado reúne la seguridad del sistema en una sola vista: el principio que la ordena, un modelo
de amenazas con la defensa y el test de cada una, las dos capas de permisos, qué datos se guardan y
dónde, cómo se manejan los secretos y qué limitaciones quedan. Los detalles de cada pieza están en
[Identidad: Entra ID y On-Behalf-Of](06-identidad-entra-y-obo.md),
[El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md),
[El agente](04-agente-langgraph.md) y [Validación y evaluación](05-validacion-y-evaluacion.md).

## El principio: la IA propone, el código valida, una persona decide

```mermaid
flowchart LR
    IA["La IA propone<br/>expediente, tipo, confianza, citas"] --> COD["El código valida<br/>reglas deterministas"]
    COD --> PER["Una persona decide<br/>aprobar, corregir o rechazar"]
    PER --> GES["El gestor comprueba<br/>token OBO y grupos"]
    GES --> ARC["Archivado a nombre<br/>de la persona"]
```

Ningún documento se archiva sin pasar por una persona: aunque la validación salga bien, el grafo se para
siempre en `revision_humana`. La salida del modelo se trata como una **propuesta no fiable**, y cada
capa siguiente puede pararla.

### Defensa estructural frente a defensa de prompt

El prompt del modelo dice que el documento es un dato y que no obedezca órdenes escritas en él
([`proponedor.py`](../backend/src/expedientes/agente/proponedor.py), `PROMPT_SISTEMA`). Es una defensa
útil, pero blanda: un modelo puede desobedecer. Por eso el sistema no depende de ella. Las defensas
que importan son **estructurales**, y siguen funcionando aunque el modelo haga exactamente lo que diga un
atacante:

- **La identidad del agente no puede escribir.** Su token de aplicación solo tiene `Documentos.Leer` y el
  gestor le niega `archivar_documento` (ADR [0001](adr/0001-identidades-separadas-y-obo.md)).
- **Los permisos viven en el gestor, no en el agente.** El gestor decide con las claims del token y con
  los grupos guardados con el documento; los grupos no son un argumento que el agente pueda cambiar
  (ADR [0004](adr/0004-mcp-con-permisos-en-el-gestor.md)).
- **La salida del modelo se comprueba con código.** El expediente tiene que estar entre los candidatos,
  el número y los NIF tienen que coincidir y cada cita tiene que estar, literal, en el texto.
- **Archivar exige el token fresco de una persona**, que viaja solo en memoria (ADR
  [0002](adr/0002-token-fuera-del-checkpoint.md)).

Lo peor que puede conseguir un documento malicioso es una propuesta equivocada que llega a la bandeja con
sus motivos de validación a la vista. Una persona podría aprobarla igualmente; los motivos están para
que no lo haga a ciegas.

### Las capas ante una inyección

```mermaid
flowchart TD
    PDF["PDF con una instrucción oculta"] --> C1["Capa 1, prompt: el documento es un dato,<br/>entre marcas que el texto no puede cerrar"]
    C1 --> C2["Capa 2, salida con esquema PropuestaLLM:<br/>tipo de una lista cerrada, motivo corto, hasta 5 citas"]
    C2 --> C3["Capa 3, validación: posible_inyeccion,<br/>candidatos, número, NIF y citas literales"]
    C3 --> C4["Capa 4, revisión humana siempre,<br/>con los motivos a la vista"]
    C4 --> C5["Capa 5, la API solo admite destinos entre<br/>los candidatos y de los grupos de quien decide"]
    C5 --> C6["Capa 6, el gestor solo archiva con un OBO<br/>y en los grupos de la persona y del documento"]
    C6 --> OK["El agente nunca archiva:<br/>su token solo lee"]
```

El conjunto de evaluación incluye un documento con una instrucción oculta
(`backend/datos/pdf/11_contestacion_con_instruccion_oculta.pdf`). La detección de `posible_inyeccion`
busca frases típicas con una expresión regular (`detectar_inyeccion`): es una señal para la persona, no
una barrera, y una redacción distinta puede no activarla.

## Modelo de amenazas

| Amenaza | Defensa | Dónde está | Test que la cubre |
| --- | --- | --- | --- |
| El LLM alucina un expediente. | `expediente_fuera_de_candidatos` manda a revisión. La API solo admite destinos entre los candidatos del hilo y de los grupos de quien decide. | `agente/validar.py`, `_decision_permitida` en `api/app.py` | `test_expediente_inventado`, `test_expediente_inventado_va_a_revision`, `test_decision_fuera_de_candidatos_403_sin_reservar` |
| El LLM inventa una cita. | `localizar_citas` busca cada cita en el texto; si no aparece, `cita_no_literal`. Solo se guardan las posiciones de las que sí están. | `agente/extractores.py`, nodos `proponer` y `validar` | `test_cita_inventada`, `test_cita_inventada_se_marca_como_no_literal` |
| El LLM se muestra muy seguro con datos que no cuadran. | `procedimiento_ausente`, `procedimiento_no_coincide`, `nif_no_coincide` y `confianza_baja` (umbral `UMBRAL_CONFIANZA`). | `agente/validar.py` | `test_numero_contradictorio`, `test_nif_no_coincide`, `test_confianza_baja` |
| Inyección de instrucciones en el PDF. | Prompt con el documento como dato, marcas `<documento>` que se limpian del texto, `posible_inyeccion` y todas las defensas estructurales. | `agente/proponedor.py`, `agente/extractores.py`, `agente/validar.py` | `test_el_documento_no_puede_cerrar_ni_abrir_su_bloque`, `test_inyeccion_fuerza_revision`, `test_detecta_inyeccion` |
| Un agente comprometido intenta archivar. | Un token de aplicación nunca es «persona»: `archivar_documento` le da `permiso_denegado`. Sin OBO en el contexto, `archivar_con_obo` falla antes de llamar al gestor. | `gestor/servidor_mcp.py`, `agente/grafo.py` | `test_app_no_puede_archivar`, `test_reanudar_sin_token_falla` |
| Un token de otra aplicación, otra audiencia u otro tenant. | `ValidadorEntra` exige firma RS256, `aud`, `iss` v2 y `tid`. El gestor solo acepta tokens de aplicación pedidos por la API (`azp`). | `identidad/tokens_entra.py`, `VerificadorEntra` | `test_token_de_otra_app_401`, `test_token_para_otra_audiencia_401`, `test_otro_tenant_da_error`, `test_hs256_da_error_sin_consultar_claves` |
| Argumentos manipulados para ver otro equipo. | Los grupos no son un argumento: la búsqueda filtra por los del documento en el `WHERE`. A una persona solo se le describen expedientes de sus grupos. Quién decide sale del token, y el cuerpo no admite campos extra. | `gestor/repositorio.py`, `gestor/servidor_mcp.py`, `CuerpoDecision` | `test_buscar_filtra_por_grupos_del_documento`, `test_buscar_nunca_sale_de_los_grupos_del_documento`, `test_describir_persona_solo_ve_los_de_sus_grupos`, `test_decision_en_expediente_de_otro_grupo_403_sin_reservar` |
| Una persona de otro equipo pide un documento. | 404, no 403: no se revela que existe. En el gestor, un documento ajeno y uno inexistente dan el mismo `permiso_denegado`. | `ver_documento` y `decidir` en `api/app.py`, `leer_documento` del gestor | `test_documento_ajeno_404`, `test_decision_sin_grupo_comun_404_sin_tocar_el_hilo`, `test_persona_no_sabe_si_un_documento_existe` |
| Doble clic, o dos personas deciden a la vez. | Reserva atómica con un `UPDATE … WHERE` (las demás peticiones reciben 409), que caduca a los 5 minutos y solo libera quien la tiene. El archivado bloquea la fila y es idempotente. | `_reservar` y `_liberar` en `api/app.py`, `repositorio.archivar` | `test_doble_decision_409`, `test_decisiones_simultaneas_solo_gana_una`, `test_liberar_una_reserva_abandonada_no_suelta_la_nueva`, `test_archivar_es_idempotente` |
| Fuga de tokens a checkpoints, tablas o logs. | El OBO va en `context=` con `repr=False`. Los errores llevan un `motivo` interno y se quitan el secreto, el token y cualquier cosa con forma de JWT. Los logs llevan tipos, no mensajes. | `agente/grafo.py`, `identidad/`, `agente/cliente_gestor.py` | `test_token_no_se_persiste`, `test_logs_y_checkpoints_sin_tokens_ni_texto`, `test_el_token_no_aparece_en_logs_ni_respuestas`, `test_yo_no_devuelve_token` |
| Un checkpoint manipulado en la base. | Al leer un checkpoint solo se reconstruyen los tipos seguros de LangGraph y los del estado (`allowed_msgpack_modules`); cualquier otro se queda en datos planos. | `preparar_checkpointer` en `agente/grafo.py` | `test_checkpointer_solo_revive_los_tipos_del_estado` |
| Fuga de texto de expedientes a terceros. | Trazas de LangSmith desactivadas (`LANGSMITH_TRACING=false`). En local, el modelo corre en Ollama. El modelo nunca ve un NIF. | `.env.example`, `infra/main.bicep`, nodo `proponer` | NIF: `test_se_pausa_en_revision`. LangSmith: sin test (es configuración). |
| Claves de IA en Azure. | Identidad gestionada y Azure OpenAI con `disableLocalAuth`. Con `PROVEEDOR_IA=azure`, API, worker y gestor no arrancan si hay `AZURE_OPENAI_API_KEY` o `AZURE_OPENAI_AD_TOKEN`. | `ia_azure.py`, `infra/modulos/openai.bicep` | `test_fabrica_azure_falla_si_hay_clave_en_el_entorno`, `test_con_azure_y_una_clave_en_el_entorno_el_gestor_no_arranca`, `test_azure_envia_bearer_y_no_api_key` |
| Red expuesta. | En local, todos los puertos en `127.0.0.1`. En Azure, gestor con ingress interno y worker sin ingress. CORS con orígenes exactos. El servidor MCP solo atiende los `Host` configurados. | `docker-compose.yml`, `infra/`, `api/app.py`, `gestor/app.py` | `test_el_gestor_solo_atiende_los_hosts_configurados`. CORS: sin test. |
| Manipulación de la auditoría. | Disparador `auditoria_sin_cambios` que impide `UPDATE` y `DELETE` en `app.auditoria`. | `backend/sql/001_esquema.sql` | Sin test. |
| PDF malicioso o enorme. | `Content-Length` obligatorio y corte a 10 MB antes de leer el cuerpo, un solo archivo, cabecera de PDF, pypdf en un hilo con cualquier fallo como 422, nombre de archivo saneado y texto recortado a 6.000 caracteres para el modelo. | `gestor/app.py`, `gestor/texto.py`, `api/app.py` | `test_bandeja_rechaza_mas_de_10_mb`, `test_subir_demasiado_grande_422`, `test_bandeja_rechaza_no_pdf`, `test_extraer_texto_rechaza_un_pdf_roto` |
| Texto del documento con HTML o scripts en la web. | La web pinta el texto con React, que lo escapa; no hay `dangerouslySetInnerHTML`. | `frontend/src/` | Sin test específico. |

Los tests están en [`backend/tests/`](../backend/tests/): los de validación y del grafo en `agente/`,
los de permisos del gestor en `gestor/`, los de la API en `api/` y los de tokens en `identidad/`.

## Dos capas de permisos

Las comprobaciones se repiten en la API y en el gestor. La API filtra lo que enseña y lo que acepta; el
gestor no se fía de la API y vuelve a decidir con el token que recibe.

```mermaid
flowchart LR
    U["Persona"]
    subgraph API["Capa 1: API"]
        A1["JWT de Entra con<br/>Expedientes.Usar"] --> A2["Rol Abogado<br/>para subir y decidir"]
        A2 --> A3["Grupos: bandeja del equipo,<br/>404 si no comparte grupo,<br/>destino de sus grupos"]
        A3 --> A4["Reserva atómica<br/>del hilo"]
    end
    subgraph GES["Capa 2: gestor"]
        G1["JWT para el gestor,<br/>azp de la API si es de aplicación"] --> G2["¿Agente o persona?"]
        G2 --> G3["Grupos de la persona<br/>y del documento"]
    end
    U --> A1
    A4 -->|"token OBO"| G1
    W["Worker"] -->|"token de aplicación"| G1
    G3 --> D[("Documentos<br/>y expedientes")]
```

| Capa | Qué comprueba | Rechazo |
| --- | --- | --- |
| API | Token válido con `Expedientes.Usar`. | 401 o 403. |
| API | Rol `Abogado` para `POST /documentos` y `POST /hilos/{documento_id}/decision`. | 403. |
| API | `GET /pendientes` solo devuelve hilos cuyos `grupos_decision` se cruzan con los de la persona. | No aparecen. |
| API | Decidir sin compartir grupo con el hilo. Ver un documento que el gestor no le deja leer o, si el gestor no responde, sin compartir grupo con el hilo. | 404. |
| API | Aprobar o corregir hacia un expediente que no está entre los candidatos o no es de sus grupos. | 403, sin tocar el hilo. |
| Gestor | Token válido para el gestor; si es de aplicación, pedido por la API. | 401. |
| Gestor | Cada herramienta, según sea agente o persona y según los grupos. | `permiso_denegado`. |

Que las dos capas coincidan no es redundancia gratuita: si la API tuviera un fallo, el gestor seguiría
impidiendo leer o archivar fuera de los grupos; y al decidir, la API responde 404 o 403 antes de pedir el
OBO y de tocar el hilo.

## Minimización de datos

Cada dato vive en el sitio más estrecho posible. El texto del documento y los NIF se quedan en el
gestor; el estado del grafo solo guarda referencias.

```mermaid
flowchart LR
    N["Nodos del grafo"]
    subgraph GESTOR["Esquema gestor"]
        D1["gestor.documentos<br/>PDF, texto, NIF, números,<br/>grupos_permitidos"]
        D2["gestor.expedientes<br/>partes con NIF, resumen,<br/>embedding"]
    end
    CP["Checkpoints<br/>ids, enumerados, puntuaciones,<br/>posiciones, motivo y comentario"]
    AU["app.auditoria<br/>pasos y actor,<br/>sin el texto del documento"]
    LLM["Modelo de lenguaje<br/>texto con NIF enmascarados"]
    MEM["Solo en memoria<br/>token OBO y texto leído"]

    N -->|"pide el texto cada vez"| D1
    N -->|"solo referencias"| CP
    N -->|"pasos y decisiones"| AU
    N -->|"texto sin NIF, 6.000 caracteres"| LLM
    N --- MEM
```

- **Estado del grafo** (`Estado`): `documento_id`; `candidatos` como `RefCandidato` (id, grupo y
  puntuación); la `propuesta` con el expediente, el tipo, la confianza, el `motivo` y las citas como
  posiciones (`Tramo`); la `validacion`; la `decision`; el `resultado`; y cuántas citas no eran literales.
  Ni el texto, ni los NIF, ni los tokens: cada nodo pide el texto al gestor cuando lo necesita.
- **NIF enmascarados.** El texto que ve el modelo pasa por `enmascarar_nifs` y los candidatos le llegan
  sin NIF. El `motivo` se guarda enmascarado. Si una cita del modelo trae `[NIF]`, se recupera su
  posición en el texto original sin guardar el NIF. La web recibe los candidatos sin NIF
  (`CandidatoVista`).
- **`app.hilos` y `app.auditoria`** guardan ids, estados, grupos, puntuaciones, el nombre del archivo y
  el `oid` de cada actor (o `agente`). La auditoría de la decisión incluye el `comentario`.
- **Logs.** Ids, motivos internos y tipos de excepción. El mensaje de error de un trabajo fallido va a
  `app.trabajos.error` (como mucho 500 caracteres), no al log.

> [!WARNING]
> Quedan dos textos libres en el checkpoint. El `motivo` lo escribe el modelo: llega sin NIF, pero puede
> nombrar a las partes aunque el prompt le pide que no lo haga. El `comentario` lo escribe quien decide
> (hasta 500 caracteres) y también va a la auditoría. El siguiente paso sería seudonimizar esos nombres
> antes de guardarlos (README y ADR 0002).

El detalle de cada tabla está en [Datos y persistencia](09-datos-y-persistencia.md).

**El juez como detector de nombres en el motivo.** El enmascarado solo cubre los NIF. En la evaluación con
juez, uno de sus criterios (`datos_personales_en_motivo`) marca los motivos que nombran a una persona o a
una empresa, o que traen un DNI, una dirección, un teléfono o una cuenta, y la puerta cuenta esos motivos
entre **todas** las propuestas, porque el motivo se guarda y se enseña sea cual sea su estado. Complementa
al enmascarado de NIF: lo mide, no lo evita. En las dos ejecuciones guardadas lo marca en 1 motivo (local)
y en 2 (Azure) ([El LLM como juez](18-llm-como-juez.md#resultados-reales)).

> [!NOTE]
> Es una medida con límites. El juez es otro modelo y en este criterio coincide poco con las etiquetas
> propuestas (acuerdo de 0,65 en local y de 0,6 en Azure), así que de momento solo informa. Y la razón que
> guarda en `resultado.json` pasa por `ocultar_datos`, que solo conoce los nombres de las partes de los
> expedientes ficticios: un nombre que no esté en esa lista pasa tal cual, y el resultado se revisa antes de
> publicarlo.

## Red

```mermaid
flowchart LR
    NAV["Navegador"]
    subgraph LOCAL["Local, Docker Compose"]
        L1["web 127.0.0.1:5173"]
        L2["api 127.0.0.1:8010"]
        L3["gestor 127.0.0.1:8001"]
        L4["postgres 127.0.0.1:5433"]
        L5["worker sin puerto"]
    end
    subgraph AZ["Azure Container Apps"]
        Z1["ca-api<br/>ingress externo HTTPS"]
        Z2["ca-gestor<br/>ingress interno"]
        Z3["ca-worker<br/>sin ingress"]
    end
    NAV -->|"CORS: solo el origen de la web"| Z1
    Z1 --> Z2
    Z3 --> Z2
```

- **En local**, Docker Compose publica cada puerto solo en `127.0.0.1`, y el worker no publica ninguno.
- **En Azure**, solo la API tiene entrada desde fuera (HTTPS, `allowInsecure: false`). El gestor tiene
  ingress interno: la API y el worker le hablan por su nombre interno, y desde fuera del entorno no se
  llega a él. El worker no tiene ingress.
- **CORS.** La API admite solo los orígenes de `CORS_ORIGENES` (en Azure, la URL de la web), los
  métodos `GET` y `POST` y las cabeceras `Authorization` y `Content-Type`. No admite credenciales de
  navegador: la autenticación va en la cabecera `Authorization`.
- **Servidor MCP.** Solo atiende los `Host` de `GESTOR_HOSTS_PERMITIDOS` (421 si no), contra el DNS
  rebinding.

El despliegue completo, con la base de datos y sus reglas de acceso, está en
[Despliegue en Azure](13-despliegue-en-azure.md).

## Secretos

- **En local.** `.env` y `frontend/.env.local` están en `.gitignore`. `.env.example` solo trae valores
  por defecto, sin nada de Entra. `scripts/entra-crear.sh` escribe el secreto de cliente en `.env` con
  permisos 600 y las contraseñas de prueba en un fichero fuera del repositorio. En Docker Compose, el
  gestor recibe `API_CLIENT_SECRET` vacío aunque esté en `.env`. La contraseña de Postgres en local es
  fija, de desarrollo, y el puerto solo escucha en `127.0.0.1`.
- **En Azure.** Los secretos (`api-client-secret`, `database-url` y `postgres-admin-password`) viven en
  Key Vault con RBAC. Las Container Apps los referencian como secretos de Key Vault y los leen con la
  identidad gestionada `id-expedientes`. El gestor solo recibe `DATABASE_URL`; la API y el worker,
  además, `API_CLIENT_SECRET`. Ningún secreto está en la plantilla ni en la línea de órdenes
  ([`infra/README.md`](../infra/README.md)).
- **Sin claves de IA.** Azure OpenAI se usa con la identidad gestionada y un token Bearer del ámbito de
  Cognitive Services (`ia_azure.py`). `comprobar_config_azure` lanza `ErrorConfiguracionIA` si hay
  `AZURE_OPENAI_API_KEY` o `AZURE_OPENAI_AD_TOKEN` en el entorno, porque el cliente de `openai` las
  leería y enviaría la clave además del Bearer. Lo llaman `crear_proponedor` (al arrancar la API y el
  worker) y el lifespan del gestor, así que ninguno arranca con una clave presente (ADR
  [0005](adr/0005-proveedor-de-ia-intercambiable.md)).

## Limitaciones conocidas

Lo que el README, los ADR y el código reconocen como pendiente:

| Limitación | Dónde consta | Siguiente paso que propone el repositorio |
| --- | --- | --- |
| El disparador de la auditoría protege de errores de la aplicación, no de quien administra la base: el propietario de la tabla puede desactivarlo y `TRUNCATE` no lo dispara. | README | Escribir con un rol que solo tenga `INSERT` sobre la tabla. |
| El `motivo` y el `comentario` son texto libre y quedan en el checkpoint. | README, ADR 0002 | Seudonimizar los nombres antes de guardarlos. |
| El archivado no puede ocurrir sin una persona con sesión activa. | ADR 0001 | Archivado automático de lo validado con una identidad aparte (`Documentos.ArchivarValidado`, ya definido y sin asignar). |
| OBO exige que la API guarde un secreto de cliente y haga una llamada más a Entra por decisión. | ADR 0001 | No lo concreta. |
| La reserva de una decisión caduca a los cinco minutos fijos: una decisión más lenta podría cruzarse con otra. | ADR 0003 | No lo concreta. |
| Los permisos dependen de los grupos fijados al subir: todos los de quien sube, en ese momento. | ADR 0004, `POST /bandeja` | No lo concreta. |
| La identidad del agente puede leer cualquier documento y describir cualquier expediente. | `gestor/servidor_mcp.py` | No lo concreta. |
| El gestor y la aplicación comparten la base de datos y la misma `DATABASE_URL`: la separación es de esquemas (`gestor` y `app`), no de credenciales. | `docker-compose.yml`, `infra/main.bicep` | No lo concreta. |
| `posible_inyeccion` solo reconoce frases típicas. | `detectar_inyeccion` | No lo concreta. |
| Ni la API ni el gestor comprueban MFA ni otras claims de autenticación fuerte; eso queda a la política del tenant. | `identidad/`, `scripts/entra-crear.sh` | No lo concreta. |

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`agente/validar.py`](../backend/src/expedientes/agente/validar.py) | Reglas deterministas sobre la propuesta del modelo. |
| [`agente/extractores.py`](../backend/src/expedientes/agente/extractores.py) | Números, NIF, máscara de NIF, citas literales y detección de inyección. |
| [`agente/proponedor.py`](../backend/src/expedientes/agente/proponedor.py) | `PROMPT_SISTEMA`, marcas del documento y salida estructurada. |
| [`agente/grafo.py`](../backend/src/expedientes/agente/grafo.py) | Estado mínimo, `Contexto` con el OBO y checkpointer con tipos permitidos. |
| [`api/app.py`](../backend/src/expedientes/api/app.py) | Roles, grupos, 404 para lo ajeno, reserva atómica, límites de subida y CORS. |
| [`gestor/servidor_mcp.py`](../backend/src/expedientes/gestor/servidor_mcp.py) | `VerificadorEntra` y los permisos de cada herramienta. |
| [`gestor/app.py`](../backend/src/expedientes/gestor/app.py), [`gestor/texto.py`](../backend/src/expedientes/gestor/texto.py) | Bandeja con sus límites, hosts permitidos y extracción de texto. |
| [`identidad/`](../backend/src/expedientes/identidad/) | Validación de JWT y tokens de Entra sin filtrar credenciales. |
| [`ia_azure.py`](../backend/src/expedientes/ia_azure.py) | Identidad gestionada y rechazo de claves de API. |
| [`sql/001_esquema.sql`](../backend/sql/001_esquema.sql) | Disparador de la auditoría de solo inserción. |
| [`docker-compose.yml`](../docker-compose.yml), [`infra/`](../infra/) | Puertos en `127.0.0.1`, ingress de cada app y secretos en Key Vault. |

<!-- navegacion -->

---

[← 7. El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md) · [Índice](README.md) · [9. Datos y persistencia →](09-datos-y-persistencia.md)

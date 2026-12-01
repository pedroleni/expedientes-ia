# 16. Decisiones, limitaciones y siguientes pasos

Este apartado reúne las decisiones de diseño, las grandes y las pequeñas, con lo que se descartó y lo
que cuesta cada una. Después enumera las limitaciones conocidas y los siguientes pasos. Las decisiones
grandes tienen su ADR completo en [`docs/adr/`](adr/); aquí están resumidas para verlas juntas.

## Mapa de las decisiones

```mermaid
flowchart TB
    principio["La IA propone, el código valida<br/>y una persona decide"]

    principio --> identidad["Identidad"]
    principio --> flujo["Flujo y estado"]
    principio --> herramientas["Acceso a los datos"]
    principio --> ia["Modelo de IA"]

    identidad --> adr1["ADR 0001<br/>identidades separadas y OBO"]
    identidad --> adr2["ADR 0002<br/>token fuera del checkpoint"]
    flujo --> adr3["ADR 0003<br/>LangGraph con checkpointer en Postgres"]
    herramientas --> adr4["ADR 0004<br/>MCP con los permisos en el gestor"]
    ia --> adr5["ADR 0005<br/>proveedor de IA intercambiable"]
    herramientas --> adr6["ADR 0006<br/>el gestor en TypeScript"]

    adr1 -.->|"el archivado exige una persona"| adr3
    adr2 -.->|"la reanudación ocurre en la API"| adr3
    adr4 -.->|"el gestor comprueba los tokens de 0001"| adr1
    adr6 -.->|"cumple el contrato de 0004"| adr4
```

## Las decisiones de arquitectura

### [0001. Identidades separadas y On-Behalf-Of](adr/0001-identidades-separadas-y-obo.md)

| | |
| --- | --- |
| **Decisión** | El agente lee con una identidad de aplicación cuyo único rol es `Documentos.Leer`. Archivar exige un token OBO de la persona que decide, con el ámbito `Documentos.Gestionar`. |
| **Se descartó** | Una sola identidad con lectura y escritura; que el agente archive con su identidad tras la aprobación; reenviar el token de la persona al gestor tal cual. |
| **Coste aceptado** | Dos identidades que configurar en Entra ID, un secreto de cliente en la API y una llamada más a Entra por decisión. Sin una persona con sesión activa no se archiva nada. |

### [0002. El token OBO queda fuera del checkpoint](adr/0002-token-fuera-del-checkpoint.md)

| | |
| --- | --- |
| **Decisión** | El token viaja solo en `context=Contexto(token_obo=…)`, que LangGraph no persiste. El estado guarda ids, enumerados, puntuaciones y posiciones; ni el texto, ni los NIF, ni el token. Un test lo comprueba. |
| **Se descartó** | Guardar el token en el estado; cifrarlo; que el worker pida el OBO al reanudar. |
| **Coste aceptado** | La reanudación tiene que hacerse dentro de la petición de quien decide, no en diferido. |

### [0003. LangGraph con checkpointer en Postgres](adr/0003-langgraph-con-checkpointer-postgres.md)

| | |
| --- | --- |
| **Decisión** | La pausa humana es un `interrupt()` de LangGraph, el estado se guarda con `AsyncPostgresSaver` en la misma base y la cola es una tabla de Postgres con `FOR UPDATE SKIP LOCKED`. La decisión se reserva con un `UPDATE` atómico que caduca a los cinco minutos. |
| **Se descartó** | Una cola de mensajes con una tabla de estados hecha a mano; un grafo sin persistencia; un orquestador externo. |
| **Coste aceptado** | Dependencia del formato de las tablas del checkpointer; un solo worker; la caducidad de la reserva es un plazo fijo. |

### [0004. MCP con los permisos en el gestor](adr/0004-mcp-con-permisos-en-el-gestor.md)

| | |
| --- | --- |
| **Decisión** | El gestor expone cuatro herramientas MCP y valida el token en cada llamada. Los grupos no son un argumento: salen del documento, que los tomó del token de quien lo subió. |
| **Se descartó** | Una API REST directa para el agente; que el agente aplique los permisos; pasar los grupos como argumento. |
| **Coste aceptado** | Una validación de JWT y una conexión por llamada, y una dependencia de protocolo y de SDK. |

### [0005. Proveedor de IA intercambiable](adr/0005-proveedor-de-ia-intercambiable.md)

| | |
| --- | --- |
| **Decisión** | `PROVEEDOR_IA` elige Ollama o Azure OpenAI. En Azure, solo identidad gestionada; el servicio no arranca si encuentra una clave. Los dos proveedores dan vectores de 768 dimensiones. |
| **Se descartó** | Solo Azure OpenAI; solo Ollama; Azure OpenAI con la clave en un almacén de secretos. |
| **Coste aceptado** | Cambiar a un modelo de embeddings con otra dimensión obliga a reindexar, y los modelos se comportan distinto: la validación determinista es la que mantiene estable la calidad. |

### [0006. El gestor documental en TypeScript](adr/0006-gestor-en-typescript.md)

| | |
| --- | --- |
| **Decisión** | Una segunda implementación del gestor en Node y TypeScript, en su propio repositorio (`expedientes-gestor-ts`), con el mismo contrato, la misma base de datos en local y el token validado con `jose`. Se activa con `make arrancar-ts`. |
| **Se descartó** | Dejar solo Python; reescribir también el agente; sustituir la implementación de Python; un servidor MCP con sesiones. |
| **Coste aceptado** | Dos implementaciones que mantener en dos repositorios, el esquema `gestor` escrito dos veces, un extractor de PDF distinto (`unpdf` frente a `pypdf`) y un fichero de paridad que hay que regenerar. |

## Decisiones menores

No tienen ADR, pero explican detalles que llaman la atención al leer el código.

| Decisión | Por qué |
| --- | --- |
| A quien no comparte grupo con un documento se le responde **404, no 403**. | Un 403 confirmaría que el documento existe. |
| Los permisos se comprueban **antes** de reservar el hilo y se repiten sobre la fila reservada. | Si se reservara antes, la diferencia entre 409 y 403 daría pistas sobre los candidatos; y el hilo podría cambiar entre la lectura y la reserva. |
| El hilo **nace con los grupos de quien sube** el documento. | Si el agente no encuentra candidatos, el documento sigue apareciendo en la bandeja de su equipo. |
| Sin grupos, **no se puede subir** (403). | El gestor guardaría un documento que nadie podría ver. |
| **Aprobar** sin expediente propuesto da 422. | No hay nada que aprobar: hay que corregir eligiendo uno. |
| Aunque todo valide, **todo pasa por la bandeja**. | El archivado automático necesita una identidad propia y métricas que lo justifiquen. |
| **Temperatura 0 y salida estructurada** con JSON Schema. | Respuestas reproducibles y con forma fija. Por eso en Azure se usa `gpt-4.1-mini` y no un modelo de razonamiento, que no admite esa temperatura. |
| Umbral de confianza de **0,9**. | Por debajo, a revisión con `confianza_baja`. Es configurable con `UMBRAL_CONFIANZA`. |
| **La web consulta cada pocos segundos** en vez de recibir eventos. | Basta para una bandeja de revisión y evita otra conexión que mantener. |
| **Una imagen** para API, worker y gestor. | Un solo artefacto que construir, versionar y desplegar. |
| **Puertos solo en `127.0.0.1`** en local. | Nadie de la red local llega a los servicios. |
| **Cerrojo consultivo no bloqueante** al arrancar (`pg_try_advisory_lock` en bucle). | Con `pg_advisory_lock`, la espera podía formar un ciclo con el `CREATE INDEX CONCURRENTLY` del checkpointer que Postgres no detecta. |

## Limitaciones conocidas

| Limitación | Consecuencia | Cómo se resolvería |
| --- | --- | --- |
| El `motivo` que escribe el modelo y el `comentario` de quien decide son texto libre y se guardan en el checkpoint (el `comentario`, también en la auditoría). | Pueden contener nombres de las partes. Los NIF sí se enmascaran. | Seudonimizar los nombres antes de guardar. |
| Un solo worker. Al arrancar, devuelve a la cola todos los trabajos «en curso». | Con varios workers, uno devolvería a la cola los trabajos de otro. | Reservas con dueño y caducidad por worker. |
| La reserva de una decisión caduca a los cinco minutos, con un plazo fijo. | Una decisión que tardara más podría cruzarse con otra. | Renovar la reserva mientras la petición sigue viva, o limitar su duración por debajo del plazo. |
| Un paso cortado antes de guardar su checkpoint se repite entero al retomar el trabajo. | Su auditoría puede quedar duplicada. | Auditoría idempotente por paso y documento. |
| La auditoría la protege un disparador. | El propietario de la tabla puede desactivarlo, y `TRUNCATE` no lo dispara. | Que la aplicación escriba con un rol que solo tenga `INSERT` sobre la tabla. |
| La detección de instrucciones ocultas es por patrones. | Una redacción nueva puede no detectarse. | No es la defensa principal: la identidad del agente no puede archivar. Se ampliarían los patrones con los casos reales. |
| Sin OCR. | Un PDF escaneado no tiene texto que leer. | Un paso de OCR antes de guardar el texto. |
| El juez LLM de la evaluación está en modo `solo_informe`: las etiquetas de calibración no las ha revisado una persona y su acuerdo con ellas en datos personales (0,65 en local, 0,6 en Azure) no llega al 0,8 exigido. | Mide y avisa, pero no bloquea nada. Solo la regla determinista (`validados_erroneos == 0`) hace fallar la puerta. | Revisar las etiquetas con `make revisar-calibracion` y mejorar la rúbrica, el modelo o la calibración hasta alcanzar el acuerdo. Ver [El LLM como juez](18-llm-como-juez.md). |
| El enmascarado de la razón del juez (`ocultar_datos`) solo conoce las partes de los expedientes ficticios, y el juez no forma parte de la CI de GitHub (necesita un modelo). | Un nombre que no esté en esa lista pasa tal cual a `resultado.json`, y la CI no ejecuta el juez. | Revisar el fichero antes de publicarlo; un canario con revisiones de Container Apps que evalúe antes de promover. |
| La evaluación tiene 12 documentos ficticios. | Mide el comportamiento, no la calidad en producción. | Ampliarla con las correcciones y los rechazos reales de los abogados. |
| En Azure, las apps se conectan a Postgres con el usuario administrador, y el servidor tiene acceso público limitado a los servicios de Azure. | Más privilegios y más superficie de los necesarios. | Un usuario por servicio con los permisos justos (o autenticación con Entra ID) y una red privada. |
| La API usa un secreto de cliente para el OBO y las client credentials. | Caduca y hay que rotarlo. | Un certificado o una credencial federada, sin secreto. |
| Una réplica de cada servicio, sin alta disponibilidad. | Si un servicio cae, no hay otro que lo sustituya mientras arranca. | Réplicas y una cola con dueño (ver la fila del worker). |

## Siguientes pasos

```mermaid
flowchart LR
    hoy["Hoy<br/>todo pasa por<br/>una persona"] --> medir["Medir en uso real<br/>correcciones, rechazos<br/>y validados erróneos"]
    medir --> auto["Archivado automático<br/>de lo validado, con una<br/>identidad aparte"]
    hoy --> privacidad["Seudonimizar<br/>los nombres del motivo"]
    hoy --> tiempo_real["Notificaciones<br/>en tiempo real"]
    hoy --> ocr["OCR de<br/>escaneados"]
    hoy --> operacion["Varios workers, red privada<br/>y auditoría con rol de solo INSERT"]
```

1. **Archivado automático de lo que el código valida.** Con una identidad de aplicación aparte y el
   rol `Documentos.ArchivarValidado`, que ya está definido en Entra ID pero no se asigna a nadie. Solo
   cuando las métricas lo justifiquen: la que manda es que los validados erróneos sigan en cero.
2. **Seudonimizar los nombres** en el motivo que devuelve el modelo, antes de guardarlo. El juez LLM ya
   los mide (`datos_personales_en_motivo`), pero hoy solo informa ([El LLM como juez](18-llm-como-juez.md)).
3. **Notificaciones en tiempo real** de los documentos pendientes, en vez de consultar cada pocos
   segundos.
4. **OCR** de documentos escaneados.
5. **Operación:** varios workers con reservas con dueño, red privada en Azure, usuarios de base de
   datos con los permisos justos y un rol de solo `INSERT` para la auditoría.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`docs/adr/`](adr/) | Los seis ADR completos, con su contexto, alternativas y consecuencias. |
| [`README.md`](../README.md) | La hoja de ruta resumida. |
| [`api/app.py`](../backend/src/expedientes/api/app.py) | El orden de comprobaciones de la decisión y la reserva atómica. |
| [`agente/grafo.py`](../backend/src/expedientes/agente/grafo.py) | El estado mínimo y la reanudación. |
| [`infra/main.bicep`](../infra/main.bicep) | La conexión a Postgres en Azure y el resto de recursos. |

<!-- navegacion -->

---

[← 15. Cómo se construyó con IA](15-desarrollo-con-ia.md) · [Índice](README.md) · [17. El gestor en TypeScript →](17-gestor-en-typescript.md)

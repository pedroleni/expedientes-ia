# 15. Cómo se construyó con IA

El proyecto se construyó con [Claude Code](https://www.anthropic.com/claude-code) y varios agentes que
trabajaban en paralelo. Este apartado cuenta el método: qué decidió el autor y qué hizo la IA, cómo se
repartió el trabajo, cómo se eligió el modelo de cada tarea y cómo se revisó todo antes de fusionarlo.
También recoge los fallos reales que encontraron las revisiones y la integración, porque son la mejor
prueba de que el método funciona.

## El reparto de papeles

| Quién | Qué hizo |
| --- | --- |
| **El autor** | Fijó el objetivo y el alcance: el stack, la pausa humana en el grafo, las identidades de Entra ID, los ADR, la CI con revisión de clean code y el despliegue en Azure. Partió de un patrón que ya conocía: un grafo que se para hasta que un responsable aprueba. Aprobó el diseño y el plan, resolvió las dudas que le competían y hizo las pruebas reales con su tenant de Entra ID y el MFA en el móvil. |
| **Claude Code, como coordinador** | Convirtió la conversación en un diseño y un plan por tareas, comprobó los contratos entre tareas, lanzó a los agentes, leyó cada revisión, decidió qué arreglar y en qué orden, integró las ramas y llevó el registro de decisiones. |
| **Agentes implementadores** | Cada uno, una tarea en su propia rama y su propio *worktree* de git, escribiendo primero los tests. |
| **Agentes revisores** | Uno distinto por tarea, que no había escrito el código. Revisaban dos cosas por separado: si se cumplía el encargo y si el código tenía calidad. |

Los documentos de trabajo (el diseño, el plan y el registro de la construcción) se quedaron fuera del
repositorio. Lo que pasa al código de ellos son los ADR, el README y esta documentación.

## El método, paso a paso

```mermaid
flowchart TD
    idea["Objetivo y restricciones del autor"] --> diseno["Diseño<br/>preguntas, alternativas y alcance"]
    diseno --> plan["Plan por tareas<br/>ficheros, interfaces, tests y modelo de cada una"]
    plan --> previa["Comprobación previa<br/>de los contratos entre tareas"]
    previa --> impl["Implementación en paralelo<br/>una rama y un worktree por tarea"]
    impl --> rev["Revisión independiente<br/>encargo y calidad"]
    rev -->|"hallazgos críticos o importantes"| arreglos["Ronda de arreglos"]
    arreglos --> rev
    rev -->|"revisión limpia"| fusion["Fusión en main"]
    fusion --> integracion["Integración real<br/>Entra ID, MFA y PDF de verdad"]
    integracion --> final["Revisión final de toda la rama"]
    final --> tanda["Una tanda de arreglos<br/>y nueva revisión"]
    tanda --> despliegue["Despliegue en Azure"]
```

1. **Diseño.** Antes de escribir código hubo una fase de preguntas y alternativas que acabó en un
   documento de diseño con una sección que fijaba el alcance: qué entraba y qué no.
2. **Plan.** El diseño se partió en trece tareas, algunas divididas después. Cada tarea decía qué
   ficheros tocaba, qué interfaces producía y consumía, qué tests había que escribir primero y qué
   modelo la haría.
3. **Comprobación previa.** Antes de lanzar nada, se cruzaron las interfaces de cada pareja de tareas.
   Salieron tres problemas que, sin esa comprobación, habrían aparecido al fusionar:
   - el gestor necesitaba el módulo de embeddings antes de la tarea que lo creaba, así que el módulo
     cambió de tarea;
   - el frontend y la API iban en paralelo y las formas del JSON no estaban cerradas, así que se fijó un
     contrato de la API que recibieron las dos tareas;
   - los tests de varias tareas vaciaban las mismas tablas, así que cada tarea tuvo su propia base de
     test.
4. **Implementación en paralelo.** Las tareas cuyos directorios no se pisaban (reglas del agente,
   identidad, scripts de Entra ID y frontend) se lanzaron a la vez, cada una en su *worktree*. Las que
   dependían de otras esperaban a que esas se fusionaran.
5. **Revisión independiente.** Cada tarea la revisaba otro agente. Los hallazgos críticos o importantes
   había que arreglarlos en una ronda de arreglos, con el mismo implementador, y volver a revisar. Los
   menores quedaban apuntados para el final.
6. **Registro de decisiones.** Cada decisión del coordinador se apuntó con su motivo y con qué pasaría
   si fuera equivocada («si me equivoco: …»). Sirvió para no repetir discusiones y para revisar después
   las que salieron mal.
7. **Integración real.** Con todo fusionado, el sistema se probó de punta a punta: Entra ID de verdad,
   MFA, subida por la web, una pausa de varios minutos, aprobar, corregir, rechazar, el usuario de otro
   equipo y un reinicio de la API y el worker con un documento en pausa.
8. **Revisión final y una sola tanda de arreglos.** Un revisor leyó la rama entera. Sus hallazgos y los
   menores apuntados durante el camino se triaron y se arreglaron en una única tanda, que también se
   revisó.

### El ciclo de una tarea

```mermaid
sequenceDiagram
    participant C as Coordinador
    participant I as Implementador
    participant R as Revisor
    participant M as main

    C->>I: encargo con ficheros, interfaces y tests
    I->>I: tests primero, código y puerta en verde
    I-->>C: informe y commits en su rama
    C->>R: diff de la rama y el encargo
    R-->>C: cumplimiento del encargo y calidad
    alt hallazgos críticos o importantes
        C->>I: ronda de arreglos
        I-->>C: arreglos
        C->>R: nueva revisión
        R-->>C: revisión limpia
    end
    C->>M: fusión
    C->>C: los menores, al registro para el final
```

## Un modelo para cada tarea

No todas las tareas necesitan el mismo modelo. Usar el más capaz en todo encarece sin ganar nada, y
usar uno pequeño en una tarea de seguridad es un riesgo. El criterio fue este:

```mermaid
flowchart LR
    tarea{"¿Qué riesgo tiene la tarea?"}
    tarea -->|"mecánica, sin interpretación"| haiku["Claude Haiku"]
    tarea -->|"bien especificada,<br/>sin seguridad en juego"| sonnet["Claude Sonnet"]
    tarea -->|"identidad, permisos,<br/>persistencia o integración"| opus["Claude Opus"]
```

| Tipo de trabajo | Modelo | Tareas |
| --- | --- | --- |
| Mecánico, con poco margen de interpretación | Claude Haiku | Los workflows de la CI. |
| Implementación bien especificada | Claude Sonnet | Las reglas deterministas del agente, los datos de demostración, el frontend, las normas de clean code y la puerta, el proveedor de IA intercambiable, el README y los ADR, la evaluación. |
| Seguridad, identidad, integración y arquitectura | Claude Opus | La validación de tokens y el OBO, el gestor con su servidor MCP y sus permisos, el grafo con la pausa humana, la API y el worker, el script de Entra ID, el despliegue en Azure, la revisión final y la tanda de arreglos. |

Los revisores siguieron el mismo criterio: Opus en todo lo que tocaba identidad, permisos o
persistencia, y Sonnet en el resto. Una tarea cambió de modelo por el camino: la API y el worker
estaban asignados a Sonnet, pero acabaron llevando los permisos, el OBO y la reserva atómica de los
hilos, así que pasaron a Opus.

## Lo que encontraron las revisiones

Estos fallos los encontraron los revisores antes de fusionar. Ninguno lo detectaba la tarea que lo
había escrito.

| Fallo | Por qué importaba | Arreglo |
| --- | --- | --- |
| Las posiciones de las citas se calculaban sobre el texto normalizado, no sobre el original. | El resaltado de la tarjeta habría salido desplazado. | Un mapa de índices entre los dos textos, con tests de posiciones. |
| La API iba a reanudar el grafo dentro de una transacción con `SELECT … FOR UPDATE`. | Los nodos escriben en `app.hilos` con otras conexiones: la petición se habría quedado colgada. | Una reserva atómica con `UPDATE … RETURNING` y la reanudación fuera de la transacción. |
| Interbloqueo en el primer arranque entre el cerrojo consultivo y el `CREATE INDEX CONCURRENTLY` del checkpointer. El revisor lo reprodujo con tres procesos. | El sistema no arrancaba en una base vacía. | `pg_try_advisory_lock` en bucle, en una conexión aparte, también en el gestor. |
| Un hilo se quedaba en `decidiendo` para siempre si la API moría a mitad de una decisión. | El documento ya no se podía decidir. | La reserva caduca a los cinco minutos. |
| Un documento sin candidatos se quedaba sin grupos de decisión. | Nadie lo habría visto en su bandeja. | El hilo nace con los grupos de quien lo sube. |
| La API reservaba el hilo antes de comprobar los permisos. | La diferencia entre 409 y 403 daba pistas sobre qué expedientes eran candidatos. | Primero los permisos, después la reserva, y los permisos se repiten sobre la fila reservada. |
| Con Azure OpenAI, una clave de API en el entorno se habría enviado junto al token de Entra ID. | Se perdía la garantía de «sin claves». | El servicio se niega a arrancar si encuentra una clave. |
| Se creaba una credencial de Azure nueva en cada embedding. | Coste y latencia en cada búsqueda. | Un solo proveedor de tokens por proceso. |
| El escape de la etiqueta `</documento>` del prompt se podía esquivar con mayúsculas. | Una inyección podía cerrar el bloque del documento. | Una expresión regular sin distinguir mayúsculas que quita del texto las marcas de apertura y cierre del bloque, aplicada en bucle. |
| Los hosts del servidor MCP estaban fijos a `gestor:8001`. | En Azure el gestor tiene otro nombre: el servidor habría rechazado todas las llamadas. | Hosts y URL del recurso configurables. |
| Los puertos se publicaban en todas las interfaces, y el gestor recibía el secreto de la API sin necesitarlo. | Superficie innecesaria. | Puertos solo en `127.0.0.1` y el secreto fuera del gestor. |
| En el frontend: sin manejo del 409 en la tarjeta, sin `catch` al iniciar MSAL y con reintentos ante 403 y 404. | Errores mudos y unos siete segundos de «Cargando…» antes del «Documento no encontrado». | Manejo de errores y sin reintentos en los 4xx. |

> [!NOTE]
> Los arreglos también pueden romper cosas. La tanda final introdujo una regresión: al arrancar, el
> worker intentaba reanudar hilos que ya estaban en manos de una persona, con un contexto vacío y sin
> token, y el documento acababa en error. La encontró la revisión de esa misma tanda, con un test que
> la reproducía, y se arregló con una guarda (`NODOS_DE_LA_PERSONA`): el worker no toca un hilo que
> está esperando a una persona o que ya ha decidido una.

## Lo que encontró la integración real

Hay fallos que solo salen con el sistema entero y cuentas reales:

- `make datos` fallaba dentro del contenedor, porque el usuario sin privilegios de la imagen no puede
  escribir los PDF. La carga pasó a hacerse desde el host.
- El puerto 8000 del host ya estaba ocupado por otro servicio local, así que la API se publica en el
  8010.
- En Azure, la región principal no tenía capacidad para el servidor de Postgres, que se creó en otra
  región europea (ver [Despliegue en Azure](13-despliegue-en-azure.md)).

Y hubo comprobaciones que confirmaron el diseño: el modelo propuso con un 95 % un expediente cuyo NIF
no coincidía y la validación lo paró; el documento con una instrucción oculta fue a revisión; un hilo
en pausa sobrevivió al reinicio de la API y el worker sin perder sus checkpoints ni duplicar la
auditoría.

## Las garantías no dependen de la IA

Que el código lo escriban agentes no cambia lo que se exige para fusionar:

- **La puerta automática** (`scripts/clean_code.sh`): ruff, formato, pytest, `tsc`, ESLint y vitest.
  En la última ejecución, 282 tests de backend y 11 de frontend.
- **La CI** de GitHub Actions repite esas comprobaciones en cada PR.
- **El agente de clean code** revisa cada PR contra [las normas](clean-code.md) y deja su veredicto en
  la descripción; un workflow comprueba que existe, que aprueba y que corresponde al último commit.
- **Tests que fijan las garantías**: por ejemplo, el que busca el token OBO en las tablas del
  checkpointer, en los hilos, en la auditoría y en los logs, y falla si lo encuentra.
- **La evaluación** sale con error si algún documento se da por bueno con un expediente equivocado.

Detalle en [Calidad, tests y CI](14-calidad-tests-y-ci.md).

## Lecciones

- **Los contratos entre tareas paralelas se fijan antes, no al fusionar.** La comprobación previa
  ahorró tres conflictos.
- **Quien revisa no debe ser quien escribe.** Todos los fallos de la tabla anterior pasaron los tests
  de su autor.
- **Los arreglos se revisan igual que el código nuevo.** La única regresión salió de una tanda de
  arreglos.
- **La integración real no se puede simular.** MFA, OBO, puertos ocupados y capacidad de una región no
  aparecen en ningún test.
- **Apuntar las decisiones con su «si me equivoco»** hace que las equivocadas se detecten pronto.
- **Elegir el modelo por el riesgo de la tarea** reduce el coste sin rebajar la exigencia donde
  importa.

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [`.claude/agents/clean-code.md`](../.claude/agents/clean-code.md) | El agente de Claude Code que revisa cada PR. |
| [`docs/clean-code.md`](clean-code.md) | Las normas contra las que revisa. |
| [`scripts/clean_code.sh`](../scripts/clean_code.sh) | La puerta automática. |
| [`.github/workflows/`](../.github/workflows/) | La CI y la comprobación del veredicto de clean code. |
| [`docs/adr/`](adr/) | Las decisiones de arquitectura que salieron del diseño. |

<!-- navegacion -->

---

[← 14. Calidad, tests y CI](14-calidad-tests-y-ci.md) · [Índice](README.md) · [16. Decisiones, limitaciones y siguientes pasos →](16-decisiones-y-limitaciones.md)

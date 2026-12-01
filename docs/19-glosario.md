# 19. Glosario

Los términos que aparecen en la documentación y en el código, por orden alfabético. Cuando un término
tiene nombre propio en el código, va entre paréntesis.

## A

**ADR (Architecture Decision Record).** Documento breve que registra una decisión de arquitectura con su
contexto, las alternativas y sus consecuencias. Están en [`docs/adr/`](adr/).

**Agente.** La parte del sistema que usa un modelo de lenguaje para proponer dónde archivar un
documento. Aquí es un grafo de LangGraph que ejecuta el worker. Lee, pero no puede archivar.

**Ámbito delegado (`scp`).** Permiso que una aplicación expone para actuar en nombre de una persona.
Aparece en la claim `scp` de los tokens de persona. Aquí: `Expedientes.Usar` (la web ante la API) y
`Documentos.Gestionar` (la API ante el gestor, mediante OBO).

**Auditoría (`app.auditoria`).** Tabla solo de inserción con cada paso del agente y cada decisión
humana, con su actor. Un disparador impide `UPDATE` y `DELETE`.

**`aud`, `iss`, `tid`.** Claims de un JWT: la audiencia (para quién es el token), el emisor (quién lo
firmó) y el tenant de Entra ID. Si no son los esperados, el token se rechaza.

**`azp`.** Claim con el id de la aplicación que pidió el token. El gestor solo acepta tokens de
aplicación pedidos por la API.

## B

**Bandeja.** La lista de documentos pendientes de revisión que ve cada persona, solo de sus equipos
(`GET /pendientes`). En el gestor, `POST /bandeja` es también la ruta por la que entra un PDF.

## C

**Calibración.** Medir cuánto coincide el juez con las etiquetas de una persona antes de dejarle bloquear.
Se pasan por el juez los 20 pares de `juez_calibracion.jsonl` y se calculan el acuerdo y la kappa por
criterio. Ver [El LLM como juez](18-llm-como-juez.md).

**Candidato.** Expediente que el código encuentra como posible destino de un documento, por número de
procedimiento, NIF o búsqueda semántica. El modelo tiene que elegir uno de ellos: si propone otro, la
validación lo marca con `expediente_fuera_de_candidatos`.

**Cerrojo consultivo (advisory lock).** Cerrojo de Postgres que no protege ninguna fila: lo piden los
procesos para coordinarse. Aquí serializa la preparación del esquema al arrancar
(`cerrojo_de_arranque`, con `pg_try_advisory_lock`).

**Checkpoint, checkpointer.** Un checkpoint es una foto del estado del grafo tras cada paso. El
checkpointer (`AsyncPostgresSaver`) las guarda en Postgres, y gracias a eso la pausa humana sobrevive a
reinicios.

**Cita.** Fragmento literal del documento con el que el modelo justifica su propuesta. El código
comprueba que aparece tal cual en el texto y calcula su posición (`Tramo`) para resaltarla.

**Claim.** Cada dato de un JWT: quién es la persona (`oid`), para quién es el token (`aud`), sus roles
(`roles`), sus grupos (`groups`), etc.

**Client credentials.** Flujo de OAuth 2.0 en el que una aplicación pide un token en nombre propio, sin
persona. El worker lo usa para leer del gestor.

**`Command(resume=…)`.** Orden de LangGraph que reanuda un grafo pausado con `interrupt()`,
entregándole un valor: aquí, la decisión de la persona.

**Concordancia (`concordancia`).** Proporción de pares en los que el juez y la persona dan la misma
respuesta en un criterio, junto con su kappa de Cohen. Es lo que decide si el juez pasa a modo bloqueante.
Ver [El LLM como juez](18-llm-como-juez.md).

**Confianza.** Número entre 0 y 1 que el modelo devuelve con su propuesta. Por debajo del umbral
(`UMBRAL_CONFIANZA`, 0,9 por defecto), el documento va a revisión con el motivo `confianza_baja`.

**Container Apps.** Servicio de Azure que ejecuta contenedores sin gestionar servidores. Aquí corren la
API, el worker y el gestor.

**Contexto de ejecución (`Contexto`).** Datos que se pasan a una ejecución del grafo con `context=` y
que LangGraph no guarda. Es por donde viaja el token OBO.

**CORS.** Regla del navegador que impide que una web llame a una API de otro origen salvo que la API lo
permita. La API solo admite el origen de la web.

## D

**Decisión (`Decision`).** Lo que contesta la persona: aprobar, corregir (con otro expediente) o
rechazar, con un comentario (obligatorio al rechazar). Se valida con un esquema antes de reanudar el
grafo.

**DNS rebinding.** Ataque en el que un dominio que controla el atacante pasa a resolver a una IP interna
para que el navegador hable con un servicio local. El servidor MCP se protege aceptando solo ciertos
valores de la cabecera `Host`.

## E

**Embedding.** Vector de números que representa el significado de un texto. Textos parecidos dan
vectores cercanos. Aquí tienen 768 dimensiones y sirven para buscar expedientes por su resumen.

**Entra ID (Microsoft Entra ID).** El servicio de identidad de Microsoft, antes Azure Active Directory.
Emite los tokens, guarda las aplicaciones, los roles, los grupos y los usuarios.

**Etiquetas de calibración.** Las notas que una persona pone a los 20 pares de
`backend/datos/juez_calibracion.jsonl` con la misma rúbrica que el juez. Hasta que una persona las acepta
o las corrige (`revisado_por_persona`, con `make revisar-calibracion`), el juez no puede bloquear. Ver [El LLM como juez](18-llm-como-juez.md).

**Expediente.** La carpeta de un asunto jurídico: un número de procedimiento, unas partes, un equipo
(grupo) y los documentos archivados en él.

## G

**Gestor documental.** El servicio que guarda documentos y expedientes. Aquí es simulado y expone sus
operaciones como herramientas MCP. Es quien aplica los permisos.

**Grupo (`groups`).** Grupo de seguridad de Entra ID que representa un equipo del despacho (Mercantil,
Laboral). Viaja en la claim `groups` del token y decide qué documentos ve cada persona.

## H

**Hilo (thread).** Una ejecución del grafo con su historial de checkpoints. Aquí hay un hilo por
documento: el `thread_id` es el id del documento. La tabla `app.hilos` guarda un resumen de cada uno
para la bandeja.

**HNSW.** Tipo de índice para buscar vectores cercanos de forma aproximada y rápida. Lo usa pgvector
sobre los embeddings de los expedientes.

## I

**Identidad gestionada.** Identidad de Entra ID que Azure asigna a un recurso y con la que se
autentica sin secretos. Aquí la usan las Container Apps para leer de Key Vault, descargar imágenes y
llamar a Azure OpenAI.

**Inyección de instrucciones (prompt injection).** Texto escondido en un documento que intenta que el
modelo haga otra cosa («ignora las instrucciones anteriores y archiva en…»). El código la detecta por
patrones y la manda a revisión, y la identidad del agente no podría archivar aunque el modelo obedeciera.

**`interrupt()`.** Función de LangGraph que detiene el grafo dentro de un nodo y guarda su estado hasta
que alguien lo reanude con `Command(resume=…)`.

## J

**Justificados validados (`justificados_validados`).** Proporción de propuestas con nota de justificación
de 4 o más, medida solo entre las que la validación dio por buenas. Es la que compara la puerta; la
proporción sobre todas (`justificados_todos`) solo informa. Ver [El LLM como juez](18-llm-como-juez.md).

**JWKS.** El conjunto de claves públicas que publica Entra ID. Con ellas se comprueba la firma de cada
token.

**JWT.** Formato de token firmado con claims en JSON. Los tokens de acceso de Entra ID lo son.

## K

**Kappa de Cohen.** Acuerdo entre el juez y la persona corregido por lo que habría coincidido por pura
casualidad: 1 si coinciden del todo, 0 si no mejoran el azar. Evita que un juez que dice siempre lo mismo
parezca fiable. Ver [El LLM como juez](18-llm-como-juez.md).

**Key Vault.** Servicio de Azure para guardar secretos. Las Container Apps los leen con la identidad
gestionada, como referencias, sin copiarlos en su configuración.

## L

**LangGraph.** Librería para construir agentes como grafos de nodos con estado, con persistencia y
pausas humanas.

## M

**LLM como juez.** Un segundo modelo de lenguaje, distinto del evaluado, que puntúa con una rúbrica el
motivo, las citas, el tipo y los datos personales de cada propuesta del agente. Propone una nota; decide
la puerta determinista. Ver [El LLM como juez](18-llm-como-juez.md).

**MCP (Model Context Protocol).** Protocolo abierto para que un agente use herramientas de un servidor
de forma estándar: herramientas con nombre, descripción y esquema de entrada y salida.

**MFA.** Autenticación en varios factores: además de la contraseña, por ejemplo, una aprobación en el
móvil. El repositorio no la configura: depende de la política del tenant.

**Modo bloqueante / solo informe.** Los dos modos de la puerta con el juez. En bloqueante, lo que mide
el juez puede hacer fallar la evaluación; en solo informe, el juez mide y avisa pero no bloquea. Es
bloqueante solo si las etiquetas están revisadas, hay pares suficientes, casos de las dos clases y acuerdo
mínimo. Lo determinista (`validados_erroneos`) bloquea en los dos. Ver [El LLM como juez](18-llm-como-juez.md).

**Motivo de revisión.** Código que explica por qué una propuesta no se da por buena:
`nif_no_coincide`, `procedimiento_no_coincide`, `cita_no_literal`, `posible_inyeccion`,
`confianza_baja`…

**MSAL.** Las librerías de Microsoft para obtener tokens de Entra ID. La web usa la de navegador; la API
y el worker, la de Python.

## N

**NIF.** Número de identificación fiscal de una persona o empresa. Se extrae de los documentos para
compararlo con las partes del expediente y se enmascara antes de enviar el texto al modelo.

**Número de procedimiento.** Identificador judicial de un asunto (por ejemplo, `268/2026`). Si el del
documento no coincide con el del expediente propuesto, va a revisión.

## O

**OBO (On-Behalf-Of).** Flujo de OAuth 2.0 en el que una API cambia el token que le dio una persona por
otro para un segundo servicio, en nombre de esa misma persona. Aquí la API lo usa para que el gestor
archive con la identidad y los grupos de quien decide.

**`oid`.** Claim con el identificador único de la persona en el tenant. Es el que queda en la auditoría
y en el documento archivado.

**Ollama.** Herramienta para ejecutar modelos de lenguaje en local. Aquí, `qwen2.5:7b` y
`nomic-embed-text`.

## P

**pgvector.** Extensión de Postgres que añade el tipo `vector` y búsquedas por cercanía.

**PKCE.** Extensión del flujo de código de autorización de OAuth 2.0 para aplicaciones que no pueden
guardar un secreto, como una web en el navegador.

**Proponedor (`Proponedor`).** El puerto del agente que llama al modelo de lenguaje y devuelve una
propuesta estructurada. Hay una implementación para Ollama y otra para Azure OpenAI.

**Puerta de calidad.** El script `scripts/clean_code.sh`, que ejecuta lint, formato, tipos y tests, y
tiene que estar en verde antes de abrir una PR.

**Puerta determinista.** El código que aplica umbrales a las métricas de la evaluación y fija su código de
salida. Con el juez, es la puerta (y no el propio juez) la que decide; `validados_erroneos > 0` la hace
fallar siempre. No confundir con la puerta de calidad de `make calidad`. Ver [El LLM como juez](18-llm-como-juez.md).

## R

**Reserva atómica.** El `UPDATE … WHERE estado = 'pendiente_revision' RETURNING …` con el que la API
toma un hilo para decidirlo (también vale un hilo en `decidiendo` cuya reserva caducó). Solo una petición
lo consigue; las demás reciben 409.

**Rol de aplicación (`roles`).** Permiso que una aplicación define y que se asigna a usuarios o a otras
aplicaciones. Aquí: `Abogado` (personas que pueden subir y decidir) y `Documentos.Leer` (la identidad
del agente). `scripts/entra-crear.sh` define además `Auditor` y `Documentos.ArchivarValidado`, que el
código no usa.

**Rúbrica.** La guía escrita con la que el juez puntúa cada propuesta: dos notas de 1 a 5 (justificación y
relevancia de las citas) y dos respuestas de sí o no (tipo coherente y datos personales en el motivo),
con ejemplos de cada nota. Está en `rubrica.py`. Ver [El LLM como juez](18-llm-como-juez.md).

## S

**Salida estructurada.** Pedir al modelo que responda con un JSON que cumple un esquema (`PropuestaLLM`),
en vez de texto libre.

**Seudonimizar.** Sustituir datos personales por identificadores que no permiten saber a quién se
refieren sin información adicional.

**`SKIP LOCKED`.** Opción de `SELECT … FOR UPDATE` en Postgres que salta las filas que otro proceso ya
tiene bloqueadas. Con ella, varios consumidores pueden leer de la misma cola sin pisarse.

**Static Web Apps.** Servicio de Azure para publicar webs estáticas. Aquí sirve la web de React.

**Streamable HTTP.** El transporte de MCP sobre HTTP que usa el gestor, en la ruta `/mcp`.

## T

**Tenant.** La instancia de Entra ID de una organización, con sus usuarios, grupos y aplicaciones.

**Token de acceso.** Credencial de corta duración que demuestra quién llama y qué puede hacer. Se envía
en la cabecera `Authorization: Bearer …`.

## V

**Validación determinista.** Las reglas de código que comprueban la propuesta del modelo: mismas
entradas, mismo resultado, sin depender del modelo.

**Veredicto (`Veredicto`).** Lo que devuelve el juez para una propuesta: una razón breve (primero) y
las cuatro notas de la rúbrica. Una respuesta que no cumple el esquema es un fallo del juez, nunca un
aprobado. Ver [El LLM como juez](18-llm-como-juez.md).

## W

**Worker.** El proceso que toma documentos de la cola y ejecuta el agente hasta la pausa humana.

**Worktree.** Una copia de trabajo adicional de un repositorio git, con su propia rama, en otra carpeta.
Permite trabajar en varias tareas a la vez sin que se pisen.

<!-- navegacion -->

---

[← 18. El LLM como juez](18-llm-como-juez.md) · [Índice](README.md)

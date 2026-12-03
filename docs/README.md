# Documentación de expedientes-ia

`expedientes-ia` es un sistema de archivo asistido de documentos jurídicos, construido con datos
ficticios. Una persona sube un PDF y un agente de LangGraph propone en qué expediente archivarlo, con las
citas que lo justifican. El código comprueba la propuesta con reglas deterministas y el grafo se para
hasta que una persona decide. Esa persona archiva con su propia identidad de Entra ID, mediante
On-Behalf-Of. Funciona en local, con Ollama y Docker Compose, y en Azure, con Container Apps y Azure
OpenAI sin claves.

Esta carpeta lo explica entero: qué hace, cómo está montado, por qué está hecho así, cómo se arranca,
cómo se despliega y cómo se construyó.

## Resumen en un minuto

```mermaid
flowchart LR
    persona(["Persona"]) -->|"sube un PDF"| api["API<br/>FastAPI"]
    api -->|"encola"| worker["Worker<br/>LangGraph"]
    worker -->|"lee y busca por MCP<br/>con identidad de solo lectura"| gestor["Gestor documental<br/>servidor MCP"]
    worker -->|"pide una propuesta"| llm["Modelo de lenguaje"]
    worker -->|"valida con código<br/>y se para con interrupt()"| pausa(("Pausa<br/>estado en Postgres"))
    pausa -->|"la persona aprueba,<br/>corrige o rechaza"| api
    api -->|"archiva con el token<br/>OBO de la persona"| gestor
```

- **La IA propone, el código valida y una persona decide.** El modelo nunca archiva: su identidad solo
  puede leer.
- **La pausa es real.** El estado del grafo vive en Postgres, así que la espera sobrevive a reinicios y
  puede durar días.
- **Cada archivado lleva la identidad de quien decidió**, limitado a los expedientes de su equipo, y
  queda en una auditoría que no admite cambios.
- **El token de la persona nunca se guarda**: viaja en el contexto de ejecución del grafo, y un test lo
  busca en las tablas y en los logs.
- **La evaluación lo mide**: en 12 documentos de prueba, cero archivados que se habrían dado por buenos
  siendo erróneos.
- **Un segundo modelo puntúa lo que el código no ve** (si el motivo justifica, si nombra a personas), pero
  no decide: decide una puerta determinista, y el juez solo bloquea si coincide con una persona
  ([El LLM como juez](18-llm-como-juez.md)).

## Índice

| # | Apartado | De qué trata |
| --- | --- | --- |
| 1 | [Visión general](01-vision-general.md) | El problema, la idea central, qué se ve desde fuera, el alcance y el stack. |
| 2 | [Arquitectura](02-arquitectura.md) | Las piezas, cómo se comunican y con qué identidad, dónde está el MCP y qué hace, dónde se ejecuta el grafo, los datos, local frente a Azure y la estructura del repositorio. |
| 3 | [Funcionamiento paso a paso](03-funcionamiento-paso-a-paso.md) | El recorrido de un documento desde la subida hasta el archivo, los casos de demostración y qué pasa cuando algo falla. |
| 4 | [El agente: LangGraph y la pausa humana](04-agente-langgraph.md) | El grafo, su estado, cada nodo, el proponedor, `interrupt()` y la reanudación, el checkpointer y el worker. |
| 5 | [Validación determinista y evaluación](05-validacion-y-evaluacion.md) | Las reglas que comprueban al modelo, la detección de instrucciones ocultas y las métricas de la evaluación. |
| 6 | [Identidad: Entra ID y On-Behalf-Of](06-identidad-entra-y-obo.md) | Las aplicaciones de Entra ID, el recorrido del token, la validación del JWT y los tokens del agente y de la persona. |
| 7 | [El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md) | Las herramientas MCP, los permisos por grupo, la bandeja y la búsqueda híbrida. |
| 8 | [Seguridad](08-seguridad.md) | El modelo de amenazas, las capas de defensa, la minimización de datos y los secretos. |
| 9 | [Datos y persistencia](09-datos-y-persistencia.md) | El esquema de Postgres, la cola, los hilos, la auditoría, los checkpoints y los datos ficticios. |
| 10 | [API REST](10-api-rest.md) | Referencia de cada endpoint con peticiones, respuestas y errores. |
| 11 | [Frontend](11-frontend.md) | La web de React: inicio de sesión con MSAL, pantallas, componentes y cliente de la API. |
| 12 | [Desarrollo en local](12-desarrollo-local.md) | Requisitos, primer arranque, servicios y puertos, variables, `make` y problemas frecuentes. |
| 13 | [Despliegue en Azure](13-despliegue-en-azure.md) | Los recursos, la identidad gestionada, los secretos, los scripts de despliegue y borrado, y los costes. |
| 14 | [Calidad, tests y CI](14-calidad-tests-y-ci.md) | La estrategia de tests, la puerta automática, GitHub Actions y el agente de revisión de clean code. |
| 15 | [Cómo se construyó con IA](15-desarrollo-con-ia.md) | El método con Claude Code y agentes: plan, tareas en paralelo, revisiones, elección de modelo y lo que encontraron. |
| 16 | [Decisiones, limitaciones y siguientes pasos](16-decisiones-y-limitaciones.md) | Los ADR resumidos, las decisiones menores, lo que falta y la hoja de ruta. |
| 17 | [El gestor en TypeScript](17-gestor-en-typescript.md) | La segunda implementación del gestor, en su propio repositorio: mismo contrato, librerías, validación del token con `jose`, paridad del PDF, arranque y prueba con el cliente Python. |
| 18 | [El LLM como juez](18-llm-como-juez.md) | Un segundo modelo puntúa los motivos y las citas del agente: la rúbrica, la calibración con una persona, la puerta determinista y sus dos modos, el despliegue y los resultados reales. |
| 19 | [Glosario](19-glosario.md) | Los términos de identidad, agentes, MCP y Azure que usa la documentación. |

## Por dónde empezar

```mermaid
flowchart LR
    inicio{"¿Qué buscas?"}
    inicio -->|"entender qué es<br/>en diez minutos"| r1["1 Visión general<br/>2 Arquitectura<br/>3 Funcionamiento"]
    inicio -->|"entender al agente"| r2["4 El agente<br/>5 Validación y evaluación<br/>18 El LLM como juez"]
    inicio -->|"revisar la seguridad"| r3["6 Identidad<br/>7 Gestor y MCP<br/>8 Seguridad"]
    inicio -->|"arrancarlo o desplegarlo"| r4["12 Desarrollo en local<br/>13 Despliegue en Azure"]
    inicio -->|"cambiar el código"| r5["9 Datos<br/>10 API<br/>11 Frontend<br/>14 Calidad y CI"]
    inicio -->|"ver el gestor en otro lenguaje"| r7["17 El gestor en TypeScript"]
    inicio -->|"saber por qué está así"| r6["15 Cómo se construyó<br/>16 Decisiones"]
```

## Otros documentos del repositorio

| Documento | Qué contiene |
| --- | --- |
| [`README.md`](../README.md) | La presentación del proyecto y el arranque rápido. |
| [`docs/adr/`](adr/) | Los siete registros de decisiones de arquitectura. |
| [`docs/clean-code.md`](clean-code.md) | Las normas de código contra las que revisa el agente de clean code. |
| [`infra/README.md`](../infra/README.md) | El despliegue en Azure, recurso a recurso. |
| [`evaluaciones/README.md`](../evaluaciones/README.md) | Cómo leer el resultado de la evaluación. |

> [!NOTE]
> Los diagramas están hechos con [Mermaid](https://mermaid.js.org/), que GitHub dibuja directamente.
> En otros visores de Markdown puede hacer falta una extensión para verlos.

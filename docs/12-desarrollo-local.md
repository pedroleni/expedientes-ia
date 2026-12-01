# 12. Desarrollo en local

Todo el sistema se levanta en un portátil con Docker Compose: Postgres, el gestor documental, la API, el
worker y la web. El modelo de lenguaje corre en Ollama, en el host. Este apartado cubre los requisitos, el
primer arranque, los servicios y puertos, las variables de `.env`, los objetivos del `Makefile`, el ciclo
de trabajo diario y los problemas más habituales.

## Requisitos

| Requisito | Para qué |
| --- | --- |
| Docker con Compose | Postgres, gestor, API, worker y web; también la base de los tests. |
| [uv](https://docs.astral.sh/uv/) | Entorno de Python 3.12 del backend, para tests, datos y evaluación desde el host. |
| Node 22 | `npm test` y los comprobadores del frontend desde el host. La web en sí corre en un contenedor `node:22-alpine`. |
| [Ollama](https://ollama.com) en el host | Modelo de chat `qwen2.5:7b` y embeddings `nomic-embed-text`; `gemma3:12b` solo si se usa el juez de la evaluación (`make evals-juez`). |
| CLI de Azure (`az`) con sesión iniciada | Solo para `make entra` y `make entra-borrar`, que usan Microsoft Graph. |
| Un tenant de Entra ID de pruebas | Donde se puedan crear aplicaciones, grupos y usuarios. `scripts/entra-crear.sh` necesita `jq`, `openssl` y `uuidgen`. |

## Primer arranque

```mermaid
flowchart TD
    A["Instalar Docker, uv, Node 22,<br/>Ollama y az"] --> B["ollama pull de los<br/>dos modelos"]
    B --> C["cp .env.example .env"]
    C --> D["make entra<br/>(Entra ID: apps, grupos, usuarios)"]
    D -->|"escribe ids en .env<br/>y frontend/.env.local"| E["make arrancar<br/>(Compose)"]
    E --> F["make datos<br/>(expedientes y embeddings)"]
    F --> G["Abrir localhost:5173<br/>y entrar como Ana o Luis"]
```

```bash
ollama pull qwen2.5:7b
ollama pull nomic-embed-text

cp .env.example .env     # valores por defecto; los de Entra los rellena el paso siguiente
make entra               # crea en Entra ID las apps, los grupos y dos usuarios de prueba
make arrancar            # Postgres, gestor, API, worker y web
make datos               # carga los expedientes ficticios y sus embeddings
```

Después se abre <http://localhost:5173> y se entra con Ana (equipo mercantil) o con Luis (equipo laboral).

### Qué hace `make entra`

`scripts/entra-crear.sh` es idempotente: busca cada objeto por su nombre antes de crearlo. Da de alta:

- Tres aplicaciones: `expedientes-gestor` (ámbito `Documentos.Gestionar`, roles de aplicación
  `Documentos.Leer` y `Documentos.ArchivarValidado`), `expedientes-api` (ámbito `Expedientes.Usar`, roles
  de usuario `Abogado` y `Auditor`, secreto de cliente de 30 días) y `expedientes-web` (SPA con redirect
  `http://localhost:5173`).
- Los consentimientos de administrador, para que el primer inicio de sesión no pida permisos.
- Los grupos `exp-equipo-mercantil` y `exp-equipo-laboral`.
- Los usuarios `ana.mercantil` y `luis.laboral`, cada uno en su grupo y con el rol `Abogado`.

Escribe los identificadores en `.env` y en `frontend/.env.local`, y las contraseñas de prueba en un fichero
fuera del repositorio (variable `DESTINO_CREDENCIALES`), con permisos 600. No imprime el secreto de cliente
ni las contraseñas. `make entra-borrar` elimina lo creado.

## Servicios y puertos

Todo se publica solo en `127.0.0.1`: no es accesible desde otras máquinas de la red.

```mermaid
flowchart LR
    subgraph Host["Host (127.0.0.1)"]
        Nav["Navegador"]
        Oll["Ollama :11434"]
        Make["make datos y make evals<br/>(uv en el host)"]
    end
    subgraph Compose["Docker Compose"]
        Web["web<br/>5173"]
        Api["api<br/>host 8010, contenedor 8000"]
        Ges["gestor<br/>8001"]
        Wor["worker<br/>sin puerto"]
        Pg[("postgres<br/>host 5433, contenedor 5432")]
    end
    Nav --> Web
    Nav -->|"API"| Api
    Api --> Ges
    Wor --> Ges
    Api --> Pg
    Ges --> Pg
    Wor --> Pg
    Wor -->|"host.docker.internal"| Oll
    Ges -->|"host.docker.internal"| Oll
    Make -->|"localhost:5433"| Pg
    Make --> Oll
```

El `depends_on` de Compose hace que `gestor`, `api` y `worker` esperen a que Postgres esté sano, y que `api`
y `worker` esperen también a que el gestor haya arrancado.

| Servicio | Imagen o código | Puerto en el host | Puerto en el contenedor | Notas |
| --- | --- | --- | --- | --- |
| `web` | `node:22-alpine`, con `frontend/` montado | 5173 | 5173 | Ejecuta `npm install && npm run dev`; `node_modules` va en un volumen aparte. |
| `api` | `backend/` (Dockerfile) | **8010** | 8000 | El 8010 evita chocar con otros servicios en el 8000. |
| `gestor` | `backend/` (Dockerfile) | 8001 | 8001 | Se le vacía `API_CLIENT_SECRET`: no lo necesita. |
| `postgres` | `pgvector/pgvector:pg17` | 5433 | 5432 | El 5433 evita chocar con un Postgres local en el 5432. Volumen `datos-postgres`. |
| `worker` | `backend/` (Dockerfile) | no se publica | no tiene | Toma trabajos de la cola en Postgres. |
| Ollama | Instalado en el host | 11434 | — | Fuera de Compose; los contenedores lo alcanzan como `host.docker.internal`. |

La imagen del backend parte de `python:3.12-slim`, instala las dependencias con `uv sync --frozen` y se
ejecuta con un usuario sin privilegios (uid 10001). `gestor`, `api` y `worker` usan la misma imagen con
distinto comando. Los tres leen `.env` (`env_file`) y esperan a que Postgres esté sano.

## Variables de `.env`

`.env.example` es la plantilla. `.env` no se versiona. Los valores por defecto de la tabla son los de
`.env.example`.

| Variable | Para qué sirve | Valor por defecto |
| --- | --- | --- |
| `ENTRA_TENANT_ID` | Tenant de Entra ID | vacío; lo escribe `make entra` |
| `API_CLIENT_ID` | Id de la aplicación de la API | vacío; lo escribe `make entra` |
| `API_CLIENT_SECRET` | Secreto de cliente de la API (client credentials y On-Behalf-Of) | vacío; lo escribe `make entra` |
| `GESTOR_CLIENT_ID` | Id de la aplicación del gestor | vacío; lo escribe `make entra` |
| `WEB_CLIENT_ID` | Id de la aplicación de la SPA | vacío; lo escribe `make entra` |
| `GRUPO_MERCANTIL_ID` | Grupo de seguridad del equipo mercantil | vacío; lo escribe `make entra` |
| `GRUPO_LABORAL_ID` | Grupo de seguridad del equipo laboral | vacío; lo escribe `make entra` |
| `DATABASE_URL` | Conexión a Postgres desde los contenedores | `postgresql://expedientes:expedientes@postgres:5432/expedientes` |
| `GESTOR_URL` | URL del gestor para la API y el worker | `http://gestor:8001` |
| `OLLAMA_URL` | URL de Ollama vista desde los contenedores | `http://host.docker.internal:11434` |
| `CORS_ORIGENES` | Orígenes que admite la API (separados por comas) | `http://localhost:5173` |
| `GESTOR_HOSTS_PERMITIDOS` | Valores de `Host` que acepta el servidor MCP del gestor (protección contra DNS rebinding) | `gestor:8001,localhost:8001,127.0.0.1:8001` |
| `GESTOR_URL_RECURSO` | URL del servidor MCP que el gestor anuncia como recurso protegido | `http://gestor:8001/mcp` |
| `MODELO_LLM` | Modelo de chat de Ollama | `qwen2.5:7b` |
| `MODELO_EMBEDDINGS` | Modelo de embeddings de Ollama | `nomic-embed-text` |
| `UMBRAL_CONFIANZA` | Confianza mínima para que la validación dé por buena una propuesta | `0.9` |
| `PROVEEDOR_IA` | `ollama` o `azure` | `ollama` |
| `AZURE_OPENAI_ENDPOINT` | Endpoint de Azure OpenAI (solo con `azure`) | vacío |
| `AZURE_OPENAI_API_VERSION` | Versión de la API de Azure OpenAI | `2024-10-21` |
| `AZURE_OPENAI_DESPLIEGUE_CHAT` | Nombre del despliegue de chat | vacío |
| `AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS` | Nombre del despliegue de embeddings | vacío |
| `AZURE_CLIENT_ID_IDENTIDAD` | Client id de la identidad gestionada; vacío = `DefaultAzureCredential` | vacío |
| `LANGSMITH_TRACING` | Debe quedar en `false`: ningún texto de expediente sale a terceros | `false` |

> [!NOTE]
> `DATABASE_URL`, `GESTOR_URL` y `OLLAMA_URL` están escritas para verse **desde dentro de Compose**
> (`postgres`, `gestor`, `host.docker.internal`). Desde el host no resuelven; por eso `make datos`,
> `make evals` y los tests las sustituyen. Los valores por defecto de `config.py` son los del host
> (`localhost:5433`, `localhost:8001`, `localhost:11434`).

El frontend tiene sus propias variables `VITE_*`, que escribe `make entra` en `frontend/.env.local` (ver
[Frontend](11-frontend.md)).

## Objetivos del `Makefile`

| Objetivo | Qué hace |
| --- | --- |
| `make arrancar` | `docker compose up -d --build`: construye la imagen del backend y levanta los cinco servicios. |
| `make arrancar-ts` | La misma pila con el gestor en TypeScript en lugar del de Python: `docker compose -f docker-compose.yml -f docker-compose.ts.yml up -d --build`. La imagen del gestor se construye desde el repositorio hermano `expedientes-gestor-ts`, que tiene que estar en `../expedientes-gestor-ts`. Se para con `make parar`. Ver [El gestor en TypeScript](17-gestor-en-typescript.md). |
| `make parar` | `docker compose down`: detiene y quita los contenedores. No borra el volumen de Postgres. |
| `make tests` | Levanta solo Postgres, ejecuta `uv run pytest -q` en `backend/` y `npm test -- --run` en `frontend/`. |
| `make tests-ts` | Levanta Postgres, crea la base `expedientes_test_ts` si falta (`scripts/base-test-ts.sh`), hace `npm ci` en `../expedientes-gestor-ts` si no hay `node_modules` y ejecuta contra esa base la prueba de interoperabilidad con el cliente MCP de Python (`backend/pruebas_interop/interop_gestor_ts.py`). Los tests propios del gestor TS se ejecutan en su repositorio. |
| `make datos` | Desde el host, ejecuta `python -m datos.generar --cargar` contra `localhost:5433` y Ollama en `localhost:11434`: genera los PDF y los JSON, inserta los expedientes y calcula sus embeddings. |
| `make evals` | Carga los datos en la base `expedientes_eval` (con `--subir-como-sistema`, que sube los PDF a la bandeja) y ejecuta `evaluar.py`. Usa Ollama y los grupos `grupo-mercantil-eval` y `grupo-laboral-eval`. Ver [Validación y evaluación](05-validacion-y-evaluacion.md). |
| `make evals-juez` | Lo mismo que `make evals` y, además, un segundo modelo (`gemma3:12b`, en el mismo Ollama) puntúa cada propuesta con una rúbrica. Escribe el bloque `juez` en `evaluaciones/resultado.json`. Necesita haber hecho `ollama pull gemma3:12b`. Ver [El LLM como juez](18-llm-como-juez.md). |
| `make revisar-calibracion` | Enseña una a una las etiquetas de calibración del juez (`backend/datos/juez_calibracion.jsonl`) para aceptarlas (`s`) o corregirlas (`n`). Mientras no estén revisadas, el juez solo informa. |
| `make entra` | Ejecuta `scripts/entra-crear.sh`. |
| `make entra-borrar` | Ejecuta `scripts/entra-borrar.sh`. |
| `make calidad` | Ejecuta la puerta, `scripts/clean_code.sh`. Ver [Calidad, tests y CI](14-calidad-tests-y-ci.md). |

> [!IMPORTANT]
> `make evals` espera una base `expedientes_eval` en el Postgres de Docker. En el repositorio, los scripts
> que crean bases (`backend/sql/init/00_bases.sql` y `scripts/base-test-ts.sh`) crean `expedientes_test` y
> `expedientes_test_ts`, no `expedientes_eval`. Si la base no existe, hay que crearla a mano (por ejemplo,
> `CREATE DATABASE expedientes_eval OWNER expedientes;` desde `psql`).

## Ciclo de trabajo habitual

```mermaid
stateDiagram-v2
    [*] --> Parado
    Parado --> Arrancado: make arrancar
    Arrancado --> ConDatos: make datos
    ConDatos --> Probando: entrar como Ana o Luis
    Probando --> ConDatos: subir y decidir
    ConDatos --> Parado: make parar (conserva datos)
    Parado --> Parado: docker compose down -v (borra la base)
```

1. **Arrancar.** Ollama activo en el host y `make arrancar`. La primera vez tarda por la construcción de la
   imagen y el `npm install` de la web.
2. **Cargar datos.** `make datos` (basta una vez por base; repetirlo actualiza los expedientes, no los
   duplica). Genera 12 PDF ficticios en `backend/datos/pdf/` y los expedientes en
   `backend/datos/expedientes.json`.
3. **Probar con los dos usuarios.** Entrar como Ana y subir un PDF de `backend/datos/pdf/`; mirar la
   bandeja y decidir. Entrar en otra ventana de incógnito como Luis y comprobar que no ve los expedientes
   mercantiles (la pantalla «Mi token» muestra sus grupos y roles). Las contraseñas están en el fichero que
   dejó `make entra`.
4. **Ver los registros.** `docker compose logs -f api worker gestor`.
5. **Parar.** `make parar`. Los datos de Postgres se conservan en el volumen `datos-postgres`.
6. **Reiniciar la base desde cero.** `docker compose down -v` borra también los volúmenes. Al volver a
   arrancar, Postgres ejecuta `backend/sql/init/00_bases.sql` (crea `expedientes_test`) y hay que repetir
   `make datos`.

> [!NOTE]
> `00_bases.sql` solo se ejecuta al crear el volumen. Si el volumen ya existía antes de añadirse ese
> script, `make tests` fallará por falta de la base `expedientes_test`: hay que crearla a mano o reiniciar
> la base como en el paso 6.

## Cambiar entre Ollama y Azure OpenAI

El proveedor se elige con `PROVEEDOR_IA` (ver el [ADR 0005](adr/0005-proveedor-de-ia-intercambiable.md)):

- `ollama` (por defecto): `MODELO_LLM`, `MODELO_EMBEDDINGS` y `OLLAMA_URL`.
- `azure`: hay que rellenar `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DESPLIEGUE_CHAT` y
  `AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS`. Sin clave de API: se autentica con Entra ID.

Con `azure`, el servicio **se niega a arrancar** si en el entorno hay `AZURE_OPENAI_API_KEY` o
`AZURE_OPENAI_AD_TOKEN`, o si falta el endpoint o alguno de los dos despliegues (la comprobación es
`comprobar_config_azure` en `ia_azure.py`). Con `AZURE_CLIENT_ID_IDENTIDAD` vacío se usa
`DefaultAzureCredential`, que en el host toma la sesión de `az`.

```mermaid
flowchart LR
    Ajuste{"PROVEEDOR_IA"}
    Ajuste -->|"ollama"| O["Ollama local<br/>MODELO_LLM y MODELO_EMBEDDINGS"]
    Ajuste -->|"azure"| Z["Comprobación al arrancar<br/>sin claves y con endpoint y despliegues"]
    Z --> Az["Azure OpenAI<br/>token de Entra (identidad gestionada)"]
    O --> V["Vectores de 768 dimensiones"]
    Az --> V
```

Pasos para cambiar:

1. Editar `.env` (`PROVEEDOR_IA` y las `AZURE_*`).
2. Recrear los contenedores con `make arrancar`: Compose lee `.env` al crearlos.
3. Volver a cargar los datos (`make datos` con las mismas variables en el entorno), porque los embeddings
   de un modelo no valen para el otro, aunque ambos producen 768 dimensiones.

> [!WARNING]
> `docker-compose.yml` no monta las credenciales de `az` dentro de los contenedores. Con
> `PROVEEDOR_IA=azure` en local, `DefaultAzureCredential` dentro de un contenedor puede no encontrar una
> identidad. Lo habitual es probar Azure OpenAI desde el host o en el despliegue de Azure
> ([Despliegue en Azure](13-despliegue-en-azure.md)), donde actúa la identidad gestionada.

## Problemas frecuentes

| Síntoma | Causa | Solución |
| --- | --- | --- |
| `make arrancar` falla con «port is already allocated» o similar | Otro proceso usa el 5173, 8001, 8010 o 5433. | Cerrar ese proceso. Compose publica en esos puertos fijos y Vite está configurado con `strictPort`, así que no cambian solos. |
| «Cannot connect to the Docker daemon» | Docker no está arrancado. | Abrir Docker Desktop (o iniciar el servicio) y repetir. |
| Los documentos acaban en «Error» (falla el embedding de la búsqueda) o llegan a revisión con el aviso «El modelo no ha devuelto una propuesta válida» (falla el modelo de chat), o `make datos` falla al embeber | Ollama no está en marcha o faltan los modelos. | `ollama serve` y `ollama pull qwen2.5:7b` y `ollama pull nomic-embed-text`. Comprobar `OLLAMA_URL`. |
| `make datos` falla con un error de conexión a la base | Se ejecutó `python -m datos.generar` a mano con el `.env`, cuyo `DATABASE_URL` apunta a `postgres:5432`, un nombre que solo existe dentro de Compose. | Usar `make datos`, que fija `DATABASE_URL` en `localhost:5433` y `OLLAMA_URL` en `localhost:11434`. |
| `make datos` termina con «Faltan en el entorno los grupos» | `GRUPO_MERCANTIL_ID` o `GRUPO_LABORAL_ID` están vacíos en `.env`. | Ejecutar `make entra`. |
| El login pide más pasos (MFA) o consentimiento | `entra-crear.sh` concede el consentimiento de administrador a los permisos de la SPA, de modo que no debería pedir consentimiento. El MFA depende de la política de seguridad del tenant, que el repositorio no configura. | Usar un tenant de pruebas sin MFA obligatorio o completar el MFA con los usuarios de prueba. Si falta el consentimiento, volver a ejecutar `make entra` (es idempotente). |
| La API responde 401, o el archivado falla al pedir el token OBO | Token caducado, o el secreto de cliente de la API (30 días) ha caducado. | La web renueva el token en silencio y, si Entra ID lo exige, redirige al login. Si el que ha caducado es el secreto, `make entra` crea uno nuevo (reutiliza el actual mientras le queden más de 7 días). Después, `make arrancar` para que los contenedores lean el `.env`. |
| Un usuario ve «Este documento espera la revisión de un abogado…» | No tiene el rol `Abogado` o no pertenece al grupo del documento. | Revisar «Mi token». `make entra` asigna el rol a Ana y Luis. |
| `make tests` falla por no encontrar `expedientes_test` | El volumen de Postgres es anterior a `00_bases.sql`. | Crear la base a mano o reiniciar con `docker compose down -v`. |

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [Makefile](../Makefile) | Los objetivos `arrancar`, `arrancar-ts`, `parar`, `tests`, `tests-ts`, `datos`, `evals`, `evals-juez`, `revisar-calibracion`, `entra`, `entra-borrar` y `calidad`. |
| [docker-compose.yml](../docker-compose.yml) | Los cinco servicios, los puertos en `127.0.0.1` y los volúmenes. |
| [docker-compose.ts.yml](../docker-compose.ts.yml) | Sustituye el servicio `gestor` por el de TypeScript, construido desde `../expedientes-gestor-ts` (`make arrancar-ts`). |
| [.env.example](../.env.example) | Plantilla de variables de entorno. |
| [backend/Dockerfile](../backend/Dockerfile) | Imagen común del gestor, la API y el worker. |
| [backend/pyproject.toml](../backend/pyproject.toml) | Dependencias de Python y configuración de ruff y pytest. |
| [backend/src/expedientes/config.py](../backend/src/expedientes/config.py) | La clase `Ajustes` y los valores por defecto. |
| [backend/src/expedientes/ia_azure.py](../backend/src/expedientes/ia_azure.py) | `comprobar_config_azure` y la credencial de Azure. |
| [backend/sql/init/00_bases.sql](../backend/sql/init/00_bases.sql) | Crea la base `expedientes_test` al inicializar el volumen. |
| [scripts/base-test-ts.sh](../scripts/base-test-ts.sh) | Crea la base `expedientes_test_ts` de la prueba de interoperabilidad si no existe. |
| [backend/datos/generar.py](../backend/datos/generar.py) | Generación de PDF y datos ficticios; `--cargar` y `--subir-como-sistema`. |
| [backend/evaluar.py](../backend/evaluar.py) | Evaluación del agente. |
| [evaluaciones/README.md](../evaluaciones/README.md) | Cómo leer `resultado.json`. |
| [scripts/entra-crear.sh](../scripts/entra-crear.sh) | Alta idempotente de aplicaciones, grupos y usuarios en Entra ID. |

<!-- navegacion -->

---

[← 11. Frontend](11-frontend.md) · [Índice](README.md) · [13. Despliegue en Azure →](13-despliegue-en-azure.md)

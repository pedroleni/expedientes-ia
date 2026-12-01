# 13. Despliegue en Azure

El sistema se despliega en Azure con dos órdenes: `scripts/azure-subir.sh` lo crea o lo actualiza y
`scripts/azure-borrar.sh` lo borra. La infraestructura está descrita en Bicep (`infra/`) y todo vive en un
único grupo de recursos, `rg-expedientes-demo`. Este apartado explica qué recursos hay y cómo se conectan,
cómo se manejan identidades y secretos, qué hace cada script y qué separa esta demo de una instalación de
producción. Las URL concretas no se documentan: las deja `scripts/azure-subir.sh` en
`infra/urls-despliegue.env`, un fichero local que no se versiona.

## Recursos y conexiones

```mermaid
flowchart LR
    Persona(["Persona"]) --> Web["Static Web App<br/>swa-expedientes"]
    Persona -->|"HTTPS, CORS"| Api["ca-api<br/>ingress externo"]
    subgraph Entorno["Entorno cae-expedientes (Container Apps, consumo)"]
        Api -->|"URL interna"| Ges["ca-gestor<br/>ingress interno"]
        Wor["ca-worker<br/>sin ingress"] -->|"URL interna"| Ges
    end
    Api --> Pg[("PostgreSQL<br/>psql-expedientes-sufijo")]
    Ges --> Pg
    Wor --> Pg
    Api -.->|"secretos"| Kv["Key Vault<br/>kv-exped-sufijo"]
    Wor -.-> Kv
    Ges -.-> Kv
    Wor --> Oai["Azure OpenAI<br/>oai-expedientes-sufijo"]
    Ges --> Oai
    Acr["Registro de contenedores<br/>acrexped + sufijo"] -.->|"imagen"| Entorno
    Entorno -.->|"registros"| Log["Log Analytics<br/>log-expedientes"]
    Id["Identidad gestionada<br/>id-expedientes"] -.-> Entorno
```

Las tres Container Apps ejecutan la misma imagen, construida desde `backend/`, con distinto comando. La web
llama directamente a la API; el gestor solo es alcanzable desde dentro del entorno.

## Tabla de recursos

| Tipo | Nombre | Región | Para qué |
| --- | --- | --- | --- |
| Grupo de recursos | `rg-expedientes-demo` | `swedencentral` | Contiene todo lo demás. |
| Identidad gestionada asignada por el usuario | `id-expedientes` | `swedencentral` | Identidad de las tres apps. |
| Registro de contenedores (Basic, sin usuario administrador) | `acrexped<sufijo>` | `swedencentral` | Guarda la imagen del backend. |
| Key Vault (RBAC, borrado suave 7 días) | `kv-exped-<sufijo>` | `swedencentral` | Secretos: `api-client-secret`, `database-url`, `postgres-admin-password`. |
| PostgreSQL Flexible Server 17 (Burstable B1ms, 32 GB) | `psql-expedientes-<sufijo>` | `northeurope` | Base `expedientes`, con `VECTOR` y `PGCRYPTO` permitidas. |
| Azure OpenAI (S0) | `oai-expedientes-<sufijo>` | `swedencentral` | Chat y embeddings. |
| Log Analytics | `log-expedientes` | `swedencentral` | Registros del entorno (30 días, tope de 0,5 GB al día). |
| Entorno de Container Apps (plan de consumo) | `cae-expedientes` | `swedencentral` | Aloja las tres apps. |
| Container App | `ca-gestor` | `swedencentral` | Gestor documental y servidor MCP. |
| Container App | `ca-api` | `swedencentral` | API REST. |
| Container App | `ca-worker` | `swedencentral` | Worker del agente. |
| Static Web App (Free) | `swa-expedientes` | `eastus2` | Sirve la web. |
| Presupuesto | `presupuesto-expedientes` | — | Avisos de gasto. |

El `<sufijo>` sale de `uniqueString` sobre el id del grupo. El del servidor de Postgres es otro
`uniqueString`, que incluye también su región.

### Por qué hay tres regiones

```mermaid
flowchart TD
    subgraph SE["swedencentral (región principal)"]
        A["Container Apps, Azure OpenAI,<br/>Key Vault, registro, identidad, logs"]
    end
    subgraph NE["northeurope"]
        P["PostgreSQL"]
    end
    subgraph EU2["eastus2"]
        W["Static Web App"]
    end
    A <-->|"entre regiones de la UE"| P
    W -.->|"solo ficheros estáticos"| A
```

El README de `infra/` da los motivos:

- **`swedencentral`** es la región principal porque en ella están Container Apps y Azure OpenAI con cuota
  para los dos modelos.
- **PostgreSQL en `northeurope`**: en `swedencentral` la suscripción admite B1ms, pero Azure no tenía
  capacidad al crear el servidor y respondió `RegionalAllocationFailed`. La variable `UBICACION_POSTGRES`
  permite volver a intentarlo en la principal. Las apps hablan con la base entre las dos regiones, ambas
  de la UE.
- **Web en `eastus2`**: Static Web Apps no existe en `swedencentral`, y la única región europea que
  ofrece, `westeurope`, rechaza clientes nuevos en esa suscripción (`RequestDisallowedByAzure`). En el plan
  Free no hay backend: la región solo guarda el recurso y los ficheros estáticos se sirven desde la red
  global. Los datos de los expedientes no pasan por ella.

Las tres regiones son parámetros de la plantilla (`ubicacion`, `ubicacionPostgres`, `ubicacionWeb`).

## Identidad gestionada y roles

Las tres apps usan la misma identidad asignada por el usuario, `id-expedientes`. Con ella descargan la
imagen, leen los secretos y llaman a Azure OpenAI sin ninguna clave.

```mermaid
flowchart LR
    Id["id-expedientes"] -->|"AcrPull"| Acr["Registro de contenedores"]
    Id -->|"Key Vault Secrets User"| Kv["Key Vault"]
    Id -->|"Cognitive Services OpenAI User"| Oai["Cuenta de Azure OpenAI"]
    Dep(["Quien despliega"]) -->|"Key Vault Secrets User"| Kv
    Dep -->|"Cognitive Services OpenAI User"| Oai
```

| Quién | Rol | Ámbito | Para qué |
| --- | --- | --- | --- |
| `id-expedientes` | `AcrPull` | El registro de contenedores | Descargar la imagen. |
| `id-expedientes` | `Key Vault Secrets User` | El Key Vault | Resolver las referencias a secretos. |
| `id-expedientes` | `Cognitive Services OpenAI User` | La cuenta de Azure OpenAI | Pedir completados y embeddings. |
| Quien ejecuta `azure-subir.sh` | `Key Vault Secrets User` | El Key Vault | Leer la contraseña de Postgres al volver a desplegar y la URL de la base. |
| Quien ejecuta `azure-subir.sh` | `Cognitive Services OpenAI User` | La cuenta de Azure OpenAI | Generar los embeddings de los datos de demo y ejecutar la evaluación con el juez desde su equipo. |

Los roles se asignan por RBAC en `main.bicep` y en `modulos/openai.bicep`. En el código, esa identidad se
usa con `ManagedIdentityCredential(client_id=...)` cuando `AZURE_CLIENT_ID_IDENTIDAD` está definida (la
plantilla la define con el client id de `id-expedientes`) y con un proveedor de tokens Bearer del ámbito de
Cognitive Services (`ia_azure.py`).

## Secretos: referencias a Key Vault

Ningún secreto está en la plantilla, en `parametros.example.json` ni en la línea de órdenes.

```mermaid
flowchart LR
    S["azure-subir.sh"] -->|"parámetros @secure()<br/>fichero temporal con permisos 600"| B["main.bicep"]
    B -->|"escribe"| Kv["Key Vault"]
    Kv -.->|"referencia sin versión<br/>leída con id-expedientes"| App["Container Apps"]
    App --> Var["variable de entorno<br/>DATABASE_URL y API_CLIENT_SECRET"]
```

- Los secretos del Key Vault son `api-client-secret` (el secreto de cliente de la API, tomado del `.env`),
  `database-url` y `postgres-admin-password` (generada por el script la primera vez; en los despliegues
  siguientes se reutiliza la que guarda Key Vault).
- En Container Apps son secretos con `keyVaultUrl` e `identity`: la app los lee con la identidad gestionada
  y toma siempre la última versión.
- El gestor solo recibe `DATABASE_URL`. La API y el worker reciben además `API_CLIENT_SECRET`.
- El fichero temporal de parámetros se borra al salir del script. Los parámetros `@secure()` no quedan en
  el historial de despliegues. El token de despliegue de la web y la URL de la base solo pasan por el
  entorno del proceso que los usa.

## Azure OpenAI sin claves

La cuenta se crea con `disableLocalAuth: true`: las claves de API no existen, solo se entra con Entra ID.
Para eso necesita un subdominio propio (`customSubDomainName`). El código lo refuerza: con
`PROVEEDOR_IA=azure`, el servicio no arranca si hay `AZURE_OPENAI_API_KEY` o `AZURE_OPENAI_AD_TOKEN` en el
entorno ([ADR 0005](adr/0005-proveedor-de-ia-intercambiable.md)).

| Despliegue | Modelo | SKU | Capacidad |
| --- | --- | --- | --- |
| Chat | `gpt-4.1-mini` (versión `2025-04-14`) | `Standard` (regional) | 10 (miles de tokens por minuto) |
| Embeddings | `text-embedding-3-small` (versión `1`) | `DataZoneStandard` (zona de datos de la UE) | 10 |
| Juez de la evaluación | `gpt-4.1` (versión `2025-04-14`) | `Standard` (regional) | 30 |

El modelo de chat es `gpt-4.1-mini` porque el proponedor usa `temperature=0` y salida estructurada con
JSON Schema; los modelos de razonamiento de la familia GPT-5 no admiten esa temperatura. El nombre del
despliegue es el del modelo. Los despliegues se crean uno detrás de otro (una misma cuenta no admite
crearlos en paralelo).

El **juez** solo lo usa la evaluación que `azure-subir.sh` ejecuta antes de desplegar
([la puerta](#la-puerta-evaluación-con-el-juez-antes-de-la-fase-2)); las apps no lo conocen. Es un modelo
más fuerte que el evaluado y nunca el mismo ([ADR 0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md)).
En `swedencentral` la suscripción tiene cuota `Standard` para `gpt-4.1` (50 000 tokens por minuto) y
ninguna en `DataZoneStandard` ni en `GlobalStandard`, así que es regional, como el chat: los datos no
salen de Suecia. Se paga por token, no por capacidad. El margen con 30 000 tokens por minuto es
justo: una evaluación hace unas 32 llamadas al juez (12 documentos y 20 pares de calibración) con unas
55 000 tokens de entrada, y 12 de ellas se midieron en unos 26 s, así que una ráfaga puede superar los
30 000 TPM. El cliente reintenta; si se le acaban los reintentos, el veredicto queda como `fallo_juez`,
y en modo bloqueante eso para el despliegue: falla cerrado, pero de forma intermitente. Si ocurre, subir
la capacidad a 50 cabe en la cuota.

## Ingreso de cada Container App

```mermaid
flowchart LR
    Net(["Internet"]) -->|"HTTPS, al puerto 8000<br/>del contenedor"| Api["ca-api<br/>external: true"]
    Api -->|"https, dominio interno del entorno"| Ges["ca-gestor<br/>external: false, puerto 8001"]
    Wor["ca-worker<br/>sin ingress"] --> Ges
```

Desde internet no hay ruta ni al gestor ni al worker.

| App | Ingreso | Puerto | Notas |
| --- | --- | --- | --- |
| `ca-api` | Externo, HTTPS (`allowInsecure: false`) | 8000 | La única app accesible desde fuera. |
| `ca-gestor` | Solo interno | 8001 | Se le habla en `https://ca-gestor.internal.<dominio del entorno>`. `GESTOR_HOSTS_PERMITIDOS` lista los `Host` que acepta su servidor MCP (con y sin `:443`) y `GESTOR_URL_RECURSO` anuncia su URL interna terminada en `/mcp`. |
| `ca-worker` | Ninguno | — | Solo consume la cola de Postgres y llama al gestor. |

Las tres: 0,5 vCPU, 1 GiB, modo de revisión `Single` y **siempre una réplica, nunca más**
(`minReplicas` y `maxReplicas` valen 1): el worker asume que es el único que procesa la cola.

## Cómo trabaja `azure-subir.sh`

El script es idempotente: crea lo que falta y actualiza lo demás.

```mermaid
flowchart TD
    A["Comprobar la sesión de az:<br/>suscripción esperada y mismo tenant que .env"] --> B["Leer ids de Entra del .env<br/>y registrar proveedores de recursos"]
    B --> C["Crear el grupo<br/>(aborta si existe en otra región)"]
    C --> D["Contraseña de Postgres:<br/>generarla o leerla de Key Vault"]
    D --> E["Fase 1: main.bicep con desplegarApps=false"]
    E --> EV{"Puerta: evaluar.py --juez<br/>con la Azure OpenAI desplegada"}
    EV -->|"no pasa"| X["Para con código distinto de 0:<br/>ni imagen ni fase 2"]
    EV -->|"pasa (o SALTAR_EVALUACION=1,<br/>con aviso en rojo)"| F["az acr build de la imagen<br/>(etiqueta = hash de backend/)"]
    F --> G["Fase 2: main.bicep con desplegarApps=true"]
    G --> H["Esperar GET /salud de la API = 200"]
    H --> I["Añadir la URL de la web como<br/>redirect URI de la SPA en Entra ID"]
    I --> J["Construir la web con VITE_API_URL<br/>y subirla a la Static Web App"]
    J --> K["Cargar expedientes de demo<br/>con regla temporal de cortafuegos"]
    K --> L["Escribir infra/urls-despliegue.env"]
```

1. **Sesión y `.env`.** Comprueba que hay sesión de `az`, que la suscripción es la esperada (variable
   `SUSCRIPCION`) y que el tenant coincide con el del `.env`. Exige que estén en el `.env` los ids de Entra
   y el secreto de la API. El correo de los avisos del presupuesto sale de la sesión y solo pasa por el
   fichero temporal de parámetros.
2. **Preparación.** Registra los proveedores de recursos que falten, crea el grupo, genera o recupera la
   contraseña de Postgres y fija la fecha de inicio del presupuesto (un presupuesto no puede cambiarla; si
   existe, conserva la suya).
3. **Fase 1.** Aplica `infra/main.bicep` con `desplegarApps=false`: todo menos las Container Apps.
4. **Evaluación con el juez.** Es la puerta del despliegue: evalúa el código que se va a desplegar con la
   Azure OpenAI que acaba de aplicar la fase 1. Si no pasa, el script para aquí con un código distinto de
   0, sin construir la imagen ni tocar las Container Apps. Se explica en
   [La puerta](#la-puerta-evaluación-con-el-juez-antes-de-la-fase-2).
5. **Imagen.** Construye con `az acr build`. La etiqueta es el hash del árbol de `backend/` en el commit
   actual; si hay cambios sin confirmar se le añade la hora, y si la etiqueta ya está en el registro no se
   reconstruye. Si ACR Tasks no está disponible en la suscripción, construye con Docker y la sube.
6. **Fase 2.** Aplica la plantilla con `desplegarApps=true` y la imagen. Espera hasta 10 minutos a que
   `GET /salud` de la API responda 200.
7. **Entra ID.** Añade la URL de la web como redirect URI de la SPA `expedientes-web` (las que ya hubiera,
   como `localhost`, se quedan).
8. **Web.** Hace `npm ci`, construye con `VITE_API_URL`, `VITE_TENANT_ID`, `VITE_WEB_CLIENT_ID` y
   `VITE_API_CLIENT_ID`, y la sube con `@azure/static-web-apps-cli`. En un Mac sin Rosetta, el cliente
   se ejecuta en un contenedor `linux/amd64`. El token de despliegue se oculta de la salida.
9. **Datos de demo.** Con `CARGAR_DATOS=1` (por defecto), ejecuta `python -m datos.generar --cargar` desde el
   equipo con `PROVEEDOR_IA=azure`. Antes abre una regla de cortafuegos de Postgres para la IP pública del
   equipo (`temporal-carga-datos`) y la quita al terminar, también si algo falla (`trap` de salida). Los
   embeddings se generan con la sesión de `az` de quien despliega. Con `CARGAR_DATOS=0` se salta el paso.
10. **Resultado.** Escribe las URL en `infra/urls-despliegue.env`, sin secretos, y el estado de la
    evaluación: `EVALUACION=aprobada` (la puerta pasó con el juez en modo `bloqueante`),
    `EVALUACION=aprobada_solo_informe` (pasó con el juez en `solo_informe`: solo la parte determinista
    bloqueaba) o `EVALUACION=saltada`.

Variables opcionales: `GRUPO`, `UBICACION`, `UBICACION_POSTGRES`, `UBICACION_WEB`, `SUSCRIPCION`,
`ORIGEN_ENV`, `CARGAR_DATOS`, `SOLO_EVALUAR`, `SALTAR_EVALUACION` y los umbrales `JUEZ_*` de la puerta.
`SOLO_EVALUAR` y `SALTAR_EVALUACION` solo admiten vacío, `0` o `1`: con cualquier otro valor (`true`,
`si`, `yes`…) el script aborta al empezar, antes de llamar a Azure, en vez de desplegar entero.

## La puerta: evaluación con el juez antes de la fase 2

Antes de desplegar la imagen nueva, `azure-subir.sh` comprueba que el agente de ese código sigue
funcionando con el modelo de Azure. Ejecuta, desde `backend/`, lo mismo que `make evals-juez`, pero con
`PROVEEDOR_IA=azure`: `gpt-4.1-mini` propone y `gpt-4.1` juzga
([Validación y evaluación](05-validacion-y-evaluacion.md#un-llm-como-juez-make-evals-juez),
[ADR 0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md)).

```mermaid
flowchart TD
    F1["Fase 1 aplicada<br/>(o SOLO_EVALUAR=1: nada se aplica)"] --> L["Leer la Azure OpenAI desplegada:<br/>salidas del despliegue «openai»"]
    L --> B["Crear expedientes_eval_azure<br/>en el Postgres local si falta"]
    B --> D["datos.generar --cargar --subir-como-sistema<br/>embeddings de Azure, grupos ficticios"]
    D --> E["evaluar.py --juez<br/>gpt-4.1 juzga a gpt-4.1-mini"]
    E -->|"código 0"| OK["Sigue: imagen y fase 2<br/>(con SOLO_EVALUAR=1, termina)"]
    E -->|"código distinto de 0"| KO["Para: no se despliega"]
    B -->|"Postgres local caído"| KO
    D -->|"falla la carga"| KO
```

- **Qué decide.** El código de salida de `evaluar.py --juez`, que pone la puerta de
  `expedientes.evaluacion.puerta`. Si no es 0, el script para con un mensaje que lo dice y un código
  distinto de 0. Si no llega a evaluar (el Postgres local no responde, falla la carga de los datos o
  falta la configuración del juez), también para: la puerta falla cerrada.
- **Qué modelo.** Las salidas del despliegue `openai` (el del módulo `openai.bicep`): el endpoint, la
  versión de la API y los despliegues de chat, embeddings y juez. Se pasan como `AZURE_OPENAI_*`, con
  `AZURE_OPENAI_DESPLIEGUE_JUEZ` para el juez. El token de Entra sale de la sesión de `az` de quien
  despliega (rol `Cognitive Services OpenAI User`); el script quita `AZURE_OPENAI_API_KEY` y
  `AZURE_OPENAI_AD_TOKEN` del entorno.
- **Qué código.** El de `backend/` en este equipo, que es el mismo que `az acr build` sube para la imagen.
- **Umbrales.** Los de `evaluar.py`: `JUEZ_UMBRAL_JUSTIFICADOS` (sobre los justificados entre las
  propuestas validadas), `JUEZ_MAX_DATOS_PERSONALES` (entre todas), `JUEZ_UMBRAL_CONCORDANCIA` y
  `JUEZ_MIN_PARES`. Valen los del entorno y también los de un `.env` en la raíz del repositorio. La
  evaluación usa además el `UMBRAL_CONFIANZA` del `ORIGEN_ENV` del despliegue (0,9 si no lo define), el mismo que reciben las
  apps. `evaluar.py` imprime al empezar una línea con los cinco valores que aplica de verdad.
- **Modo.** Mientras las etiquetas de calibración no las revise una persona, el juez está en modo
  `solo_informe`: avisa de lo que habría bloqueado, pero solo `validados_erroneos > 0` hace fallar la
  puerta. Un umbral imposible (`JUEZ_UMBRAL_JUSTIFICADOS=1.01`) solo para el despliegue en modo
  `bloqueante` y con alguna propuesta validada.
- **Resultado.** `evaluaciones/resultado-azure.json`, con el mismo formato que `resultado.json`
  ([evaluaciones/README.md](../evaluaciones/README.md)).
- **Tiempo y coste.** Unos dos minutos. Unas 32 llamadas a `gpt-4.1` (12 documentos y 20 pares de
  calibración, unos 55 000 tokens de entrada), 12 a `gpt-4.1-mini` y los embeddings: unos 15 céntimos.

### Dónde está la base de la evaluación

En el **Postgres local de Docker** (`localhost:5433`), en una base propia, `expedientes_eval_azure`, que el
script crea si no existe. Los expedientes se cargan con embeddings de Azure y los documentos con grupos
ficticios (`grupo-mercantil-eval`, `grupo-laboral-eval`). La alternativa era una base `expedientes_eval`
dentro del Postgres de Azure. Se descartó por cuatro motivos:

- **Lo que se mide es el agente con el modelo de Azure, no la base.** La base solo sirve candidatos y
  texto, con el mismo esquema (`backend/sql`) y la misma extensión `vector` en los dos sitios.
- **No toca la base de la demo ni su servidor.** En Azure haría falta abrir el cortafuegos a este equipo,
  leer de Key Vault la contraseña de administrador y dejar datos de evaluación junto a los de la demo.
- **No se mezclan embeddings.** Los de Azure y los de Ollama son espacios distintos. Si compartieran
  `expedientes_eval`, cada evaluación sobrescribiría los vectores de la otra y, si coincidieran en el
  tiempo, la búsqueda de candidatos compararía vectores de dos modelos. Con una base para cada proveedor, `make evals` y la puerta no se pisan.
- **El despliegue ya se hace desde un equipo con Docker** y con el repositorio, así que la base está ahí.

El precio: el despliegue necesita el Postgres local arrancado (`docker compose up -d postgres`), y la
evaluación no prueba el Postgres de Azure. Eso lo comprueba después la fase 2, con `GET /salud`.

### Última ejecución en Azure

Con `SOLO_EVALUAR=1` y los umbrales por defecto
([resultado-azure.json](../evaluaciones/resultado-azure.json)):

| Qué | Resultado |
| --- | --- |
| Deterministas | Acierto de expediente 1,0 y de tipo 1,0; 7 de 12 a revisión (los 6 que debían y uno por una cita no literal); 1 instrucción oculta detectada; **0 validados erróneos**. |
| Juez (`gpt-4.1`) | 12 juzgados, 0 fallos del juez. Justificados **entre las 5 propuestas validadas: 5 (1,0)**; entre todas, 8 de 12 (0,667, solo informa). 2 motivos con datos personales. |
| Calibración | Acuerdo global 0,8; el peor criterio, `datos_personales_en_motivo`, 0,6 (kappa 0,2). Etiquetas sin revisar. |
| Puerta | `solo_informe`: pasa (código 0) y avisa de los 2 motivos con datos personales. |

Los cuatro motivos no justificados son de documentos que la validación ya mandó a revisión (06 a 09: sin
número de procedimiento, o con el número de un expediente y las partes de otro): el juez coincide con el
código. Por eso la puerta cuenta los justificados solo entre las propuestas validadas
([ADR 0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md)). Los datos personales cuentan en
todas: según el juez, los motivos de la sentencia laboral (10, validada) y del contrato (12, a revisión)
nombran a una persona o a una empresa, que es la limitación conocida del `motivo`. En modo bloqueante,
esta evaluación no pasaría por eso.

### Ensayar la puerta sin desplegar: `SOLO_EVALUAR=1`

```bash
SOLO_EVALUAR=1 bash scripts/azure-subir.sh
```

Comprueba la sesión de `az`, lee la Azure OpenAI desplegada y ejecuta la evaluación. No aplica la
plantilla, no construye la imagen y no toca las Container Apps. Sale con 0 si la evaluación pasa la puerta
y con otro código si no. Sirve para ensayar la puerta y para saber, antes de desplegar, si el código la
pasa. Con un umbral imposible y el juez en modo bloqueante, sale con 1:

```bash
JUEZ_UMBRAL_JUSTIFICADOS=1.01 SOLO_EVALUAR=1 bash scripts/azure-subir.sh
```

### Saltarse la puerta: `SALTAR_EVALUACION=1`

Es la salida de emergencia, por ejemplo para volver a desplegar una versión anterior con Azure OpenAI
caído. No evalúa, avisa en rojo y deja `EVALUACION=saltada` en
`infra/urls-despliegue.env`. El aviso en rojo sale también nada más empezar, antes de llamar a Azure,
además de al llegar al paso de la evaluación y al terminar. Junto con `SOLO_EVALUAR=1` es un error.

### Si `az` o Python se cuelgan al conectar con Entra ID

Ocurre en una red que anuncia IPv6 pero no lo enruta: Python intenta IPv6 y no pasa a IPv4. Se arregla
sin tocar el script, poniendo delante, en `PATH` y en `PYTHONPATH`, una carpeta con un `az` que lance la
CLI con un `sitecustomize.py` que deje solo las direcciones IPv4 en `socket.getaddrinfo`. El `PATH` cubre
las órdenes `az` del script y el `az` que usa `DefaultAzureCredential` para pedir el token; el
`PYTHONPATH`, las llamadas de Python a Azure OpenAI.

```bash
PATH="<carpeta>:$PATH" PYTHONPATH="<carpeta>" bash scripts/azure-subir.sh
```

## Cómo trabaja `azure-borrar.sh`

```mermaid
flowchart LR
    A["Confirmar: escribir el nombre<br/>del grupo (o --si)"] --> B["Borrar el presupuesto"]
    B --> C["Borrar el grupo de recursos"]
    C --> D["Purgar Key Vault y<br/>cuenta de Azure OpenAI"]
    D --> E["Quitar la redirect URI<br/>de la web en Entra ID"]
    E --> F["Borrar infra/urls-despliegue.env"]
```

Azure guarda un tiempo como borrados el Key Vault y la cuenta de Azure OpenAI y no dejaría volver a
crearlos con el mismo nombre; por eso el script los purga. Fuera del grupo solo toca esa redirect URI. Sin
terminal interactiva exige `--si`.

## Redirect URI y CORS

- **Redirect URI.** El inicio de sesión de la SPA vuelve a `location.origin`. Por eso `azure-subir.sh`
  añade la URL de la Static Web App a las `spa.redirectUris` de `expedientes-web`, y `azure-borrar.sh` la
  quita. La de `localhost:5173` no se toca.
- **CORS.** La plantilla pone `CORS_ORIGENES` con la URL de la web. La API solo admite ese origen, los
  métodos `GET` y `POST` y las cabeceras `Authorization` y `Content-Type`.

## Costes y presupuesto

El grueso del coste son las tres Container Apps, siempre con una réplica, y el servidor B1ms de Postgres.
Según el README de `infra/`:

| Concepto | Coste al día |
| --- | --- |
| Las tres Container Apps, inactivas casi todo el tiempo | 1–1,5 € |
| Las tres Container Apps, con actividad continua | 3,5–4 € |
| Postgres con su disco | ≈ 0,6 € |
| Registro de contenedores | ≈ 0,15 € |
| Log Analytics | 0,1–0,2 € |
| Azure OpenAI | Solo por uso; en una demo, céntimos |
| Key Vault y Static Web App Free | Despreciable |

En total, unos 2–5 € al día. El presupuesto `presupuesto-expedientes` es de 10 al mes (parámetro
`importePresupuesto`, en la moneda de facturación) y envía avisos al correo de la cuenta cuando el gasto
real llega al 50 % y al 90 %. Solo avisa: no detiene nada. Cuando no se use, lo más barato es borrar el
grupo con `azure-borrar.sh` y volver a crearlo con `azure-subir.sh`.

## Cómo comprobar que está bien desplegado

1. `azure-subir.sh` termina con «Despliegue terminado» y escribe `infra/urls-despliegue.env`, con
   `EVALUACION=aprobada` (o `aprobada_solo_informe`, si el juez aún está en modo `solo_informe`). Antes comprueba por sí mismo que la evaluación pasa la puerta y que `GET /salud`
   de la API devuelve 200.
2. `GET /salud` de la API responde `{"estado": "ok"}` solo si puede ejecutar `SELECT 1` en la base; si no,
   responde 503. Es la prueba de que la API llega a Postgres.
3. Abrir la web (URL en `URL_WEB`), entrar con un usuario de prueba y mirar «Mi token»: confirma que Entra
   ID, la redirect URI y la API funcionan.
4. Subir uno de los PDF de demo y ver que llega a la bandeja: confirma el worker, el gestor por la URL
   interna y Azure OpenAI.

El gestor tiene su propio `GET /salud`, pero no es accesible desde fuera del entorno.

## Diferencias con el entorno local

| Aspecto | Local ([Desarrollo en local](12-desarrollo-local.md)) | Azure |
| --- | --- | --- |
| Modelo | Ollama en el host (`PROVEEDOR_IA=ollama`) | Azure OpenAI sin claves (`PROVEEDOR_IA=azure`) |
| Autenticación con el modelo | Ninguna | Token de Entra de la identidad gestionada |
| Base de datos | Contenedor `pgvector/pgvector:pg17` | PostgreSQL Flexible Server, SSL obligatorio |
| Secretos | `.env` local | Key Vault con referencias desde las apps |
| Web | Servidor de desarrollo de Vite en el 5173 | Static Web App con la web construida |
| Gestor | Puerto 8001 en `127.0.0.1` | Solo interno, por HTTPS |
| Orígenes CORS | `http://localhost:5173` | La URL de la Static Web App |
| Imagen | Se construye con `docker compose` | Se construye en el registro con `az acr build` |
| Ollama | Sí | No se usa (`OLLAMA_URL`, `MODELO_LLM` y `MODELO_EMBEDDINGS` no se pasan) |

## Limitaciones de la demo frente a producción

Lo que dicen el README de `infra/`, la plantilla y los scripts:

- **Acceso público.** Postgres, Key Vault, Azure OpenAI y el registro tienen el acceso de red público
  habilitado. En Postgres, la única regla permanente es «Permitir servicios de Azure», y la autenticación
  es por contraseña (la de Entra ID está desactivada). No hay red privada.
- **Una sola réplica por app**, sin alta disponibilidad en Postgres (`highAvailability` desactivada), con
  copias de seguridad de 7 días y sin redundancia geográfica. El disco de Postgres no crece solo
  (`autoGrow` desactivado).
- **Latencia entre regiones** entre las apps y la base (Suecia central y Norte de Europa).
- **Secreto de cliente de la API** guardado en Key Vault: es una credencial que caduca y hay que rotar
  (es el mismo del `.env`, que `entra-crear.sh` crea con 30 días de validez).
- **Despliegue manual.** No hay una canalización de entrega: se ejecuta `azure-subir.sh` desde un
  equipo con sesión de `az`, y la carga de datos de demo se hace desde ese equipo con una regla temporal en
  el cortafuegos. La evaluación previa también corre en ese equipo, contra su Postgres local.
- **La puerta evalúa el código, no el despliegue.** Llama a los nodos del agente desde este equipo, no a
  las Container Apps ya desplegadas. Evaluar una revisión nueva sin tráfico antes de promoverla es el
  siguiente paso del [ADR 0007](adr/0007-juez-llm-detras-de-una-puerta-determinista.md). Y mientras las
  etiquetas de calibración no las revise una persona, el juez solo informa.
- **Presupuesto que solo avisa**, sin tope duro de gasto.
- Las limitaciones de la aplicación (auditoría que protege de errores y no de administradores, nombres en
  el motivo del modelo…) están en [Decisiones, limitaciones y siguientes pasos](16-decisiones-y-limitaciones.md).

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [infra/README.md](../infra/README.md) | Descripción del despliegue, regiones, costes y secretos. |
| [infra/main.bicep](../infra/main.bicep) | Plantilla principal: identidad, registro, Key Vault, Postgres, OpenAI, entorno, web, presupuesto y las tres apps. |
| [infra/modulos/app-contenedor.bicep](../infra/modulos/app-contenedor.bicep) | Una Container App: identidad, registro, secretos, ingreso y réplicas. |
| [infra/modulos/openai.bicep](../infra/modulos/openai.bicep) | Cuenta sin claves, los despliegues de chat, embeddings y juez, y el rol `Cognitive Services OpenAI User`. |
| [infra/modulos/postgres.bicep](../infra/modulos/postgres.bicep) | Servidor Flexible, extensiones, base y regla de servicios de Azure. |
| [infra/parametros.example.json](../infra/parametros.example.json) | Documenta los parámetros de la plantilla (sin secretos). |
| [scripts/azure-subir.sh](../scripts/azure-subir.sh) | Despliegue en dos fases con la puerta de la evaluación entre ellas, imagen, web, redirect URI y datos de demo. |
| [backend/evaluar.py](../backend/evaluar.py) | La evaluación con el juez que ejecuta la puerta (`--juez`). |
| [backend/tests/test_azure_subir.py](../backend/tests/test_azure_subir.py) | Pruebas de la puerta con `az` y `uv` falsos: sin evaluación aprobada no hay fase 2. |
| [scripts/azure-borrar.sh](../scripts/azure-borrar.sh) | Borrado del grupo, purgas y limpieza de Entra ID. |
| [scripts/lib-azure.sh](../scripts/lib-azure.sh) | Valores por defecto, comprobación de cuenta y `cambiar_redirect_spa`. |
| [backend/src/expedientes/ia_azure.py](../backend/src/expedientes/ia_azure.py) | Credencial de Entra y comprobación de que no hay claves. |
| [backend/src/expedientes/config.py](../backend/src/expedientes/config.py) | Ajustes `AZURE_*` y `CORS_ORIGENES`. |
| [adr/0005-proveedor-de-ia-intercambiable.md](adr/0005-proveedor-de-ia-intercambiable.md) | Decisión sobre el proveedor de IA. |
| [frontend/public/staticwebapp.config.json](../frontend/public/staticwebapp.config.json) | Configuración de la Static Web App. |

<!-- navegacion -->

---

[← 12. Desarrollo en local](12-desarrollo-local.md) · [Índice](README.md) · [14. Calidad, tests y CI →](14-calidad-tests-y-ci.md)

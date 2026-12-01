# Infraestructura

## Despliegue en Azure

Todo el sistema vive en un único grupo de recursos, `rg-expedientes-demo`. Se crea o se actualiza con una orden y se borra con otra:

```bash
bash scripts/azure-subir.sh     # crea o actualiza todo; idempotente
bash scripts/azure-borrar.sh    # borra el grupo y la redirect URI de la web
```

Requisitos:

- `az login` en la suscripción «Azure subscription 1» y en el mismo tenant que el `.env`.
- El `.env` de la raíz con los ids de Entra ID y el secreto de la API, que crea `scripts/entra-crear.sh`.
- `jq`, `openssl`, `curl`, `git`, `npm` y `uv`.
- En un Mac con Apple Silicon sin Rosetta, Docker. El cliente que sube la web a Static Web Apps solo existe para x64, así que en ese caso se ejecuta dentro de un contenedor `linux/amd64`.

### Qué se despliega

| Recurso | Nombre | Detalle |
|---|---|---|
| Identidad gestionada | `id-expedientes` | Roles `AcrPull` (registro), `Key Vault Secrets User` (Key Vault) y `Cognitive Services OpenAI User` (Azure OpenAI). |
| Registro de contenedores | `acrexped<sufijo>` | Basic, sin usuario administrador. La imagen se construye en la nube con `az acr build` desde `backend/`. |
| Key Vault | `kv-exped-<sufijo>` | Con RBAC. Guarda los secretos `api-client-secret`, `database-url` y `postgres-admin-password`. |
| PostgreSQL Flexible Server | `psql-expedientes-<sufijo>` | En `northeurope`. Burstable B1ms, 32 GB y versión 17, con `VECTOR` y `PGCRYPTO` permitidas. SSL obligatorio y base `expedientes`. Acceso público solo con la regla «Permitir servicios de Azure». |
| Azure OpenAI | `oai-expedientes-<sufijo>` | Sin claves (`disableLocalAuth`). Despliegues `gpt-4.1-mini` (Standard, regional) y `text-embedding-3-small` (DataZoneStandard, zona de datos de la UE). |
| Log Analytics | `log-expedientes` | 30 días de retención y tope de 0,5 GB al día. |
| Entorno de Container Apps | `cae-expedientes` | Plan de consumo. |
| Container App | `ca-gestor` | Ingress **interno**, puerto 8001. |
| Container App | `ca-api` | Ingress **externo** HTTPS, puerto 8000. |
| Container App | `ca-worker` | Sin ingress. |
| Static Web App | `swa-expedientes` | Free, en `eastus2`. |
| Presupuesto | `presupuesto-expedientes` | 10 al mes, en la moneda de facturación, con avisos al 50 % y al 90 % al correo de la cuenta. |

Las tres Container Apps usan la misma imagen, cada una con su orden de arranque. Todas tienen la identidad gestionada, 0,5 vCPU, 1 GiB y siempre una réplica, nunca más: el worker asume que es el único que procesa la cola.

La región principal es `swedencentral`. En ella están Container Apps y Azure OpenAI, con cuota para los dos modelos.

PostgreSQL va a `northeurope`. En `swedencentral` la suscripción admite B1ms, pero Azure no tenía capacidad al crear el servidor: respondió `RegionalAllocationFailed`. Con `UBICACION_POSTGRES` se puede volver a intentar allí. Las apps hablan con la base entre las dos regiones, ambas en la UE; para una demo, esa latencia no se nota.

Static Web Apps no existe en `swedencentral`. La única región europea que ofrece, `westeurope`, rechaza clientes nuevos en esta suscripción: Azure responde `RequestDisallowedByAzure`. Por eso va a `eastus2`. En el plan Free no hay backend en la Static Web App: la región solo guarda el recurso, y los ficheros estáticos se sirven desde la red global. Los datos de los expedientes no pasan por ella.

El modelo de chat es `gpt-4.1-mini` porque el proponedor usa `temperature=0` y salida estructurada con JSON Schema. Los modelos de razonamiento de la familia GPT-5 no admiten esa temperatura.

### Configuración de las apps

Variables de entorno:

- las del `.env`, salvo `DATABASE_URL` y `API_CLIENT_SECRET`, que van como secretos, y las de Ollama (`OLLAMA_URL`, `MODELO_LLM` y `MODELO_EMBEDDINGS`), que en Azure no se usan;
- `PROVEEDOR_IA=azure` y las `AZURE_OPENAI_*`, con el endpoint, la versión de la API y los dos despliegues;
- `AZURE_CLIENT_ID_IDENTIDAD`, con el client id de `id-expedientes`;
- `GESTOR_URL`, con la URL interna del gestor: `https://ca-gestor.internal.<dominio del entorno>`;
- `CORS_ORIGENES`, con la URL de la web;
- `LANGSMITH_TRACING=false`.

Los secretos son secretos de Container Apps con referencia a Key Vault, y se leen con la identidad gestionada. Las referencias no llevan versión, así que la app toma la última. El gestor solo recibe `DATABASE_URL`; la API y el worker reciben, además, `API_CLIENT_SECRET`.

El gestor recibe además dos variables propias:

- `GESTOR_HOSTS_PERMITIDOS`, con su FQDN interno, con y sin `:443`. Son los `Host` que acepta su servidor MCP, que se protege así contra el DNS rebinding.
- `GESTOR_URL_RECURSO`, con su URL interna terminada en `/mcp`. Es la que anuncia como recurso protegido.

Así la API y el worker le hablan por la URL interna. Desde fuera del entorno no se llega a él.

### Cómo trabaja `azure-subir.sh`

1. Comprueba la sesión de `az` y el `.env`, registra los proveedores de recursos que falten y crea el grupo.
2. **Fase 1** (`desplegarApps=false`): aplica `infra/main.bicep` con todo salvo las Container Apps.
3. Construye la imagen con `az acr build`. La etiqueta es el hash del árbol de `backend/` en el commit actual, así que solo cambia si cambia el backend. Si `backend/` tiene cambios sin confirmar, se añade la hora. Si la etiqueta ya está en el registro, no la reconstruye.
4. **Fase 2** (`desplegarApps=true`): vuelve a aplicar la plantilla, ahora con las tres Container Apps. Espera a que `GET /salud` de la API responda 200.
5. Añade la URL de la web como redirect URI de la SPA `expedientes-web` en Entra ID. Las que ya hubiera, como `localhost`, se quedan.
6. Construye la web con `VITE_API_URL` apuntando a la API. La sube con `@azure/static-web-apps-cli` y el token de despliegue de `az staticwebapp secrets list`.
7. Carga los expedientes de demo desde este equipo con `python -m datos.generar --cargar`, usando `PROVEEDOR_IA=azure`. Para ello abre una regla temporal en el cortafuegos de Postgres para tu IP y la quita al acabar, también si algo falla. Los embeddings se generan con tu sesión de `az`: la plantilla te da el rol `Cognitive Services OpenAI User` sobre la cuenta. Con `CARGAR_DATOS=0` se salta este paso.
8. Escribe las URL en `infra/urls-despliegue.env`. Ese fichero no se versiona y no lleva secretos.

Variables opcionales: `GRUPO`, `UBICACION`, `UBICACION_POSTGRES`, `UBICACION_WEB`, `SUSCRIPCION`, `ORIGEN_ENV` y `CARGAR_DATOS`.

### Secretos

- Ningún secreto está en la plantilla, en `parametros.example.json` ni en la línea de órdenes.
- El secreto de cliente de la API se lee del `.env`.
- La contraseña del administrador de Postgres la genera el script la primera vez. En los despliegues siguientes, el script reutiliza la que guarda Key Vault.
- Los dos llegan a Azure como parámetros `@secure()` en un fichero temporal con permisos 600, que se borra al salir, y solo se guardan en Key Vault. Los parámetros `@secure()` no quedan en el historial de despliegues.
- El token de la Static Web App y la URL de la base solo pasan por el entorno del proceso que los usa. Nunca se imprimen.
- Azure OpenAI no tiene claves: todo entra con Entra ID.

`parametros.example.json` solo documenta los parámetros de la plantilla. El script genera los reales en cada despliegue.

### Borrado

`azure-borrar.sh` pide escribir el nombre del grupo, o se le pasa `--si`. Después:

1. borra el presupuesto y el grupo;
2. purga el Key Vault y la cuenta de Azure OpenAI, que Azure guarda un tiempo como borrados y no dejaría volver a crear con el mismo nombre;
3. quita la redirect URI de la web de `expedientes-web`;
4. borra `infra/urls-despliegue.env`.

Fuera del grupo no toca nada más.

### Coste

El grueso del coste son las tres Container Apps, siempre con una réplica, y el servidor B1ms de Postgres.

| Concepto | Coste al día |
|---|---|
| Las tres Container Apps, inactivas casi todo el tiempo | 1–1,5 € |
| Las tres Container Apps, con actividad continua | 3,5–4 € |
| Postgres con su disco | ≈ 0,6 € |
| Registro de contenedores | ≈ 0,15 € |
| Log Analytics | 0,1–0,2 € |
| Azure OpenAI | Solo se paga por uso; en una demo, céntimos. |
| Key Vault y Static Web App Free | Despreciable |

En total salen unos 2–5 € al día, así que el presupuesto de 10 € avisará en pocos días. Cuando no se esté usando, lo más barato es borrar el grupo con `azure-borrar.sh` y volver a crearlo con `azure-subir.sh`.

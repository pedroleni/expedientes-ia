# 0005. Proveedor de IA intercambiable

## Estado

Aceptada.

## Contexto

En desarrollo local hay que poder trabajar sin coste ni red y sin que ningún texto salga de la máquina.
En Azure, el modelo tiene que ser un servicio gestionado y autenticarse sin guardar claves de API, que
se filtran, caducan y rotan mal.

## Decisión

- Un ajuste, `PROVEEDOR_IA`, elige entre `ollama` (por defecto: `qwen2.5:7b` para proponer y
  `nomic-embed-text` para los embeddings) y `azure` (Azure OpenAI). El resto del código usa los puertos
  `Proponedor` y el embebedor; no sabe qué proveedor hay detrás.
- **En Azure no hay claves.** La autenticación es con una identidad gestionada de Entra ID
  (`ManagedIdentityCredential` si se indica `AZURE_CLIENT_ID_IDENTIDAD`; si no, `DefaultAzureCredential`)
  y el cliente envía un token Bearer del ámbito de Cognitive Services.
- **El servicio se niega a arrancar si hay una clave en el entorno.** Con `PROVEEDOR_IA=azure`,
  `comprobar_config_azure` lanza `ErrorConfiguracionIA` si existe `AZURE_OPENAI_API_KEY` o
  `AZURE_OPENAI_AD_TOKEN`, porque el cliente de `openai` los leería y enviaría la clave además del
  Bearer. También falla si falta el endpoint o alguno de los dos despliegues.
- Los dos proveedores producen vectores de 768 dimensiones, las del esquema (`vector(768)`).
- Las trazas de LangSmith van desactivadas en `.env.example` (`LANGSMITH_TRACING=false`).

## Esquema

```mermaid
flowchart TD
    ajuste{"PROVEEDOR_IA"}
    ajuste -->|"ollama, por defecto"| ollama["ChatOllama con qwen2.5:7b<br/>y nomic-embed-text<br/>en la propia máquina"]
    ajuste -->|"azure"| comprobar{"comprobar_config_azure<br/>al arrancar"}
    comprobar -->|"hay AZURE_OPENAI_API_KEY<br/>o AZURE_OPENAI_AD_TOKEN,<br/>o falta el endpoint o un despliegue"| parar["ErrorConfiguracionIA<br/>el servicio no arranca"]
    comprobar -->|"configuración correcta"| credencial{"¿AZURE_CLIENT_ID_IDENTIDAD?"}
    credencial -->|"sí"| mi["ManagedIdentityCredential"]
    credencial -->|"no"| dac["DefaultAzureCredential"]
    mi --> aoai["AzureChatOpenAI y embeddings<br/>con token Bearer, sin clave"]
    dac --> aoai
    ollama --> vectores["Vectores de 768 dimensiones<br/>los del esquema"]
    aoai --> vectores
```

## Alternativas consideradas

- **Solo Azure OpenAI.** Obligaría a tener cuenta y red para desarrollar y a enviar texto de
  documentos a un tercero incluso en las pruebas.
- **Solo Ollama.** Un modelo de 7.000 millones de parámetros local sirve para el laboratorio, pero no
  para un despliegue con requisitos de calidad.
- **Azure OpenAI con clave en un almacén de secretos.** Resuelve el almacenamiento pero deja una
  credencial de larga vida que rotar.

## Consecuencias

Positivas:

- El mismo código y las mismas pruebas sirven en local y en Azure.
- No hay ninguna clave de IA que filtrar, rotar o auditar.
- La configuración incompatible se detecta al arrancar, no en la primera petición.

Negativas:

- Cambiar de proveedor o de modelo de embeddings con dimensión distinta exige reindexar los expedientes.
- El comportamiento del modelo difiere entre proveedores; la validación determinista y el umbral de
  confianza son lo que mantiene la calidad estable.
- La identidad gestionada solo funciona dentro de Azure; en local con `azure` hay que iniciar sesión con
  `DefaultAzureCredential`.

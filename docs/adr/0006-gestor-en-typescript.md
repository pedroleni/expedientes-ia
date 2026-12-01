# 0006. El gestor documental en TypeScript

## Estado

Aceptada.

## Contexto

El gestor documental es la frontera de confianza del sistema: valida el token de cada llamada y decide
los permisos por grupo con sus propios datos (ver el ADR
[0004](0004-mcp-con-permisos-en-el-gestor.md)). No depende del agente. Hablan con él un protocolo abierto
(MCP) y una API REST pequeña, así que su contrato no tiene por qué estar atado al lenguaje en que se
escribió. Hasta ahora existía una sola implementación, en Python, y no había forma de saber si el
contrato era realmente independiente de ella.

## Decisión

- Se añade una segunda implementación del gestor, con Node y TypeScript, que cumple el
  **mismo contrato**: `GET /salud`, `POST /bandeja`, el servidor MCP en `/mcp` con sus cuatro herramientas,
  los mismos códigos de estado y los mismos textos de error de la bandeja y de las herramientas. Donde
  difiere, la de TypeScript es más estricta o solo cambia un texto que ningún cliente lee (ver la tabla de
  abajo). La API, el agente y la web no cambian.
- Se construye con Express 5 y el SDK oficial de MCP para TypeScript, con transporte Streamable HTTP
  **sin sesión**: un servidor y un transporte nuevos en cada petición, como hace el cliente de Python.
- El token se valida con `jose`, pero las reglas de las claims las aplica el propio código para que
  coincidan con las de PyJWT. `ValidadorEntra` solo acepta RS256, exige las claims de Entra y comprueba
  emisor, audiencia, tenant y fechas con 60 segundos de margen. Los tokens de aplicación solo valen si
  los pidió la API.
- Vive en **su propio repositorio**, `expedientes-gestor-ts`, en la carpeta hermana de este. Es otro
  sistema, en otro lenguaje, con su propia CI y su propia puerta; los dos repositorios solo comparten el
  contrato: las herramientas MCP, `POST /bandeja`, el token de Entra ID y el esquema `gestor` de Postgres.
- En local comparte con la implementación de Python la **base de datos**, las variables de entorno y el
  cerrojo consultivo de arranque. Aplica su propio `sql/gestor.sql`, que es la parte del esquema `gestor`
  de `backend/sql/001_esquema.sql`, con el mismo SQL idempotente.
- El arranque (ajustes, esquema bajo el cerrojo y escucha) está en `arrancarGestor`
  (`src/arranque.ts` de ese repositorio), que comparten el servidor de producción (`servidor.ts`) y el de
  pruebas (`servidor-pruebas.ts`).
- La extracción del texto de los PDF usa `unpdf`. Su paridad con `pypdf` se comprueba con un fichero
  generado por Python a partir de los 12 PDF de demostración: los números de procedimiento y los NIF
  tienen que ser exactamente los mismos, y el texto, el mismo salvo espacios.
- Se prueba contra el cliente real del agente: `backend/pruebas_interop/interop_gestor_ts.py` usa el
  `ClienteGestorMCP` de Python contra el servidor de pruebas del repositorio del gestor TS, con 13
  comprobaciones (las cuatro herramientas, los permisos, un token no válido y una subida a
  `POST /bandeja` como la hace la API). Si falla, se corrige el servidor, no el cliente. Las pruebas
  propias del gestor TS (vitest) están en su repositorio y usan por defecto la base `expedientes_test_ts`.
- Se activa con `make arrancar-ts`. La implementación de Python sigue siendo la de por defecto.

Las diferencias que quedan entre las dos implementaciones:

| Dónde | Python | TypeScript |
| --- | --- | --- |
| Caducidad (`exp`) en `/mcp` | Vale el margen de 60 s del validador. | Sin margen: el SDK rechaza el token en cuanto pasa `exp`. |
| Excepción inesperada en una herramienta | «Error executing tool …» y la traza completa en el log. | `error_interno` y solo el tipo del error en el log. |
| Cabecera `Authorization` en `/mcp` | Todo lo que va tras «Bearer » es el token. | `Bearer <token>` sin más espacios, comprobado antes de validar; el mismo resultado (401). |
| Textos de error HTTP | `error_description` del 401 y cuerpos de 400, 404 y 500 de FastAPI y Starlette. | Los del SDK de TypeScript, Express y `errorInesperado`, con los mismos códigos de estado. |

## Esquema

```mermaid
flowchart TD
    llamada["Llamada con Authorization: Bearer"] --> mcp{"¿Ruta?"}
    mcp -->|"/mcp"| bearer["requireBearerAuth<br/>con verificarTokenGestor"]
    mcp -->|"/bandeja"| ambito["ValidadorEntra y ámbito<br/>Documentos.Gestionar"]
    bearer -->|"no válido"| e401["401"]
    bearer -->|"válido"| transporte["Host y Origin permitidos"]
    transporte --> herramienta["Herramienta MCP<br/>con el Llamante del token"]
    ambito -->|"sin ámbito"| e403["403"]
    ambito -->|"correcto"| guardar["Extraer texto con unpdf<br/>y guardar el documento"]
    herramienta --> bd[("Postgres<br/>esquema gestor")]
    guardar --> bd
    py["Gestor en Python"] -.->|"mismo contrato<br/>y mismo esquema"| bd
```

## Alternativas consideradas

- **Dejar solo la implementación de Python.** Es lo más simple, pero el contrato quedaría definido por el
  comportamiento de una única implementación y no se comprobaría que otros clientes y servidores pueden
  cumplirlo.
- **Reescribir el agente también en TypeScript.** Cambiaría LangGraph, el checkpointer y el worker, que
  son la parte con más estado y más riesgo. El gestor, en cambio, es una pieza pequeña y sin estado entre
  peticiones.
- **Sustituir la implementación de Python.** Se pierde el original contra el que comparar y se obliga a
  cambiar el despliegue. Mantener las dos permite comprobar su paridad.
- **Un servidor MCP con sesiones.** El SDK lo permite, pero obligaría a guardar el estado de cada sesión
  y a cerrarlas. El cliente abre una conexión por llamada, así que no aporta nada.

## Consecuencias

Positivas:

- El contrato queda demostrado independiente del lenguaje, con una prueba que usa el cliente real.
- El token se valida con las mismas reglas en las dos implementaciones (salvo la caducidad en `/mcp`, más estricta en TypeScript), y las pruebas de `ValidadorEntra` cubren cada motivo de rechazo.
- Cambiar de implementación no toca la API, el agente ni la base de datos.

Negativas:

- Hay dos implementaciones que mantener: un cambio en el contrato se hace dos veces.
- `unpdf` y `pypdf` no son el mismo extractor. La paridad está comprobada con los PDF de demostración, no
  con cualquier documento.
- `paridad-pdf.json` es una fotografía de Python: hay que regenerarlo si cambian los PDF o el extractor.
- El despliegue en Azure sigue usando el gestor de Python.
- El esquema `gestor` está escrito dos veces: en `backend/sql/001_esquema.sql` y en `sql/gestor.sql` del
  repositorio del gestor TS. Un cambio en esas tablas hay que hacerlo en los dos ficheros.
- En local, los dos repositorios comparten Postgres: el gestor TS no se puede arrancar con su propia
  pila, y `docker-compose.ts.yml` espera encontrar su repositorio en la carpeta hermana.

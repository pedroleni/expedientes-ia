# 10. API REST

La API (FastAPI) es lo único que usa la web: sube documentos, lista los pendientes, muestra el estado de
un documento con su propuesta y recibe la decisión de la persona. Este apartado describe cómo llamarla:
URL base, autenticación, formato de errores y, endpoint por endpoint, la petición, la respuesta y los
códigos de error. Al final se resumen las rutas internas del gestor, que no son para la web.

## Visión general

| Método y ruta | Quién puede llamarlo | Para qué |
| --- | --- | --- |
| `GET /salud` | Cualquiera, sin token | Comprobar que la API y su base de datos responden. |
| `GET /yo` | Token válido con el ámbito `Expedientes.Usar` | Ver las claims ya validadas del token. |
| `POST /documentos` | Además, rol `Abogado` | Subir un PDF y encolarlo. |
| `GET /pendientes` | Token válido con el ámbito | Listar los documentos que esperan decisión de tus grupos. |
| `GET /documentos/{documento_id}` | Token válido con el ámbito | Ver estado, línea de tiempo, propuesta y texto. |
| `POST /hilos/{documento_id}/decision` | Además, rol `Abogado` | Aprobar, corregir o rechazar. |

```mermaid
flowchart LR
    ANON["Sin token"] --> S["GET /salud"]
    LEC["Token con ámbito<br/>Expedientes.Usar"] --> Y["GET /yo"]
    LEC --> P["GET /pendientes"]
    LEC --> D["GET /documentos/{id}"]
    ABO["Token con ámbito<br/>y rol Abogado"] --> Y
    ABO --> P
    ABO --> D
    ABO --> U["POST /documentos"]
    ABO --> DE["POST /hilos/{id}/decision"]
```

## URL base

| Entorno | URL base |
| --- | --- |
| Local | `http://localhost:8010`. El contenedor escucha en el puerto 8000 y `docker-compose.yml` lo publica en el puerto 8010 del host, solo en `127.0.0.1`. |
| Azure | La que deja `scripts/azure-subir.sh` en `infra/urls-despliegue.env` (variable `URL_API`). |

La web la toma de `VITE_API_URL`.

## Autenticación

Todas las rutas, salvo `/salud`, exigen la cabecera `Authorization: Bearer <token>` con un token de acceso
v2 de Entra ID emitido **para esta API**. La validación (`ValidadorEntra`,
[tokens_entra.py](../backend/src/expedientes/identidad/tokens_entra.py)) comprueba firma (RS256),
audiencia (la aplicación de la API), emisor, tenant y fechas (con un margen de 60 s), y exige las claims
`exp`, `iat`, `nbf`, `iss`, `aud`, `tid` y `oid`.

| Requisito | Dónde se comprueba | Si falta |
| --- | --- | --- |
| Token válido | Dependencia `identidad_actual` | 401 |
| Ámbito `Expedientes.Usar` en la claim `scp` | Misma dependencia | 403 |
| Rol `Abogado` en la claim `roles` | Dependencia `abogado`, solo en las rutas de escritura | 403 |
| Pertenecer a algún grupo | `POST /documentos` | 403 |
| Compartir grupo con el documento | Ver y decidir | 404 (no se revela que existe) |

Un token de aplicación (flujo client credentials) no trae `scp`, así que siempre recibe 403. Los grupos
salen de la claim `groups`. Cómo se obtienen los tokens y qué hace la API con ellos (el cambio por un
token On-Behalf-Of) está en [Identidad: Entra ID y On-Behalf-Of](06-identidad-entra-y-obo.md).

Al gestor documental la API llega **siempre con un token OBO de quien llama**: es el gestor quien decide
qué documentos y expedientes puede ver o tocar cada persona. Por eso algunas respuestas dependen de un
servicio que no es la API (véanse los códigos 502).

## CORS

La API acepta peticiones desde los orígenes de `CORS_ORIGENES` (valor por defecto
`http://localhost:5173`; varios, separados por comas). Métodos permitidos: `GET` y `POST`. Cabeceras
permitidas: `Authorization` y `Content-Type`. En Azure, `CORS_ORIGENES` lleva la URL de la web.

## Formato de errores

Todos los errores tienen la misma forma, con el mensaje en español en `detail`:

```json
{ "detail": "Hace falta el rol Abogado" }
```

- Los errores de validación del cuerpo (422) no repiten lo recibido y nombran los campos:
  `{"detail": "La petición no es válida (accion)"}`. Si hay varios campos, van ordenados y separados por
  comas.
- Los errores generados por el propio framework se traducen: ruta desconocida, 404
  `No encontrado`; método no permitido, 405 `Método no permitido`.
- Un error no controlado responde 500 con `Error interno del servidor`, sin detalles.
- Los 401 y 403 por el token llevan la cabecera `WWW-Authenticate` (`Bearer`, `Bearer error="invalid_token"`
  o `Bearer error="insufficient_scope", scope="Expedientes.Usar"`).

La web usa `detail` tal cual (`frontend/src/api/cliente.ts`).

Códigos de error comunes a las rutas protegidas:

| Código | `detail` | Causa |
| --- | --- | --- |
| 401 | `Falta el token de acceso` | No hay cabecera `Authorization` Bearer. |
| 401 | `Token de acceso no válido` | Firma, audiencia, emisor, tenant o fechas incorrectos. |
| 403 | `Falta el ámbito Expedientes.Usar` | El token no lleva el ámbito (o es de aplicación). |
| 403 | `Hace falta el rol Abogado` | Ruta de escritura sin el rol `Abogado`. |

## `GET /salud`

Comprueba que la API puede ejecutar `SELECT 1` en la base de datos, con un plazo de 2 s para conseguir una
conexión del pool. No consulta el gestor. Es pública.

```bash
curl http://localhost:8010/salud
```

```json
{ "estado": "ok" }
```

| Código | Causa |
| --- | --- |
| 200 | La base responde. |
| 503 | `La base de datos no responde`. |

## `GET /yo`

Devuelve las claims ya validadas del token de quien llama. Nunca devuelve el token. Lo usa la pantalla
«Mi token» de la web. Cualquier token válido con el ámbito puede llamarlo.

```bash
curl http://localhost:8010/yo -H "Authorization: Bearer $TOKEN"
```

Respuesta (`Yo`):

```json
{
  "oid": "oid-de-ana",
  "nombre": "Ana",
  "roles": ["Abogado"],
  "grupos": ["grupo-mercantil"],
  "scopes": ["Expedientes.Usar"],
  "aud": "id-de-la-api",
  "exp": 1800000000
}
```

`oid` y los ids de grupo son identificadores de Entra ID (aquí, marcadores); `nombre` puede ser `null`;
`roles`, `grupos` y `scopes` salen ordenados; `exp` es la fecha de caducidad del token en segundos Unix.
Errores: solo los comunes (401 y 403).

## `POST /documentos`

Sube un PDF. Hace falta el rol `Abogado` y pertenecer al menos a un grupo. La API reenvía el PDF al gestor
con el OBO de quien sube, y en **una transacción** crea el hilo (estado `procesando`), el evento
`subido` de la auditoría y el trabajo de la cola. El worker lo recoge después. Los grupos que podrán ver el
documento son los del token de quien lo sube, nunca un dato de la petición.

**Petición**

| Elemento | Valor |
| --- | --- |
| Cabeceras | `Authorization: Bearer <token>`; `Content-Type: multipart/form-data` (lo pone `curl -F`); `Content-Length` obligatorio |
| Cuerpo | Formulario multipart con un único archivo, en el campo `archivo` |
| Límite | 10 MB de archivo |

El nombre del archivo se sanea: se queda solo con el último componente, sin rutas ni caracteres de
control, con un máximo de 255 caracteres (`documento.pdf` si queda vacío). La identidad se comprueba
**antes** de leer el cuerpo.

```bash
curl -X POST http://localhost:8010/documentos \
  -H "Authorization: Bearer $TOKEN" \
  -F "archivo=@demanda.pdf;type=application/pdf"
```

**Respuesta** `201` (`Subida`):

```json
{ "documento_id": "7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70" }
```

**Errores** (además de los comunes)

| Código | `detail` | Causa |
| --- | --- | --- |
| 403 | `Tu usuario no pertenece a ningún equipo` | El token no trae grupos: el gestor guardaría un documento que nadie podría ver. |
| 403 | `El gestor documental ha rechazado la subida` | El gestor devolvió 401 o 403 al token OBO. |
| 411 | `Falta la longitud de la petición` | No hay cabecera `Content-Length`. |
| 422 | `El archivo supera el máximo de 10 MB` | Más de 10 MB (se corta antes de leer el cuerpo). |
| 422 | `Falta el archivo` | No hay campo `archivo` con un archivo. |
| 422 | `La petición no es válida` | Multipart mal formado. |
| 422 | `El archivo no es un PDF` o `El PDF no tiene texto` | Rechazo del gestor, que valida el contenido; la API repite su motivo (hasta 200 caracteres). Un escaneo sin capa de texto cae aquí. |
| 502 | `No se ha podido obtener el permiso para el gestor documental` | Falló el intercambio OBO con Entra. |
| 502 | `El gestor documental no está disponible` | El gestor no responde o contesta algo inesperado. No se crea el hilo. |

```mermaid
sequenceDiagram
    participant W as Cliente
    participant A as API
    participant E as Entra ID
    participant G as Gestor
    participant DB as Postgres
    W->>A: POST /documentos con Bearer y archivo
    A->>A: valida token, rol Abogado y grupos (401 o 403)
    A->>A: lee el archivo, máximo 10 MB (411 o 422)
    A->>E: token OBO para el gestor
    E-->>A: OBO (si falla, 502)
    A->>G: POST /bandeja con el OBO
    G-->>A: documento_id (o 422, 403, 502)
    A->>DB: transacción con hilo, auditoría subido y trabajo
    A-->>W: 201 con documento_id
```

## `GET /pendientes`

Lista los documentos que esperan decisión y que pertenecen a alguno de tus grupos. Basta un token válido
con el ámbito (no exige el rol `Abogado`). Se leen de `app.hilos`: no se consulta el gestor. Entran los
hilos en `pendiente_revision` y los reservados (`decidiendo`) cuya reserva ya caducó; se filtran por que
`grupos_decision` comparta algún grupo contigo, y salen ordenados del más antiguo al más reciente.

```bash
curl http://localhost:8010/pendientes -H "Authorization: Bearer $TOKEN"
```

Respuesta: lista de `Pendiente` (vacía si no hay ninguno).

```json
[
  {
    "documento_id": "7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70",
    "nombre_archivo": "demanda.pdf",
    "estado": "pendiente_revision",
    "expediente_propuesto": "EXP-001",
    "actualizado": "2026-01-15T09:30:00.123456Z"
  }
]
```

`expediente_propuesto` es `null` si el agente no propuso ninguno. Errores: solo los comunes.

## `GET /documentos/{documento_id}`

Devuelve el estado de un documento: la línea de tiempo de la auditoría, la propuesta y su validación (si
el hilo ya no está `procesando`) y, del gestor, el texto y los candidatos. Cualquier identidad con el
ámbito puede llamarlo, pero el gestor decide con el OBO de quien mira si puede leer el documento.

```bash
curl http://localhost:8010/documentos/7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70 \
  -H "Authorization: Bearer $TOKEN"
```

Respuesta `200` (`DocumentoVista`):

```json
{
  "documento_id": "7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70",
  "nombre_archivo": "demanda.pdf",
  "estado": "pendiente_revision",
  "linea_tiempo": [
    {
      "paso": "subido",
      "actor": "oid-de-ana",
      "cuando": "2026-01-15T09:29:41.000000Z",
      "detalle": { "nombre_archivo": "demanda.pdf", "bytes": 18234 }
    },
    {
      "paso": "validado",
      "actor": "agente",
      "cuando": "2026-01-15T09:30:00.000000Z",
      "detalle": { "ok": true, "motivos": [] }
    }
  ],
  "propuesta": {
    "expediente_id": "EXP-001",
    "tipo_documento": "demanda",
    "confianza": 0.95,
    "motivo": "Coinciden el número de procedimiento y las partes.",
    "citas": [{ "inicio": 120, "fin": 152 }]
  },
  "validacion": { "ok": true, "motivos": [] },
  "texto": "JUZGADO DE LO MERCANTIL ...",
  "candidatos": [
    {
      "id": "EXP-001",
      "numero_procedimiento": "214/2026",
      "titulo": "Nordelia S.L. contra Valdecantos Logística S.A. por reclamación de cantidad",
      "grupo": "grupo-mercantil",
      "puntuacion": 1.0
    }
  ],
  "puede_decidir": true
}
```

Campos:

| Campo | Significado |
| --- | --- |
| `estado` | `procesando`, `pendiente_revision`, `archivado`, `rechazado` o `error`. El estado interno `decidiendo` se muestra como `pendiente_revision`. |
| `linea_tiempo` | Eventos de `app.auditoria` en orden. `paso` es uno de `subido`, `leido`, `candidatos_buscados`, `propuesta`, `validado`, `esperando_revision`, `decision`, `archivado`, `rechazado`, `error`. |
| `propuesta`, `validacion` | `null` mientras el estado es `procesando`. Las citas son posiciones `{inicio, fin}` sobre `texto` (véase [Validación y evaluación](05-validacion-y-evaluacion.md)). |
| `texto` | Texto del documento, o `null` si el gestor no respondió. |
| `candidatos` | Expedientes candidatos descritos por el gestor, **sin los NIF de las partes**, solo los de tus grupos. Vacío si el gestor no respondió. |
| `puede_decidir` | Verdadero si el hilo es decidible, tienes el rol `Abogado` y compartes grupo con él. |

**Errores** (además de los comunes)

| Código | `detail` | Causa |
| --- | --- | --- |
| 404 | `Documento no encontrado` | El id no es un UUID, no existe, el gestor deniega la lectura con tu OBO, o el gestor no responde y no compartes grupo con el hilo. Siempre 404, para no revelar que existe. |

Si el gestor no responde (o no se puede obtener el OBO) y **sí** compartes grupo, no hay error: la
respuesta llega con `texto` a `null` y `candidatos` vacío.

## `POST /hilos/{documento_id}/decision`

Aplica la decisión de una persona sobre un documento pendiente: aprobar la propuesta, corregir el
expediente o rechazar. Hace falta el rol `Abogado`. La API reserva el hilo, obtiene el OBO de quien decide
y reanuda el grafo con él; si hay que archivar, lo hace el gestor con los grupos de esa persona. La
respuesta es el documento ya actualizado, con la misma forma que `GET /documentos/{id}`.

**Petición**

Cuerpo JSON (`CuerpoDecision`). Se rechazan los campos desconocidos: quién decide sale del token y nunca
del cuerpo, así que mandar `decidido_por` da 422.

| Campo | Tipo | Obligatorio | Descripción |
| --- | --- | --- | --- |
| `accion` | `"aprobar"`, `"corregir"` o `"rechazar"` | Sí | Qué se decide. |
| `expediente_id` | texto, máx. 100 | Solo con `corregir` | Expediente de destino. Con `aprobar` se ignora (se usa el propuesto). |
| `tipo_documento` | uno de `demanda`, `contestacion`, `sentencia`, `auto`, `providencia`, `diligencia`, `escrito`, `contrato`, `otro` | No | Tipo con el que se archiva; si falta, el propuesto. |
| `comentario` | texto, máx. 500 | Solo con `rechazar` | Motivo del rechazo; con espacios solo se considera vacío. |

```bash
# Aprobar la propuesta
curl -X POST http://localhost:8010/hilos/7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70/decision \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"accion": "aprobar"}'

# Corregir el expediente
curl -X POST http://localhost:8010/hilos/7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70/decision \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"accion": "corregir", "expediente_id": "EXP-002", "tipo_documento": "contestacion"}'

# Rechazar
curl -X POST http://localhost:8010/hilos/7f0e2a3c-5b1d-4c8e-9a6f-2d3b4c5e6f70/decision \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"accion": "rechazar", "comentario": "No pertenece a ningún expediente nuestro"}'
```

**Respuesta** `200`: un `DocumentoVista` (véase arriba) con `estado` `archivado` o `rechazado` y los
eventos `decision` y `archivado` o `rechazado` en la línea de tiempo. El `actor` de esos eventos es el
`oid` de quien decide.

**Errores** (además de los comunes). Se evalúan en este orden, y ninguno de los rechazos previos a la
reserva modifica el hilo:

| Código | `detail` | Causa |
| --- | --- | --- |
| 422 | `La petición no es válida (campo)` | Cuerpo que no cumple el esquema: acción desconocida, campo de más, comentario de más de 500 caracteres, tipo desconocido. |
| 422 | `Falta el expediente para corregir` | `corregir` sin `expediente_id`. |
| 422 | `El comentario es obligatorio para rechazar` | `rechazar` sin comentario (o solo espacios). |
| 404 | `Documento no encontrado` | El id no es un UUID, no existe el hilo, o no compartes grupo con él. |
| 409 | `El documento ya no está pendiente` | El hilo está procesando, con error, cerrado o reservado por otra petición (o la reserva se perdió). |
| 422 | `No hay expediente propuesto: usa Corregir` | `aprobar` cuando el agente no propuso ninguno. |
| 403 | `El expediente no está entre los candidatos` | El destino no es uno de los candidatos del hilo. |
| 403 | `El expediente no es de tus grupos` | El destino es un candidato, pero de un grupo al que no perteneces. |
| 502 | `No se ha podido obtener el permiso para el gestor documental` | Falló el OBO; el hilo vuelve a `pendiente_revision`. |
| 403 | `El gestor documental ha denegado el archivo` | El gestor negó el archivado con los permisos de quien decide; el hilo vuelve a `pendiente_revision` y puede decidirse de nuevo. |
| 502 | `El gestor documental no está disponible` | El gestor no respondió al reanudar; el hilo vuelve a `pendiente_revision`. |
| 500 | `No se ha podido completar la decisión` | Error inesperado al reanudar; el hilo vuelve a `pendiente_revision`. |

```mermaid
sequenceDiagram
    participant W as Cliente
    participant A as API
    participant DB as Postgres
    participant E as Entra ID
    participant G as Grafo y gestor
    W->>A: POST /hilos/id/decision con Bearer y JSON
    A->>A: token, ámbito y rol Abogado (401 o 403)
    A->>A: valida el cuerpo (422)
    A->>DB: lee el hilo (404 si no existe o no compartes grupo)
    A->>A: hilo decidible (409) y permisos de la decisión (422 o 403)
    A->>DB: UPDATE a decidiendo con RETURNING
    DB-->>A: reservado (si no, 409)
    A->>E: token OBO de quien decide (502 si falla)
    A->>G: reanudar con Command resume y el OBO
    G-->>A: archivado o rechazado (403 si el gestor deniega, 502 si cae)
    A->>DB: libera la reserva si algo falló
    A-->>W: 200 con el documento actualizado
```

El 409 por doble decisión simultánea es intencionado: solo una petición consigue reservar el hilo
(véase [Datos y persistencia](09-datos-y-persistencia.md)). Si la petición muere sin liberar, la reserva
caduca a los cinco minutos y otra puede tomar el relevo.

## Rutas internas del gestor

El gestor documental es otro servicio FastAPI (en local, `127.0.0.1:8001`) con dos rutas REST y el
servidor MCP en `/mcp`. **No son para la web**: las rutas REST las llama la API, y el servidor MCP lo usan
el agente y la API (para leer, describir y archivar con el OBO). Se documentan aquí solo para completar el mapa; el detalle está en
[El gestor documental y el servidor MCP](07-gestor-documental-y-mcp.md).

| Ruta | Quién la llama | Descripción |
| --- | --- | --- |
| `GET /salud` | Cualquiera, sin token | Devuelve `{"estado": "ok"}`. No consulta la base de datos. |
| `POST /bandeja` | La API, con un token OBO de quien sube | Recibe el PDF (multipart, campo `archivo`) y devuelve `201` con `{"documento_id": "..."}`. Exige el ámbito `Documentos.Gestionar`. Los grupos que podrán ver el documento salen del token. Rechaza con 422 (`El archivo no es un PDF`, `El PDF no tiene texto`, `El archivo supera el máximo de 10 MB`, `Falta el archivo`) y con 411 si falta `Content-Length`. |

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [app.py](../backend/src/expedientes/api/app.py) | Rutas, dependencias de identidad y rol, reserva de decisiones, manejadores de errores, CORS. |
| [esquemas.py](../backend/src/expedientes/api/esquemas.py) | Los modelos Pydantic de petición y respuesta (`Yo`, `Subida`, `Pendiente`, `DocumentoVista`, `CuerpoDecision`). |
| [tokens_entra.py](../backend/src/expedientes/identidad/tokens_entra.py) | `ValidadorEntra`, `Identidad` y `dependencia_identidad` (401 y 403 por token y ámbito). |
| [config.py](../backend/src/expedientes/config.py) | `cors_origenes` y el resto de ajustes. |
| [app.py del gestor](../backend/src/expedientes/gestor/app.py) | `GET /salud` y `POST /bandeja` del gestor. |
| [esquemas.ts](../frontend/src/api/esquemas.ts) y [cliente.ts](../frontend/src/api/cliente.ts) | Los mismos contratos del lado de la web (esquemas zod y cliente HTTP). |
| [test_api.py](../backend/tests/api/test_api.py) | Tests de cada ruta, permisos, reserva y mensajes de error. |

<!-- navegacion -->

---

[← 9. Datos y persistencia](09-datos-y-persistencia.md) · [Índice](README.md) · [11. Frontend →](11-frontend.md)

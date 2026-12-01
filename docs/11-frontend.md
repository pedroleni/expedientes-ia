# 11. Frontend

La web es una SPA de React que inicia sesión con Entra ID, sube PDF, lista la bandeja de revisión y deja a
una persona aprobar, corregir o rechazar la propuesta del agente. Este apartado explica el stack y por qué
cada pieza, cómo se pide el token y cómo lo usa el cliente HTTP, qué hace cada pantalla y cómo se
resaltan las citas en el texto del documento.

La web no decide nada que afecte a la seguridad: oculta botones según `puede_decidir`, pero los permisos
los comprueban la API y el gestor (ver [Seguridad](08-seguridad.md)).

## Stack

| Pieza | Versión | Para qué sirve | Por qué esta |
| --- | --- | --- | --- |
| Vite | 6 | Servidor de desarrollo (puerto 5173) y build | Arranque rápido. `vite.config.ts` fija el puerto 5173 con `strictPort`: si está ocupado, falla en vez de elegir otro. Es el puerto de la redirect URI que registra `scripts/entra-crear.sh`. |
| React | 19 | Interfaz | Componentes y hooks; un componente por fichero, salvo `App.tsx`, que lleva también `Entrar`. |
| TypeScript | 5.7, modo `strict` | Tipos | `tsconfig.json` activa además `noUnusedLocals` y `noUnusedParameters`. |
| `@azure/msal-browser` y `@azure/msal-react` | 4 y 3 | Inicio de sesión (código de autorización con PKCE, sin secreto) y adquisición de tokens | Es la biblioteca de Microsoft para SPA; no hay secreto de cliente en el navegador. |
| TanStack Query | 5 | Estado del servidor: caché, reintentos, sondeo | Las normas del repositorio piden no copiar resultados de consultas a `useState` (ver [clean-code.md](clean-code.md), `TS-04`). |
| Zod | 3 | Validar lo que devuelve la API | Todo dato externo se valida y el tipo se deriva con `z.infer` (`TS-02`). |
| vitest, Testing Library, msw, jsdom | 3, 16, 2, 25 | Tests | `msw` simula la API a nivel de red, sin tocar `fetch`. |
| ESLint con `typescript-eslint` y `react-hooks` | 9 | Lint | Configuración con comprobación de tipos y reglas de hooks. |

## Estructura de carpetas

```text
frontend/
├── index.html                 # <div id="raiz"> y el script de src/main.tsx
├── vite.config.ts             # puerto 5173 y configuración de vitest (jsdom)
├── public/staticwebapp.config.json
└── src/
    ├── main.tsx               # arranque: MSAL, proveedores y render
    ├── App.tsx                # sesión, cabecera y enrutado por hash
    ├── auth/msal.ts           # instancia de MSAL y ámbitos de la API
    ├── api/
    │   ├── cliente.ts         # pedir(): token, cabecera, validación, errores
    │   ├── consultas.ts       # QueryClient y política de reintentos
    │   └── esquemas.ts        # esquemas Zod, tipos y textos de los motivos
    ├── pantallas/             # Subir, Bandeja, Documento, MiToken
    ├── componentes/           # TarjetaAprobacion, LineaTiempo, TextoResaltado
    └── pruebas/configuracion.ts   # jest-dom para vitest
```

## Flujo de datos

```mermaid
flowchart LR
    Usuario(["Persona"]) --> App["App.tsx<br/>(ruta por hash)"]
    App --> Pantallas["Pantallas<br/>(useQuery / useMutation)"]
    Pantallas --> Pedir["api/cliente.ts<br/>pedir()"]
    Pedir -->|"token de acceso"| Msal["auth/msal.ts<br/>(MSAL)"]
    Msal <-->|"PKCE"| Entra["Entra ID"]
    Pedir -->|"Authorization: Bearer"| API["API REST"]
    API -->|"JSON"| Pedir
    Pedir -->|"safeParse con Zod"| Esquemas["api/esquemas.ts"]
    Pedir --> Pantallas
```

Los componentes no usan `fetch`: todo pasa por `pedir()` (norma `TS-03`).

## Árbol de componentes

```mermaid
flowchart TD
    Main["main.tsx"] --> Msal["MsalProvider"]
    Msal --> Qc["QueryClientProvider"]
    Qc --> App["App"]
    App -->|"sin sesión"| Entrar["Entrar"]
    App -->|"con sesión"| Cab["Cabecera<br/>(Subir, Bandeja, Mi token, Salir)"]
    App --> Ruta{"ruta por hash"}
    Ruta -->|"#/"| Subir["Subir"]
    Ruta -->|"#/bandeja"| Bandeja["Bandeja"]
    Ruta -->|"#/documento/id"| Doc["Documento"]
    Ruta -->|"#/token"| Token["MiToken"]
    Doc --> Linea["LineaTiempo"]
    Doc --> Tarjeta["TarjetaAprobacion"]
    Tarjeta --> Texto["TextoResaltado"]
```

## Inicio de sesión

```mermaid
sequenceDiagram
    participant U as Persona
    participant W as Web
    participant M as MSAL
    participant E as Entra ID
    U->>W: abre la web
    W->>M: initialize y handleRedirectPromise
    alt no hay sesión
        W-->>U: botón Entrar con Microsoft
        U->>W: clic
        W->>E: loginRedirect con el ámbito Expedientes.Usar
        E-->>U: pide credenciales
        E-->>W: vuelve con el código (PKCE)
        W->>M: handleRedirectPromise canjea el código
    end
    M-->>W: cuenta en sessionStorage
    W->>M: setActiveAccount si no hay activa
    W-->>U: cabecera y pantalla de la ruta
```

### Configuración de MSAL

`auth/msal.ts` crea una única `PublicClientApplication` con:

- `clientId`, tenant (en la `authority`) y `redirectUri: location.origin`, tomados de variables `VITE_*`.
- `cacheLocation: "sessionStorage"`: los tokens no se guardan en `localStorage` y se pierden al cerrar la
  pestaña (norma `SEG-07`).
- `ALCANCES_API`: un único ámbito, `api://<id de la API>/Expedientes.Usar`.

### Arranque

`main.tsx` hace, en este orden:

1. `iniciarMsal()`: `pca.initialize()` y `pca.handleRedirectPromise()`. Esto último procesa la vuelta
   de Entra ID tras el login por redirección.
2. Si hay cuentas en la caché y ninguna está activa, activa la primera (`setActiveAccount`).
3. Pinta `<MsalProvider>` y `<QueryClientProvider>` alrededor de `<App />`, dentro de `<StrictMode>`.

Si cualquiera de esos pasos falla, `arrancar()` termina en un `catch` que sustituye el contenido de
`#raiz` por un párrafo con `role="alert"`: «No se ha podido iniciar la sesión con Microsoft. Revisa la
configuración y recarga.» No se muestra el detalle del error.

### Entrar y salir

`App` usa `useIsAuthenticated()`. Sin sesión pinta la pantalla `Entrar`, con un botón que llama a
`instance.loginRedirect({ scopes: ALCANCES_API })`. Con sesión pinta la cabecera, con un botón «Salir» que
llama a `instance.logoutRedirect()`. El login es por redirección, no por ventana emergente.

## Cómo se pide el token a la API

```mermaid
sequenceDiagram
    participant P as Pantalla
    participant C as pedir()
    participant M as MSAL
    participant E as Entra ID
    participant A as API
    P->>C: pedir(ruta, esquema)
    C->>M: acquireTokenSilent(ALCANCES_API)
    alt hay token en caché o se renueva en silencio
        M-->>C: accessToken
    else exige interacción
        M->>E: acquireTokenRedirect
        Note over C,E: la página se redirige y la promesa no se resuelve
    end
    C->>A: fetch con Authorization Bearer
    A-->>C: respuesta JSON
    C->>C: esquema.safeParse
    C-->>P: datos tipados o ErrorApi
```

En `api/cliente.ts`:

- `tokenMsal()` importa `auth/msal` de forma dinámica (así los tests no cargan MSAL), toma la cuenta activa
  (o la primera) y llama a `acquireTokenSilent`. Si MSAL lanza `InteractionRequiredAuthError`, llama a
  `acquireTokenRedirect` y devuelve una promesa que nunca se resuelve, porque la página se va a redirigir.
  Cualquier otro error se propaga.
- `fijarObtenerToken(f)` sustituye esa función. Solo la usan los tests.
- `pedir<T>(ruta, esquema, init)` añade `Authorization: Bearer <token>` y antepone `VITE_API_URL` a la ruta
  (si no existe, usa una ruta relativa).

### Errores y validación de la respuesta

| Situación | Qué hace `pedir()` |
| --- | --- |
| Respuesta no `ok` | Lanza `ErrorApi(estado, mensaje)`. El mensaje es el campo `detail` del JSON si es una cadena; si no, `Error` seguido del código HTTP. |
| Respuesta `ok` que no cumple el esquema | Registra en `console.error` la ruta y los `issues` de Zod (no el cuerpo), y lanza `ErrorApi` con el estado recibido y el mensaje «La respuesta del servidor no tiene el formato esperado». |
| Respuesta `ok` válida | Devuelve `resultado.data`, ya tipado. |

La validación usa `esquema.safeParse`, no `parse`: un cambio de contrato entre API y web se convierte en
un error controlado que las pantallas pintan en un párrafo `role="alert"`, y no en una excepción sin
capturar dentro de un componente.

```mermaid
flowchart TD
    Q["useQuery o useMutation"] --> P["pedir(ruta, esquema)"]
    P --> F["fetch con Bearer"]
    F --> Ok{"¿respuesta ok?"}
    Ok -->|"no"| EA["ErrorApi con el detail<br/>o Error y el código"]
    Ok -->|"sí"| Z{"safeParse"}
    Z -->|"válido"| D["datos tipados"]
    Z -->|"inválido"| EF["console.error de los issues<br/>y ErrorApi de formato"]
    EA --> R{"¿4xx o mutación?"}
    EF --> R
    R -->|"sí"| Pint["la pantalla pinta el error"]
    R -->|"no, y menos de 2 reintentos"| P
    R -->|"no, y ya 2 reintentos"| Pint
    D --> Cache["caché de TanStack Query<br/>y render"]
```

Los esquemas están en `api/esquemas.ts` y reflejan las respuestas de la API: `esquemaYo`, `esquemaSubida`,
`esquemaDocumento` (con `linea_tiempo`, `propuesta`, `validacion`, `texto`, `candidatos` y
`puede_decidir`) y `esquemaPendientes`. El mismo fichero define los estados (`ESTADOS`), los pasos de la
línea de tiempo (`PASOS`) y `MOTIVOS`, que traduce los códigos de validación (`nif_no_coincide`,
`cita_no_literal`, `posible_inyeccion`…) a frases para la persona. Si llega un código que no está en el
mapa, se muestra tal cual.

## Reintentos de las consultas

`api/consultas.ts` crea el `QueryClient` con una función `reintentar(intentos, error)`:

- No reintenta cuando el error es un `ErrorApi` con estado 4xx.
- Reintenta el resto (fallos de red, 5xx y también el `ErrorApi` de formato, que lleva el estado de una
  respuesta `ok`) hasta `MAX_REINTENTOS = 2` veces. Las mutaciones no se reintentan.

Un 4xx significa que la petición es incorrecta o que la persona no puede hacerla (401, 403, 404, 409,
422): repetir la misma petición dará el mismo resultado y solo retrasaría el mensaje de error. Un fallo de
red o un 5xx pueden ser transitorios. Los tests lo comprueban (`consultas.test.tsx`): un 404 en la pantalla
de documento hace exactamente una petición.

## Navegación

La ruta va en el fragmento de la URL (`location.hash`) y `App` escucha `hashchange`. Así el servidor no
necesita conocer las rutas de la aplicación.

| Ruta | Pantalla |
| --- | --- |
| `#/` (y cualquier otra no reconocida) | `Subir` |
| `#/bandeja` | `Bandeja` |
| `#/documento/<id>` | `Documento` |
| `#/token` | `MiToken` |

La cabecera tiene enlaces a Subir, Bandeja y Mi token, y el botón Salir.

## Pantallas

### Subir

Zona para arrastrar un PDF o botón «Elegir archivo» (`<input type="file" accept="application/pdf">`
oculto). Envía un `FormData` con el campo `archivo` a `POST /documentos` mediante `useMutation`. El texto
de ayuda dice que el máximo es 10 MB; lo impone la API, que responde 422 a un PDF mayor (hay un test en el
backend). Al terminar navega a `#/documento/<id>`. Muestra «Subiendo…» y, si falla, el mensaje de la API.

### Bandeja

`GET /pendientes` con `useQuery` y `refetchInterval: 5000`: la lista se refresca cada 5 segundos. Muestra
«Cargando…», el error, un texto de vacío o una tabla con documento, expediente propuesto (o «Ninguno»),
fecha y un botón «Revisar» que abre el documento.

### Documento

`GET /documentos/<id>`. Mientras el estado es `procesando` consulta cada 2 segundos
(`refetchInterval` devuelve `2000`); en los demás estados deja de sondear. Muestra el nombre, un
indicador de estado, el historial (`LineaTiempo`) y:

- si el estado es `pendiente_revision` y `puede_decidir` es verdadero, la `TarjetaAprobacion`;
- si es `pendiente_revision` y `puede_decidir` es falso, un aviso de que espera la revisión de un abogado
  con acceso a los expedientes candidatos.

### Mi token

`GET /yo`. Pinta una tabla con las claims que la API ha leído del token (`oid`, nombre, roles, grupos,
`scopes`, `aud`, `exp`) y una explicación de cada una. **El token en sí no se muestra**: la API no lo
devuelve (hay un test, `test_yo_no_devuelve_token`). Sirve para ver por qué un usuario ve unos
expedientes y otro no.

## Componentes

### TarjetaAprobacion

Recibe el documento y muestra la propuesta (expediente, tipo, confianza en porcentaje y motivo), los avisos
de validación traducidos con `MOTIVOS`, el texto con las citas resaltadas y tres acciones:

| Acción | Validación en el navegador | Cuerpo enviado a `POST /hilos/<id>/decision` |
| --- | --- | --- |
| Aprobar | Ninguna | `{"accion": "aprobar"}` |
| Corregir | Hay que elegir un expediente del desplegable (solo los candidatos) | `{"accion": "corregir", "expediente_id": "..."}` |
| Rechazar | El comentario no puede estar vacío (máximo 500 caracteres) | `{"accion": "rechazar", "comentario": "..."}` |

Al terminar bien, la tarjeta guarda la respuesta en la caché de la consulta del documento
(`setQueryData`) e invalida `["pendientes"]`. Si la API responde **409** (otra persona ya decidió, o la
decisión está reservada), invalida la consulta del documento y la de pendientes para que la pantalla se
refresque con el estado real, y muestra el mensaje de la API. Los botones se desactivan mientras la
mutación está en curso. Esa reserva atómica la hace la API; la web solo se limita a refrescar.

### LineaTiempo

Lista ordenada de los eventos de auditoría. Traduce cada `paso` a una etiqueta («Documento subido»,
«Propuesta del agente», «Decisión del abogado»…) y muestra si el actor es el agente o una persona, con la
fecha en formato `es-ES`.

### TextoResaltado

La API envía la propuesta con las citas como posiciones sobre el texto del documento
(`citas: [{inicio, fin}]`). `trocear(texto, citas)` convierte texto y posiciones en una lista de trozos
`{texto, cita}`:

1. Recorta cada cita al rango `[0, texto.length]` y descarta las vacías.
2. Las ordena por `inicio`.
3. Recorre el texto con un cursor: si una cita empieza antes del cursor (solapa con la anterior) la
   recorta; añade el trozo sin resaltar que hay entre citas y el trozo resaltado.
4. Añade lo que quede al final.

El componente pinta los trozos dentro de un `<pre>`: los de cita como `<mark class="cita">` y el resto como
`<span>`. El texto va como hijo de React, que lo escapa; no se usa `dangerouslySetInnerHTML` (norma
`SEG-05`), así que un documento con marcado HTML no se ejecuta.

## Variables de entorno

| Variable | Para qué sirve | Quién la escribe |
| --- | --- | --- |
| `VITE_TENANT_ID` | Tenant de Entra ID (parte de la `authority`) | En local, `scripts/entra-crear.sh` en `frontend/.env.local`; en Azure, `scripts/azure-subir.sh` al construir |
| `VITE_WEB_CLIENT_ID` | Id de la aplicación de la SPA (`expedientes-web`) | Ídem |
| `VITE_API_CLIENT_ID` | Id de la API; forma el ámbito `api://<id>/Expedientes.Usar` | Ídem |
| `VITE_API_URL` | URL base de la API. En local, el puerto 8010 del host | Ídem |

`frontend/.env.local` no se versiona. Las variables `VITE_*` se incrustan en el paquete al construirlo:
nada de lo que lleven es secreto (son identificadores públicos de Entra ID y la URL de la API).

## Despliegue como Static Web App

`frontend/public/staticwebapp.config.json` se copia a `dist/` y configura la Static Web App:

- `navigationFallback`: cualquier ruta que no sea un fichero se reescribe a `/index.html`, salvo
  `/assets/*`.
- `globalHeaders`: `X-Content-Type-Options: nosniff` y `Referrer-Policy: strict-origin-when-cross-origin`.

El plan es Free y no tiene backend: la web llama directamente a la API de Container Apps, que admite su
origen por CORS. El despliegue completo está en [Despliegue en Azure](13-despliegue-en-azure.md).

## Tests

Se ejecutan con vitest (`npm test`, o `npx vitest run` en la puerta), con entorno `jsdom` y el fichero de
preparación `src/pruebas/configuracion.ts`. Hay **11 tests**; el servidor de `msw` se arranca con
`onUnhandledRequest: "error"`, de modo que cualquier petición no prevista falla el test.

| Fichero | Tests | Qué comprueba |
| --- | --- | --- |
| `api/cliente.test.ts` | 2 | `pedir()` devuelve la respuesta validada; un cuerpo con formato inesperado da `ErrorApi` con el mensaje genérico y registra los problemas de Zod. |
| `api/consultas.test.tsx` | 3 | No se reintentan los 4xx; sí los 5xx y los fallos de red hasta dos veces; un 404 en `Documento` se pinta tras una sola petición. |
| `componentes/TarjetaAprobacion.test.tsx` | 6 | Motivos traducidos y confianza; aprobar envía la decisión; el desplegable muestra el id de cada candidato; corregir exige expediente; rechazar exige comentario; un 409 refresca y muestra el mensaje. |

Los tests sustituyen la obtención del token con `fijarObtenerToken`, por lo que no usan MSAL ni Entra ID.
Más sobre la estrategia general en [Calidad, tests y CI](14-calidad-tests-y-ci.md).

## Dónde está en el código

| Fichero | Qué contiene |
| --- | --- |
| [main.tsx](../frontend/src/main.tsx) | Arranque: inicialización de MSAL, cuenta activa, proveedores y mensaje si falla. |
| [App.tsx](../frontend/src/App.tsx) | Pantalla `Entrar`, cabecera, enrutado por hash. |
| [auth/msal.ts](../frontend/src/auth/msal.ts) | `pca`, `ALCANCES_API`, `iniciarMsal`. |
| [api/cliente.ts](../frontend/src/api/cliente.ts) | `pedir`, `ErrorApi`, `fijarObtenerToken`. |
| [api/consultas.ts](../frontend/src/api/consultas.ts) | `crearClienteConsultas` y `reintentar`. |
| [api/esquemas.ts](../frontend/src/api/esquemas.ts) | Esquemas Zod, tipos, `ESTADOS`, `PASOS`, `MOTIVOS`. |
| [pantallas/](../frontend/src/pantallas) | `Subir`, `Bandeja`, `Documento`, `MiToken`. |
| [componentes/TarjetaAprobacion.tsx](../frontend/src/componentes/TarjetaAprobacion.tsx) | Propuesta, avisos y las tres decisiones. |
| [componentes/TextoResaltado.tsx](../frontend/src/componentes/TextoResaltado.tsx) | `trocear` y el componente que resalta las citas. |
| [componentes/LineaTiempo.tsx](../frontend/src/componentes/LineaTiempo.tsx) | Historial del documento. |
| [public/staticwebapp.config.json](../frontend/public/staticwebapp.config.json) | Configuración de Static Web Apps. |
| [vite.config.ts](../frontend/vite.config.ts) | Puerto 5173 y configuración de vitest. |

<!-- navegacion -->

---

[← 10. API REST](10-api-rest.md) · [Índice](README.md) · [12. Desarrollo en local →](12-desarrollo-local.md)

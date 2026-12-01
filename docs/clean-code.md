# Normas de clean code

Referencia del agente revisor (`.claude/agents/clean-code.md`) y de quien escriba código en
el repo. Son pocas y concretas; las convenciones que ya sigue el código mandan sobre
cualquier norma externa.

## Cómo se aplica

1. **Puerta automática** (`make calidad`, es decir `bash scripts/clean_code.sh`): ruff
   (`check` y `format --check`) y pytest en el backend; `tsc --noEmit`, ESLint y vitest en el
   frontend; y en el gestor TS (`gestor-ts/`), `npm run typecheck`, `npm run lint` y vitest
   contra su base `expedientes_test_ts`, que el script crea si falta. Tiene que estar en verde
   antes de abrir la PR. La prueba de interoperabilidad del gestor TS con el cliente de Python
   no entra en la puerta: se ejecuta con `make tests-ts`.
2. **Revisión del agente `clean-code`**, que es un agente de Claude Code y se ejecuta en
   local, sin claves de API. Revisa el diff contra `main` y devuelve el bloque «Revisión
   clean code», que se pega en la descripción de la PR.
3. **Auditoría ocasional** del repositorio entero (modo `auditoria` del agente).

## Python (backend)

- **PY-01** Nombres de dominio en español (`expediente`, `trabajo`, `candidato`) y sin
  abreviaturas opacas. Lo técnico que ya tiene nombre en inglés (`pool`, `token`) se queda.
- **PY-02** Una función hace una cosa y cabe en una pantalla. Si necesita un comentario para
  separar «pasos», son funciones distintas. Máximo 4 parámetros; a partir de ahí, un modelo.
- **PY-03** Sin SQL, HTTP ni ficheros dentro de nodos de LangGraph ni de handlers de FastAPI:
  van detrás de un puerto (`agente/puertos.py`) o del repositorio (`gestor/repositorio.py`).
  Así el grafo se prueba con dobles y sin red.
- **PY-04** Los nodos del grafo reciben y devuelven estado tipado (modelos de
  `agente/modelos.py`), sin diccionarios sueltos ni claves mágicas.
- **PY-05** Entradas y salidas de la API, de las herramientas MCP y del modelo, con modelos
  Pydantic. La salida de un LLM se valida (`agente/validar.py`) antes de usarla; nunca se
  confía en su forma.
- **PY-06** Los endpoints de FastAPI son finos: validan, autorizan, llaman a una función y
  traducen el error a HTTP. La lógica vive en módulos que se prueban sin el framework.
- **PY-07** Las herramientas MCP son pocas, con nombre de verbo y descripción que el modelo
  pueda entender. Un permiso denegado es un error de herramienta sin datos dentro.
- **PY-08** Nada de `except:` ni de `except Exception: pass`. Se captura lo concreto y, si se
  traduce, se conserva la causa (`raise … from e`).
- **PY-09** Código asíncrono sin llamadas bloqueantes (`requests`, `time.sleep`, lectura de
  PDF pesada en el bucle): `httpx.AsyncClient`, `asyncio.to_thread` o equivalente.
- **PY-10** La configuración sale de `config.py` (`Ajustes`), no de `os.environ` repartido.
  Sin constantes mágicas: un nombre en un único sitio.
- **PY-11** Tipado completo en funciones públicas. Un `# noqa` o `# type: ignore` lleva su
  motivo en el mismo comentario.
- **PY-12** Sin código muerto, sin variables o imports sin uso y sin comentarios que repiten
  lo que dice la línea. Un comentario explica el porqué, y se actualiza con el código.

## TypeScript y React (frontend)

- **TS-01** Nombres en español para el dominio (`Bandeja`, `TarjetaAprobacion`) y componentes
  en PascalCase, uno por fichero. Los hooks empiezan por `use`.
- **TS-02** Todo lo que llega de la API se valida con un esquema de Zod (`api/esquemas.ts`) y
  el tipo se deriva con `z.infer`. Sin `as` para dar forma a datos externos y sin `any`.
- **TS-03** Las llamadas HTTP viven en `api/cliente.ts`; los componentes no usan `fetch`.
- **TS-04** El estado del servidor va con TanStack Query (`useQuery`, `useMutation`) y claves
  de query estables y completas. Tras una mutación se invalida lo que cambia. No se copia el
  resultado de una query a `useState`.
- **TS-05** `useEffect` solo para sincronizar con algo externo. No sirve para derivar estado
  ni para reaccionar a un evento (eso va en el manejador). Las dependencias están completas.
- **TS-06** Un componente que supere unas 150 líneas, o con varios `useState` que cambian
  juntos, se divide o pasa a un hook propio o a `useReducer`.
- **TS-07** Props explícitas y mínimas; sin pasar objetos enteros cuando basta un campo.
  Las listas llevan `key` estable (el id, nunca el índice si la lista cambia).
- **TS-08** Los errores y los estados de carga y vacío se pintan siempre. Un `catch` vacío o
  un `.catch(() => {})` no se admite.
- **TS-09** Sin `eslint-disable`, `@ts-ignore` ni `@ts-expect-error` sin motivo escrito.
- **TS-10** Accesibilidad básica: botones con `<button>`, campos con `<label>`, estados que
  no dependan solo del color.

### El gestor en TypeScript (`gestor-ts/`)

Las normas `TS-*` que no son de React y todas las de seguridad (`SEG-*`) se aplican también al
gestor en TypeScript:

- **TS-01** Nombres de dominio en español (`Llamante`, `ValidadorEntra`, `prepararBaseTest`).
- **TS-02** Lo que llega de fuera se valida: los argumentos y las salidas de las herramientas
  MCP con esquemas de zod (`mcp/servidor-mcp.ts`), sin `any`. Excepción: la respuesta JSON de
  Ollama o de Azure OpenAI en `dominio/embeddings.ts` se lee con un `as` que solo nombra campos
  opcionales de tipo `unknown`, y después se comprueba a mano lo mismo que comprueba
  `embeddings.py`: que el vector sea una lista y que tenga 768 posiciones (cada una se
  convierte con `Number`). Se admite porque es un solo campo de un servicio que el propio
  sistema configura y porque así las dos implementaciones aceptan y rechazan las mismas
  respuestas.
- **TS-08** y **TS-09** Sin `catch` vacíos y sin `eslint-disable` sin motivo escrito.
- **SEG-01** Ni el token, ni el texto de un documento, ni el mensaje de una excepción
  inesperada salen en el log o en la respuesta: se registra el tipo del error.

## Seguridad

- **SEG-01** Ni tokens, ni secretos, ni contraseñas, ni texto de documentos ni de consultas
  aparecen en logs, mensajes de error, respuestas o `console.*`. Se registra el tipo de
  suceso y un identificador, no el contenido.
- **SEG-02** Los secretos salen de variables de entorno; `.env` no se versiona y `.env.example`
  solo lleva valores de ejemplo. Nada de claves en el código ni en los tests.
- **SEG-03** Los permisos se comprueban siempre en el servidor, con las claims de un token ya
  validado (firma, emisor, audiencia, caducidad), nunca con datos que envía el cliente. Ocultar
  un botón en la interfaz no es un control de acceso.
- **SEG-04** SQL siempre parametrizado (`%s` o parámetros con nombre en psycopg). Prohibido
  construirlo con f-strings, `.format` o concatenación, también para nombres de columna: esos
  salen de una lista cerrada.
- **SEG-05** Prohibido `dangerouslySetInnerHTML`, `innerHTML` y `eval`. El texto de un
  documento se pinta como texto (`TextoResaltado`), nunca como HTML.
- **SEG-06** El texto de documentos y de usuarios es dato, no instrucción: no se concatena en
  el prompt sin delimitarlo y lo que el modelo devuelve no ejecuta acciones sin pasar por la
  aprobación humana y los permisos del servidor.
- **SEG-07** El token del navegador no se guarda en `localStorage` ni se pasa por la URL.

## Tests

- **TEST-01** Todo comportamiento nuevo y todo bug corregido llevan su test, en el mismo
  commit. Un bug se reproduce primero con un test que falla.
- **TEST-02** Se prueba comportamiento observable (lo que devuelve, lo que escribe, lo que ve
  el usuario), no detalles internos. En React, se consulta por rol y texto
  (`getByRole`, `findBy…`), no por clases ni por estructura.
- **TEST-03** Nada de red real: el modelo (Ollama), Entra ID y el gestor se sustituyen por
  dobles (`respx`, puertos falsos, `msw`). La única dependencia real admitida es Postgres de
  test, vía `DATABASE_URL_TEST`.
- **TEST-04** Los tests son independientes: limpian lo que crean, no dependen del orden y no
  comparten estado mutable. Sin `sleep` para esperar; se espera a una condición.
- **TEST-05** Los datos de prueba son ficticios y mínimos. Nombres de test que dicen el caso
  (`test_un_lector_no_puede_archivar`), no `test_1`.
- **TEST-06** Cada regla de permisos tiene un test del caso permitido y otro del denegado.

## Checklist del agente revisor

Formato de cada hallazgo: `[BLOQUEANTE]` o `[SUGERENCIA]`, norma, `archivo:línea`, motivo en
una frase y propuesta concreta. No se repite lo que ya marca la puerta automática y no se
inventan problemas.

**`[BLOQUEANTE]`**
1. Cualquier incumplimiento de `SEG-01` a `SEG-07`.
2. Comportamiento nuevo o bug corregido sin test (`TEST-01`); test con red real (`TEST-03`);
   permiso sin test de caso denegado (`TEST-06`).
3. Salida de un LLM o dato externo usado sin validar (`PY-05`, `TS-02`).
4. SQL, HTTP o ficheros dentro de un nodo del grafo o de un handler (`PY-03`, `PY-06`).
5. Excepciones tragadas o sin causa (`PY-08`, `TS-08`); `useEffect` que deriva estado o
   dependencias incompletas (`TS-04`, `TS-05`).
6. `noqa`, `type: ignore`, `eslint-disable` o `@ts-ignore` nuevos sin motivo (`PY-11`, `TS-09`).
7. Código bloqueante en una función `async` (`PY-09`).
8. Lógica nueva que duplica algo que ya existe en el repo, o comentario que el cambio deja
   falso (`PY-12`).

**`[SUGERENCIA]`**
1. Función larga, con varios niveles de abstracción o más de 4 parámetros (`PY-02`).
2. Componente grande o con varios `useState` relacionados (`TS-06`).
3. Nombres poco claros o en inglés donde corresponde español (`PY-01`, `TS-01`).
4. Constantes mágicas o configuración fuera de `config.py` (`PY-10`).
5. Tests acoplados a detalles internos o con nombres vagos (`TEST-02`, `TEST-05`).
6. Accesibilidad mejorable (`TS-10`).

`APROBADO` solo si la puerta está en verde y no hay bloqueantes.

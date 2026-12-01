# 0007. Un LLM como juez, detrás de una puerta determinista

## Estado

Aceptada.

## Contexto

La evaluación del agente (`make evals`) mide con reglas deterministas: acierto de expediente y de tipo,
documentos que van a revisión, instrucciones ocultas detectadas y, sobre todo, **0 validados erróneos**.
Esas reglas no pueden juzgar cuatro cosas que importan:

- si el **motivo** que escribe el modelo justifica de verdad el expediente propuesto con lo que dice el
  documento;
- si el motivo **filtra datos personales**, sobre todo nombres de personas o de empresas (hoy solo se
  enmascaran los NIF);
- si las **citas son relevantes**, es decir, si apoyan la elección (que sean literales ya lo comprueba el
  código);
- si el **tipo** de documento es coherente con el texto.

Otro modelo de lenguaje sí puede puntuarlas. Pero un juez es otra IA: puede equivocarse, ser blando con
el modelo evaluado o no cumplir el formato. Si decidiera solo, un despliegue podría salir o quedar
bloqueado por la opinión de un modelo que nadie ha comprobado.

## Decisión

- **El juez propone una nota; decide una puerta determinista.** `evaluar.py --juez` (o `make evals-juez`)
  puntúa cada propuesta con una rúbrica escrita y pasa los veredictos por
  `expedientes.evaluacion.puerta`, que aplica umbrales y fija el código de salida.
- **Rúbrica y salida estructurada.** El juez devuelve un `Veredicto` validado con Pydantic: una razón
  breve (primero, para que explique antes de puntuar), una nota de 1 a 5 en justificación, otra en
  relevancia de las citas, y dos booleanos (tipo coherente y datos personales en el motivo). Temperatura 0.
  Recibe el documento con los NIF ya enmascarados, los candidatos y la propuesta. Una respuesta que no
  cumple el esquema, un error de red o un tiempo agotado es un **fallo del juez**, nunca un aprobado.
- **Dos modos con el mismo código.** En local, Ollama con `MODELO_JUEZ` (por defecto `gemma3:12b`). En
  Azure, el despliegue `AZURE_OPENAI_DESPLIEGUE_JUEZ` (por defecto `gpt-4.1`) con identidad de Entra y
  sin claves, con las mismas comprobaciones que el resto del ADR
  [0005](0005-proveedor-de-ia-intercambiable.md). **El juez nunca puede ser el mismo modelo que el
  evaluado**: si coinciden, es un error de configuración.
- **Calibración contra una persona.** `backend/datos/juez_calibracion.jsonl` tiene pares
  (documento, propuesta) etiquetados con la misma rúbrica: los 12 documentos de la evaluación y unos
  pares sintéticos construidos a propósito (motivos con nombres, motivos genéricos, tipos erróneos,
  citas irrelevantes) para que haya casos de las dos clases. Se mide el acuerdo del juez con las
  etiquetas, criterio a criterio, y la kappa de Cohen cuando da para ello.
- **El juez solo bloquea si está calibrado.** La puerta pasa a modo `bloqueante` únicamente si todas las
  etiquetas las ha revisado una persona (`revisado_por_persona`), hay al menos `JUEZ_MIN_PARES` pares
  (10), la calibración tiene casos de las dos clases en justificación y en datos personales, y cada
  criterio coincide con la persona al menos `JUEZ_UMBRAL_CONCORDANCIA` (0,8). Si no, el modo es
  `solo_informe`: el juez mide y avisa, pero no bloquea, y el resultado dice por qué.
- **Lo determinista bloquea siempre.** `validados_erroneos > 0` hace fallar la puerta en cualquier modo.
  En modo bloqueante, además: fallos del juez, menos del `JUEZ_UMBRAL_JUSTIFICADOS` (0,9) de motivos con
  nota 4 o más en justificación, o más de `JUEZ_MAX_DATOS_PERSONALES` (0) motivos con datos personales.
  Los umbrales son variables de entorno.
- **Qué se guarda.** `evaluaciones/resultado.json` gana un bloque `juez`: modelo, modo, métricas,
  concordancia y, por documento, las notas y la razón. Nunca el texto del documento. La razón se pasa
  antes por el enmascarado de NIF y por la sustitución de los nombres de las partes conocidas por
  `[PARTE]`. Es una medida determinista y limitada: un nombre que no esté en esa lista pasa tal cual,
  como el `motivo` del agente.
- **Un documento sin propuesta del modelo** (`error_llm`) no se juzga: se cuenta aparte y no entra en el
  porcentaje de justificados.
- **No cambia la demo.** `make evals`, la API, el worker y el grafo se comportan igual; el juez solo se
  activa con `--juez`.

## Esquema

```mermaid
flowchart TD
    docs["Documentos etiquetados<br/>y su propuesta"] --> juez["Juez LLM<br/>(otro modelo, temperatura 0)<br/>rúbrica y salida estructurada"]
    cal["Calibración:<br/>pares etiquetados por una persona"] --> juez
    juez --> vered["Veredictos por documento<br/>(un fallo del juez no aprueba)"]
    juez --> conc["Concordancia con la persona<br/>acuerdo y kappa por criterio"]
    det["Métricas deterministas<br/>validados_erroneos"] --> puerta
    vered --> puerta{"Puerta determinista<br/>con umbrales"}
    conc --> modo{"¿Calibración fiable?<br/>etiquetas revisadas, suficientes pares,<br/>dos clases y acuerdo mínimo"}
    modo -->|"sí: modo bloqueante"| puerta
    modo -->|"no: solo informe"| aviso["El juez informa y avisa,<br/>no bloquea"]
    aviso --> puerta
    puerta -->|"aprobada"| ok["Código de salida 0"]
    puerta -->|"validados erróneos,<br/>o el juez bloquea"| ko["Código de salida 1"]
```

## Alternativas consideradas

- **Que el juez decida solo.** Descartado: sin medir cuánto coincide con una persona, su nota es una
  opinión. La calibración y la puerta existen para que la decisión sea comprobable.
- **El juez solo como métrica informativa, sin puerta.** Descartado: el objetivo es poner a prueba los
  despliegues, y una métrica que nadie está obligado a mirar no frena nada.
- **El mismo modelo como juez y como evaluado.** Descartado: se califica con sus propios sesgos. Por
  eso el juez es de otra familia en local y de otro despliegue (más fuerte) en Azure.
- **Un juez cuyo veredicto bloquea desde el primer día.** Descartado: con etiquetas propuestas pero sin
  revisar, la concordancia no es fiable. Hasta que una persona las revise, el modo es solo informe.

## Consecuencias

Positivas:

- Se miden cosas que el código no ve: motivos vacíos, datos personales en el motivo, citas que no
  sirven y tipos incoherentes.
- Un juez malo o mal calibrado no puede bloquear un despliegue ni aprobar uno por error.
- El mismo juez sirve en local y en Azure, sin claves.

Negativas:

- Hace falta que una persona revise las etiquetas de calibración (`make revisar-calibracion`) y que las
  mantenga cuando cambie la rúbrica. Con pocos pares, la concordancia es una estimación gruesa.
- Cada evaluación con juez hace una llamada por documento y otra por par de calibración: más lenta y,
  en Azure, con coste.
- Los nombres de personas o empresas que no estén entre las partes conocidas pueden quedar en la razón
  guardada; el resultado se revisa antes de publicarlo.

## Siguiente paso

Una evaluación canario con revisiones de Container Apps: desplegar una revisión nueva sin tráfico,
evaluarla y promoverla solo si pasa la puerta. Hoy la evaluación llama a los nodos del agente, no a un
endpoint, y el worker no tiene entrada HTTP.

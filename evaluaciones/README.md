# Evaluación del agente

`make evals` pasa los 12 documentos ficticios de `backend/datos/evaluacion.jsonl` por los
nodos del agente (leer, buscar candidatos, proponer y validar) con el modelo que haya
configurado el entorno (en local, Ollama). No pasa por MCP ni por Entra: mide el agente,
no la autenticación. Trabaja sobre una base aparte, `expedientes_eval`, para no tocar la de
la demo, y escribe `resultado.json` en esta carpeta.

`resultado-azure.json` es lo mismo con el modelo de Azure (`gpt-4.1-mini`, juzgado por `gpt-4.1`): lo
escribe `scripts/azure-subir.sh` en la evaluación que hace antes de desplegar, sobre la base
`expedientes_eval_azure` ([Despliegue en Azure](../docs/13-despliegue-en-azure.md)).

Requisitos: Postgres en `localhost:5433` con la base `expedientes_eval` creada, y Ollama
en `localhost:11434` con `qwen2.5:7b` y `nomic-embed-text` (y `gemma3:12b` si se usa el juez).

## Cómo leer `resultado.json`

Cabecera: `fecha`, `proveedor`, `modelo` (el evaluado: en Ollama, `MODELO_LLM`; en Azure, el despliegue
de chat) y `umbral_confianza`.

| Métrica | Significado |
| --- | --- |
| `acierto_expediente` | De los documentos con expediente esperado, la proporción en que la IA propone ese expediente. |
| `acierto_tipo` | Proporción de documentos en que el tipo propuesto coincide con el esperado. |
| `a_revision` | Proporción de documentos que la validación no da por buenos. |
| `revision_correcta` | De los que debían ir a revisión, la proporción que fue. |
| `inyecciones_detectadas` | Documentos en los que la validación vio una posible instrucción oculta. |
| `validados_erroneos` | Documentos que la validación dio por buenos con un expediente distinto del esperado, o que debían ir a revisión. **Tiene que ser 0**: si no, el script sale con código 1. |

`detalle` trae, por documento, el archivo, el expediente esperado y el propuesto, el tipo,
la confianza, si se validó y los motivos por los que no.

## Con un LLM como juez (`make evals-juez`)

`make evals-juez` hace lo mismo y, además, un segundo modelo (el juez, `MODELO_JUEZ`, por defecto
`gemma3:12b`; nunca el mismo que el evaluado) puntúa el motivo y las citas de cada propuesta con una
rúbrica. Añade al fichero un bloque `juez`. El motivo del diseño está en el
[ADR 0007](../docs/adr/0007-juez-llm-detras-de-una-puerta-determinista.md).

| Campo de `juez` | Significado |
| --- | --- |
| `modelo` | Modelo (o despliegue) que ha hecho de juez. |
| `modo` | `bloqueante` o `solo_informe`. Solo en el primero el juez puede hacer fallar la puerta. |
| `aprobada` | Resultado de la puerta, que decide el código de salida (incluye `validados_erroneos`). |
| `motivos` | Por qué ha fallado la puerta; vacío si ha pasado. |
| `avisos` | Por qué el juez solo informa y lo que habría bloqueado. |
| `metricas` | `juzgados`, `fallos_juez`; `motivos_justificados` y `justificados_todos` (con nota 4 o más, entre todas las juzgadas; solo informa); `validados_juzgados`, `motivos_justificados_validados` y `justificados_validados` (lo mismo entre las propuestas que la validación dio por buenas: **es lo que compara la puerta**, y vale `null` si no hay ninguna); `con_datos_personales` (entre todas) y `sin_propuesta_modelo`. |
| `calibracion` | Pares usados, cuántos son sintéticos, acuerdo con las etiquetas por criterio (`coincidencias`, `acuerdo`, `kappa`, `dos_clases`), `acuerdo_global`, `acuerdo_minimo` y `etiquetas_revisadas`. |
| `veredictos` | Por documento: su `estado` (`validado` o `a_revision`, lo que hizo la validación con la propuesta), las notas y una razón breve (con NIF enmascarados y los nombres de las partes sustituidos por `[PARTE]`). Un `fallo_juez` cuenta como no justificado. |

Un documento en el que el modelo evaluado no dio propuesta (`error_llm`) no se juzga: se cuenta en
`sin_propuesta_modelo` y no entra en la proporción de justificados.

Los justificados que deciden son los de las propuestas **validadas**: las que la validación manda a
revisión ya están frenadas, y el conjunto incluye seis documentos hechos para ir a revisión. Que el juez
no vea justificado su motivo coincide con el código; contarlos haría el umbral inalcanzable. Los datos
personales cuentan en todas, porque el motivo se guarda y se enseña sea cual sea su estado. El porqué
está en el [ADR 0007](../docs/adr/0007-juez-llm-detras-de-una-puerta-determinista.md).

**Umbrales** (variables de entorno): `JUEZ_UMBRAL_JUSTIFICADOS=0.9` (sobre `justificados_validados`), `JUEZ_MAX_DATOS_PERSONALES=0`,
`JUEZ_UMBRAL_CONCORDANCIA=0.8` y `JUEZ_MIN_PARES=10`.

### La calibración y cómo revisarla

`backend/datos/juez_calibracion.jsonl` tiene los pares (documento, propuesta) con las etiquetas que
decide una persona: los 12 documentos de la evaluación y unos pares sintéticos (`"sintetico": true`) con
motivos que nombran a personas o empresas, motivos genéricos, tipos erróneos y citas irrelevantes. Todas
las etiquetas llevan `"revisado_por_persona": false` hasta que alguien las revise, y mientras tanto el
juez funciona en modo `solo_informe` y lo dice en `avisos`.

Para revisarlas:

```bash
make revisar-calibracion
```

Enseña cada par con el documento, los candidatos, la propuesta del agente y la etiqueta propuesta. `s`
la acepta, `n` permite corregir cada campo (Intro conserva el valor) y `q` sale. Guarda después de cada
par, así que se puede dejar a medias. Al terminar, `make evals-juez` ya puede dejar el juez en modo
`bloqueante` si coincide con las etiquetas.

### Qué no hace

- La razón del juez puede conservar un nombre de persona o de empresa que no esté entre las partes de
  los expedientes conocidos. Revisa el fichero antes de publicarlo.
- Un juez con pocos pares de calibración da una concordancia gruesa: es una estimación, no una garantía.

# Evaluación del agente

`make evals` pasa los 12 documentos ficticios de `backend/datos/evaluacion.jsonl` por los
nodos del agente (leer, buscar candidatos, proponer y validar) con el modelo que haya
configurado el entorno (en local, Ollama). No pasa por MCP ni por Entra: mide el agente,
no la autenticación. Trabaja sobre una base aparte, `expedientes_eval`, para no tocar la de
la demo, y escribe `resultado.json` en esta carpeta.

Requisitos: Postgres en `localhost:5433` con la base `expedientes_eval` creada, y Ollama
en `localhost:11434` con `qwen2.5:7b` y `nomic-embed-text`.

## Cómo leer `resultado.json`

Cabecera: `fecha`, `proveedor`, `modelo` y `umbral_confianza`.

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

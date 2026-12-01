# 0002. El token OBO queda fuera del checkpoint

## Estado

Aceptada.

## Contexto

El checkpointer de LangGraph guarda el estado del grafo en Postgres en cada paso, junto con metadatos.
Un token OBO es una credencial con la que se puede archivar a nombre de una persona hasta que caduca.
Si llegara a las tablas del checkpointer, cualquiera con acceso de lectura a la base de datos o a una
copia de seguridad lo obtendría.

LangGraph ofrece dos vías para pasar datos a una ejecución sin ponerlos en el estado: `configurable`
y `context`. El contenido de `configurable` se copia a los metadatos del checkpoint; el de `context`
no se persiste.

## Decisión

- El token OBO viaja **solo** en `context=Contexto(token_obo=...)` (`Contexto` es un `dataclass` con el
  campo `repr=False`). Nunca va en `configurable`, que solo lleva el `thread_id`.
- El estado (`Estado`) contiene ids, enumerados, puntuaciones y posiciones de las citas. Ni el token, ni
  el texto del documento, ni los NIF. Los únicos textos libres son el `motivo` de la propuesta, que
  escribe el modelo y se guarda con los NIF enmascarados (aunque puede nombrar a las partes), y el
  `comentario` de quien decide.
- La reanudación se hace **en la propia petición de la API** que trae la decisión: la API obtiene el OBO
  de esa persona y llama a `reanudar(...)` con él. El worker nunca recibe un token de persona, y la
  ejecución inicial lleva un `Contexto()` vacío.
- El nodo `archivar_con_obo` lee el token del contexto; si falta, falla con `falta_token_obo`.
- Un test (`test_token_no_se_persiste`) ejecuta el recorrido completo y busca el token en
  `checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, `app.hilos`, `app.auditoria` y en los logs. Otro
  (`test_logs_y_checkpoints_sin_tokens_ni_texto`) lo repite a través de la API.

## Esquema

```mermaid
flowchart LR
    decision["POST /hilos/id/decision<br/>con el token de la persona"] --> obo["La API pide el OBO<br/>a Entra ID"]
    obo --> reanudar["reanudar(grafo, id, decisión, obo)"]

    reanudar -->|"context = Contexto(token_obo)"| contexto["Contexto de ejecución<br/>solo en memoria"]
    reanudar -->|"configurable = thread_id"| config["configurable<br/>se copia a los metadatos"]
    contexto --> nodo["archivar_con_obo<br/>usa el token y lo olvida"]

    subgraph postgres["Postgres: lo que se persiste"]
        cp[("checkpoints<br/>checkpoint_writes<br/>checkpoint_blobs")]
        app[("app.hilos<br/>app.auditoria")]
    end

    config --> cp
    nodo -->|"ids, enumerados, puntuaciones,<br/>posiciones; nunca el token"| cp
    nodo --> app
```

## Alternativas consideradas

- **Guardar el token en el estado y reutilizarlo al reanudar.** Caduca antes de que una persona revise
  la bandeja y deja una credencial en reposo.
- **Cifrar el token en el estado.** Añade gestión de claves y sigue persistiendo una credencial viva.
- **Que el worker pida el OBO al reanudar.** Necesitaría el token original de la persona, que tampoco
  debería guardarse.

## Consecuencias

Positivas:

- Las tablas del checkpointer, las copias de seguridad y los logs no contienen credenciales.
- La decisión se atribuye al token fresco de quien decide, no a uno heredado.
- La regla se vigila con un test, no con una convención.

Negativas:

- La reanudación no puede hacerse desde el worker ni de forma diferida: tiene que ocurrir mientras la
  persona tiene su petición en curso.
- Si el archivado falla después de recibir la decisión, el hilo se queda en el nodo y hay que volver a
  la revisión (`reanudar` lo hace) y repetir con un token nuevo.
- Quien añada un nodo tiene que respetar la regla: nada de texto, NIF ni tokens en lo que devuelve.
- El `motivo` y el `comentario` son texto libre y quedan en el checkpoint. El `motivo` llega sin NIF,
  pero el modelo puede escribir en él nombres de las partes aunque el prompt le pide que no lo haga. El
  siguiente paso es seudonimizar esos nombres antes de guardarlos.

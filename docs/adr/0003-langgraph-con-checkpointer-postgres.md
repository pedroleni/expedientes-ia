# 0003. LangGraph con checkpointer en Postgres

## Estado

Aceptada.

## Contexto

El flujo de archivo tiene una pausa que puede durar horas o días: el agente termina su propuesta y espera
a que una persona decida. Hay que conservar el punto exacto del flujo, sobrevivir a reinicios de la API o
del worker, y reanudar con la decisión sin repetir los pasos ya hechos.

## Decisión

- El flujo es un grafo de LangGraph (`agente/grafo.py`). El nodo `revision_humana` llama a `interrupt()`
  y la decisión se reanuda con `Command(resume=...)`. Con `response_schema=Decision`, una decisión
  inválida se rechaza antes de guardarse.
- El estado se guarda con `AsyncPostgresSaver` en la misma base de datos que la aplicación, con el id del
  documento como `thread_id`. Al leer un checkpoint solo se reconstruyen los tipos del estado.
- **Cola de trabajos mínima en Postgres** (`app.trabajos`). El worker toma el trabajo más antiguo con
  `FOR UPDATE SKIP LOCKED` y, al arrancar, devuelve a la cola los que quedaron «en curso». Al retomar
  uno, el grafo sigue desde su último checkpoint (`ainvoke(None, ...)`): no se repiten la llamada al
  modelo ni las auditorías de los pasos ya guardados. Si la parte del agente ya había terminado (el hilo
  espera la revisión, una decisión falló al archivar o al cerrar, o el grafo acabó), el worker no lo
  toca: lo que falta lo hace la API con el OBO de quien decide.
- **Reserva atómica de la decisión.** La API pasa el hilo de `pendiente_revision` a `decidiendo` con un
  único `UPDATE ... WHERE`; solo una petición lo consigue y las demás reciben 409. La reserva **caduca a
  los cinco minutos** (`PLAZO_RESERVA`): si la petición muere sin liberarla, otra puede tomar el relevo.
  Al terminar, o si algo falla, el hilo se libera solo si sigue con su propia reserva. Antes de reservar
  se comprueba, por este orden: que el documento existe y que quien decide comparte grupo con él (404
  en ambos casos, sin revelar que existe); que el hilo se puede decidir (409 si está procesando, con
  error, cerrado o reservado); y la decisión (422 si no hay propuesta que aprobar, 403 si el destino no
  está entre los candidatos o no es de sus grupos). Ninguno de estos rechazos toca el hilo.
- **Cerrojo de arranque.** API, worker y gestor preparan el esquema y las tablas del checkpointer al
  arrancar a la vez. Un cerrojo consultivo de Postgres (`pg_try_advisory_lock`, con pausas y plazo de 60 s)
  los serializa. No se usa `pg_advisory_lock` porque una espera bloqueante podía provocar un ciclo con el
  `CREATE INDEX CONCURRENTLY` del checkpointer que Postgres no detecta.

## Esquema

El grafo, con la pausa en `revision_humana`:

```mermaid
flowchart LR
    inicio(["START"]) --> leer["leer_documento"] --> buscar["buscar_candidatos"] --> proponer["proponer"]
    proponer --> validar["validar"] --> preparar["preparar_revision"] --> revision{{"revision_humana<br/>interrupt()"}}
    revision -->|"aprobar o corregir"| archivar["archivar_con_obo"] --> fin(["END"])
    revision -->|"rechazar"| cerrar["cerrar_rechazado"] --> fin
```

Los estados del hilo en `app.hilos`:

```mermaid
stateDiagram-v2
    [*] --> procesando: la API crea el hilo y el trabajo
    procesando --> pendiente_revision: el worker llega a interrupt()
    procesando --> error: falla el agente
    pendiente_revision --> decidiendo: reserva atómica de la API
    decidiendo --> archivado: aprobar o corregir
    decidiendo --> rechazado: rechazar
    decidiendo --> pendiente_revision: algo falla y se libera
    decidiendo --> decidiendo: la reserva caduca a los 5 minutos y otra petición la toma
    archivado --> [*]
    rechazado --> [*]
```

## Alternativas consideradas

- **Cola de mensajes con una tabla de estados hecha a mano.** Habría que reinventar la serialización del
  estado, la reanudación en el nodo correcto y la idempotencia, y mantener a mano la correspondencia
  entre mensajes y estados.
- **Un grafo sin persistencia y la pausa en la base de datos de la aplicación.** Reanudar obligaría a
  recalcular lo hecho, incluida la llamada al modelo.
- **Un servicio de orquestación externo.** Más piezas que operar para un flujo de ocho nodos.

## Consecuencias

Positivas:

- La pausa humana es una primitiva del framework, no código propio, y sobrevive a reinicios.
- Una sola base de datos que respaldar; el estado de cada hilo se puede inspeccionar con SQL.
- Doble decisión simultánea imposible mientras la reserva está vigente (5 minutos): la segunda petición
  recibe 409.

Negativas:

- La aplicación depende del formato de las tablas del checkpointer y de sus versiones.
- `recuperar_trabajos_en_curso` asume un único worker; con varios devolvería a la cola trabajos ajenos.
- Un paso que se cortó a medias, antes de guardar su checkpoint, se repite entero al retomar el trabajo,
  con su auditoría si ya la había escrito.
- La caducidad de la reserva es un plazo fijo: una decisión que tarde más de cinco minutos podría
  cruzarse con otra petición.

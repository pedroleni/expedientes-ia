"""Worker: toma documentos de la cola `app.trabajos` y ejecuta el grafo hasta la pausa humana.

Se arranca con `python -m expedientes.worker`. La cola vive en Postgres: cada trabajo se
reserva con `FOR UPDATE SKIP LOCKED`, así que varios workers no toman nunca el mismo.
"""

import asyncio
import contextlib
import logging
import signal

from langgraph.graph.state import CompiledStateGraph
from psycopg_pool import AsyncConnectionPool

from expedientes.agente.grafo import ACTOR_AGENTE, NODOS_DE_LA_PERSONA, Contexto, construir_grafo
from expedientes.arranque import construir_servicios, preparar_persistencia
from expedientes.config import obtener_ajustes
from expedientes.db import crear_pool_checkpointer
from expedientes.identidad import ProveedorTokens
from expedientes.registro import RegistroPostgres

logger = logging.getLogger(__name__)

ESPERA_SEGUNDOS = 1.0
LONGITUD_MAXIMA_ERROR = 500

TOMAR_TRABAJO = """
UPDATE app.trabajos SET estado = 'en_curso', intentos = intentos + 1
WHERE id = (
    SELECT id FROM app.trabajos WHERE estado = 'pendiente'
    ORDER BY id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, documento_id
"""


async def recuperar_trabajos_en_curso(pool: AsyncConnectionPool) -> int:
    """Devuelve a la cola los trabajos que dejó a medias un worker caído. Se llama al arrancar.

    Asume un solo worker: con varios, este devolvería a la cola los trabajos que otro está
    procesando en ese momento. Al volver a tomarlos, el grafo sigue desde su último checkpoint.
    """
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "UPDATE app.trabajos SET estado = 'pendiente' WHERE estado = 'en_curso' RETURNING id"
        )
        recuperados = len(await cursor.fetchall())
    if recuperados:
        logger.warning("Recuperados %d trabajos que quedaron en curso", recuperados)
    return recuperados


async def procesar_siguiente(pool: AsyncConnectionPool, grafo: CompiledStateGraph) -> bool:
    """Procesa el trabajo pendiente más antiguo. Devuelve `False` si la cola estaba vacía.

    Si el grafo falla, el trabajo y el hilo quedan en `error` y se audita; no se relanza,
    para que un documento roto no pare la cola.
    """
    async with pool.connection() as conexion:
        cursor = await conexion.execute(TOMAR_TRABAJO)
        trabajo = await cursor.fetchone()
    if trabajo is None:
        return False

    documento_id = str(trabajo["documento_id"])
    try:
        await _ejecutar_grafo(grafo, documento_id)
    except Exception as exc:
        # Solo el tipo: el mensaje se guarda en la tabla de trabajos, no en el log.
        logger.warning("El documento %s ha fallado en el grafo (%s)", documento_id, type(exc).__name__)
        await _marcar_error(pool, trabajo["id"], documento_id, exc)
    else:
        async with pool.connection() as conexion:
            await conexion.execute("UPDATE app.trabajos SET estado = 'hecho' WHERE id = %s", (trabajo["id"],))
        logger.info("Documento %s procesado", documento_id)
    return True


async def _ejecutar_grafo(grafo: CompiledStateGraph, documento_id: str) -> None:
    """Lleva el grafo del documento hasta la pausa humana sin repetir los pasos ya guardados.

    Si el trabajo se relanza (un worker se cayó a mitad), el grafo sigue desde su último
    checkpoint: no se repiten la llamada al modelo ni las auditorías de los pasos hechos.
    Si la parte del agente ya había terminado (el hilo espera a una persona, una decisión
    falló al archivar o al cerrar, o el grafo acabó), no se toca: eso lo hace `reanudar`
    desde la API, con el OBO de quien decide.
    """
    config = {"configurable": {"thread_id": documento_id}}
    # El agente trabaja con su propio token: el contexto va sin OBO.
    contexto = Contexto()
    estado = await grafo.aget_state(config)
    if not estado.next and not estado.values:
        await grafo.ainvoke({"documento_id": documento_id}, config, context=contexto)
    elif estado.next and estado.next not in NODOS_DE_LA_PERSONA:
        await grafo.ainvoke(None, config, context=contexto)
    else:
        logger.info("Documento %s: la parte del agente ya había terminado", documento_id)


async def _marcar_error(
    pool: AsyncConnectionPool, trabajo_id: int, documento_id: str, exc: Exception
) -> None:
    mensaje = f"{type(exc).__name__}: {exc}"[:LONGITUD_MAXIMA_ERROR]
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.trabajos SET estado = 'error', error = %s WHERE id = %s", (mensaje, trabajo_id)
        )
    registro = RegistroPostgres(pool)
    await registro.actualizar_hilo(documento_id, estado="error")
    await registro.auditar(documento_id, "error", ACTOR_AGENTE, {"error": type(exc).__name__})


async def bucle_de_trabajo(
    pool: AsyncConnectionPool, grafo: CompiledStateGraph, parada: asyncio.Event
) -> None:
    """Procesa la cola hasta que se active `parada`; con la cola vacía, espera un segundo."""
    while not parada.is_set():
        try:
            procesado = await procesar_siguiente(pool, grafo)
        except Exception as exc:
            # Por ejemplo, Postgres reiniciándose: se reintenta en la siguiente vuelta.
            logger.warning("No se ha podido tomar o cerrar un trabajo (%s)", type(exc).__name__)
            procesado = False
        if not procesado:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(parada.wait(), ESPERA_SEGUNDOS)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ajustes = obtener_ajustes()
    parada = asyncio.Event()
    bucle = asyncio.get_running_loop()
    for senal in (signal.SIGTERM, signal.SIGINT):
        bucle.add_signal_handler(senal, parada.set)

    pool = await crear_pool_checkpointer(ajustes.database_url)
    try:
        checkpointer = await preparar_persistencia(pool)
        grafo = construir_grafo(construir_servicios(ajustes, pool, ProveedorTokens()), checkpointer)
        await recuperar_trabajos_en_curso(pool)
        logger.info("Worker listo: esperando documentos")
        await bucle_de_trabajo(pool, grafo, parada)
    finally:
        await pool.close()
    logger.info("Worker parado")


if __name__ == "__main__":
    asyncio.run(main())

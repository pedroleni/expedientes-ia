import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

CARPETA_SQL = Path(__file__).resolve().parents[2] / "sql"


def nuevo_pool(url: str, minimo: int = 1, maximo: int = 10) -> AsyncConnectionPool:
    """Pool de conexiones async con filas como diccionarios, todavía sin abrir.

    Sirve para crearlo al construir una app y abrirlo después, en su lifespan.
    """
    return AsyncConnectionPool(
        url,
        min_size=minimo,
        max_size=maximo,
        kwargs={"row_factory": dict_row, "autocommit": True},
        open=False,
    )


async def crear_pool(url: str, minimo: int = 1, maximo: int = 10) -> AsyncConnectionPool:
    """Pool de conexiones async con filas como diccionarios, ya abierto."""
    pool = nuevo_pool(url, minimo, maximo)
    await pool.open()
    return pool


async def aplicar_esquema(pool: AsyncConnectionPool) -> None:
    """Ejecuta en orden los ficheros `sql/*.sql` (son idempotentes)."""
    async with pool.connection() as conexion:
        for fichero in sorted(CARPETA_SQL.glob("*.sql")):
            # Cada fichero lleva varias sentencias, y eso no se puede preparar: sin `prepare=False`
            # fallaría en un pool con `prepare_threshold=0`, como el de `crear_pool_checkpointer`.
            await conexion.execute(fichero.read_text(encoding="utf-8"), prepare=False)


async def crear_pool_checkpointer(url: str, minimo: int = 1, maximo: int = 10) -> AsyncConnectionPool:
    """Pool abierto que comparten el checkpointer de LangGraph y las tablas de la aplicación.

    Lleva lo que pide `AsyncPostgresSaver`: autocommit, filas como diccionarios y sentencias
    preparadas desde la primera ejecución. Además comprueba cada conexión antes de entregarla,
    para recuperarse sola si Postgres se reinicia.
    """
    pool = AsyncConnectionPool(
        url,
        min_size=minimo,
        max_size=maximo,
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": 0},
        check=AsyncConnectionPool.check_connection,
        open=False,
    )
    await pool.open()
    return pool


class ErrorArranque(Exception):
    """No se ha podido preparar la base de datos al arrancar."""


# Clave del cerrojo consultivo con el que se prepara la base al arrancar (un número cualquiera, fijo).
CLAVE_CERROJO_ARRANQUE = 73_102_026
PLAZO_CERROJO_SEGUNDOS = 60.0
PAUSA_CERROJO_SEGUNDOS = 0.2


@asynccontextmanager
async def cerrojo_de_arranque(
    pool: AsyncConnectionPool, plazo: float = PLAZO_CERROJO_SEGUNDOS
) -> AsyncIterator[None]:
    """Serializa entre procesos la preparación de la base (API, worker y gestor arrancan a la vez).

    Se espera con `pg_try_advisory_lock` y pausas, nunca con `pg_advisory_lock`: una sentencia
    bloqueada esperando el cerrojo mantiene abierta su instantánea, y el `CREATE INDEX
    CONCURRENTLY` del checkpointer que lanza quien ya lo tiene espera a que acabe. Ese ciclo
    pasa por la aplicación, Postgres no lo detecta y el arranque se colgaría para siempre.

    El cerrojo vive en una conexión propia, fuera del pool y ociosa mientras dura: no bloquea
    el índice ni le quita al pool las conexiones con las que se prepara la base.
    Lanza `ErrorArranque` si otro proceso lo retiene más de `plazo` segundos.
    """
    async with await psycopg.AsyncConnection.connect(pool.conninfo, autocommit=True) as conexion:
        bucle = asyncio.get_running_loop()
        limite = bucle.time() + plazo
        while not await _tomar_cerrojo(conexion):
            if bucle.time() >= limite:
                raise ErrorArranque(
                    f"Otro proceso tiene el cerrojo de arranque de la base desde hace más de {plazo:g} s"
                )
            await asyncio.sleep(PAUSA_CERROJO_SEGUNDOS)
        try:
            yield
        finally:
            await conexion.execute("SELECT pg_advisory_unlock(%s)", (CLAVE_CERROJO_ARRANQUE,))


async def _tomar_cerrojo(conexion: psycopg.AsyncConnection) -> bool:
    cursor = await conexion.execute("SELECT pg_try_advisory_lock(%s)", (CLAVE_CERROJO_ARRANQUE,))
    (conseguido,) = await cursor.fetchone()
    return bool(conseguido)


async def preparar_esquema(pool: AsyncConnectionPool) -> None:
    """Aplica el esquema con el cerrojo de arranque, para no pisarse con otro proceso."""
    async with cerrojo_de_arranque(pool):
        await aplicar_esquema(pool)

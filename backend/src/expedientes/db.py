from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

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


# Clave del cerrojo consultivo con el que se prepara la base al arrancar (un número cualquiera, fijo).
CLAVE_CERROJO_ARRANQUE = 73_102_026


@asynccontextmanager
async def cerrojo_de_arranque(pool: AsyncConnectionPool) -> AsyncIterator[None]:
    """Serializa entre procesos la preparación de la base (la API y el worker arrancan a la vez).

    Es un cerrojo consultivo de sesión: lo mantiene una conexión del pool mientras las demás
    crean tablas, así que el pool necesita al menos dos conexiones.
    """
    async with pool.connection() as conexion:
        await conexion.execute("SELECT pg_advisory_lock(%s)", (CLAVE_CERROJO_ARRANQUE,))
        try:
            yield
        finally:
            await conexion.execute("SELECT pg_advisory_unlock(%s)", (CLAVE_CERROJO_ARRANQUE,))

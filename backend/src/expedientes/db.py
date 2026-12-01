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
            await conexion.execute(fichero.read_text(encoding="utf-8"))

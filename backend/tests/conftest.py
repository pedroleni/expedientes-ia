import os

import pytest

from expedientes.db import aplicar_esquema, crear_pool

URL_TEST = os.environ.get(
    "DATABASE_URL_TEST",
    "postgresql://expedientes:expedientes@localhost:5433/expedientes_test",
)

TABLAS = [
    "app.trabajos",
    "app.hilos",
    "gestor.documentos",
    "gestor.expedientes",
]


@pytest.fixture(scope="session")
async def pool_sesion():
    pool = await crear_pool(URL_TEST)
    await aplicar_esquema(pool)
    yield pool
    await pool.close()


@pytest.fixture
async def pool(pool_sesion):
    """Pool contra la base de test, con las tablas vacías al empezar cada test.

    La auditoría no admite DELETE (trigger), así que se vacía con TRUNCATE.
    """
    async with pool_sesion.connection() as conexion:
        await conexion.execute(f"TRUNCATE {', '.join(TABLAS)}, app.auditoria CASCADE")
    yield pool_sesion

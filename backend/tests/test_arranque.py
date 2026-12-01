"""Arranque simultáneo de la API, el worker y el gestor sobre una base recién creada.

El checkpointer crea un índice con `CREATE INDEX CONCURRENTLY`, que espera a cualquier
sentencia en curso. Si otro proceso esperase el cerrojo de arranque con una sentencia
bloqueada, el arranque se colgaría para siempre sin que Postgres lo detectase.
"""

import asyncio
import os
import uuid

import psycopg
import pytest

from expedientes.arranque import preparar_persistencia
from expedientes.db import ErrorArranque, cerrojo_de_arranque, crear_pool_checkpointer
from expedientes.gestor.app import crear_app as crear_app_gestor
from expedientes.identidad import ValidadorEntra
from tests.gestor.apoyo import AJUSTES, EmbebedorFalso
from tests.identidad.claves_prueba import CLIENTE_GESTOR, TENANT

URL_TEST = os.environ.get(
    "DATABASE_URL_TEST",
    "postgresql://expedientes:expedientes@localhost:5433/expedientes_test",
)
# Con el fallo, el arranque no acaba nunca: el plazo convierte el cuelgue en un test rojo.
PLAZO_SEGUNDOS = 30


@pytest.fixture
async def base_nueva():
    """URL de una base vacía creada para el test (se borra al acabar)."""
    nombre = f"arranque_{uuid.uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(URL_TEST, autocommit=True) as conexion:
        await conexion.execute(f"CREATE DATABASE {nombre}")
    try:
        yield URL_TEST.rsplit("/", 1)[0] + "/" + nombre
    finally:
        async with await psycopg.AsyncConnection.connect(URL_TEST, autocommit=True) as conexion:
            await conexion.execute(f"DROP DATABASE IF EXISTS {nombre} WITH (FORCE)")


def _gestor(url: str):
    return crear_app_gestor(
        ajustes=AJUSTES.model_copy(update={"database_url": url}),
        validador=ValidadorEntra(TENANT, CLIENTE_GESTOR),
        embeber_consulta=EmbebedorFalso([0.0] * 768),
    )


async def _arrancar_gestor(app) -> None:
    async with app.router.lifespan_context(app):
        pass


async def _tablas(url: str) -> set[str]:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conexion:
        cursor = await conexion.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema IN ('app', 'gestor', 'public')"
        )
        return {fila[0] for fila in await cursor.fetchall()}


async def test_dos_arranques_a_la_vez_sobre_una_base_nueva(base_nueva):
    pools = [await crear_pool_checkpointer(base_nueva) for _ in range(2)]
    try:
        await asyncio.wait_for(
            asyncio.gather(*(preparar_persistencia(pool) for pool in pools)), timeout=PLAZO_SEGUNDOS
        )
    finally:
        for pool in pools:
            await pool.close()

    assert {"app.hilos", "public.checkpoints", "public.checkpoint_migrations"} <= await _tablas(base_nueva)


async def test_el_gestor_prepara_el_esquema_al_arrancar(base_nueva):
    await asyncio.wait_for(_arrancar_gestor(_gestor(base_nueva)), timeout=PLAZO_SEGUNDOS)

    assert {"gestor.documentos", "gestor.expedientes", "app.hilos"} <= await _tablas(base_nueva)


async def test_gestor_api_y_worker_a_la_vez_sobre_una_base_nueva(base_nueva):
    pools = [await crear_pool_checkpointer(base_nueva) for _ in range(2)]
    try:
        await asyncio.wait_for(
            asyncio.gather(
                _arrancar_gestor(_gestor(base_nueva)),
                *(preparar_persistencia(pool) for pool in pools),
            ),
            timeout=PLAZO_SEGUNDOS,
        )
    finally:
        for pool in pools:
            await pool.close()

    assert {"gestor.documentos", "public.checkpoints"} <= await _tablas(base_nueva)


async def test_cerrojo_ocupado_da_un_error_claro_al_agotar_el_plazo(pool):
    async with cerrojo_de_arranque(pool):
        with pytest.raises(ErrorArranque, match="cerrojo de arranque"):
            async with cerrojo_de_arranque(pool, plazo=0.5):
                pass

    # Al soltarlo, otro proceso lo consigue enseguida.
    async with cerrojo_de_arranque(pool, plazo=2):
        pass

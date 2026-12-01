"""Registro en Postgres: auditoría de solo inserción y estado visible de cada hilo."""

from typing import Any

from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

# Columnas de `app.hilos` que se pueden actualizar; el resto las gestiona la base de datos.
CAMPOS_HILO = frozenset(
    {"nombre_archivo", "subido_por", "estado", "expediente_propuesto", "candidatos", "grupos_decision"}
)
CAMPOS_JSON = frozenset({"candidatos"})


class RegistroPostgres:
    """Implementa el puerto `Registro` sobre las tablas `app.auditoria` y `app.hilos`."""

    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def auditar(self, documento_id: str, paso: str, actor: str, detalle: dict[str, Any]) -> None:
        async with self._pool.connection() as conexion:
            await conexion.execute(
                "INSERT INTO app.auditoria (documento_id, paso, actor, detalle) VALUES (%s, %s, %s, %s)",
                (documento_id, paso, actor, Jsonb(detalle)),
            )

    async def actualizar_hilo(self, documento_id: str, **campos: Any) -> None:
        """Crea el hilo si no existe o actualiza solo los campos indicados."""
        desconocidos = set(campos) - CAMPOS_HILO
        if desconocidos:
            raise ValueError(f"Campos de hilo desconocidos: {sorted(desconocidos)}")
        if not campos:
            return

        columnas = list(campos)
        valores = [Jsonb(campos[c]) if c in CAMPOS_JSON else campos[c] for c in columnas]
        consulta = sql.SQL(
            "INSERT INTO app.hilos (documento_id, {columnas}) VALUES (%s, {huecos}) "
            "ON CONFLICT (documento_id) DO UPDATE SET {cambios}, actualizado = now()"
        ).format(
            columnas=sql.SQL(", ").join(sql.Identifier(c) for c in columnas),
            huecos=sql.SQL(", ").join(sql.Placeholder() for _ in columnas),
            cambios=sql.SQL(", ").join(
                sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in columnas
            ),
        )
        async with self._pool.connection() as conexion:
            await conexion.execute(consulta, (documento_id, *valores))

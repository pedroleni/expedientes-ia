"""Acceso a las tablas del gestor documental (esquema `gestor`).

Aquí no se comprueban permisos de quien llama: eso lo hace el servidor MCP con el
token validado. Lo que sí garantiza el repositorio es que la búsqueda nunca sale
de los grupos guardados con el documento al subirlo.
"""

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from expedientes.agente.extractores import extraer_nifs, extraer_numeros_procedimiento
from expedientes.agente.modelos import Candidato

DIMENSION_EMBEDDING = 768
CAMPOS_EXPEDIENTE = ("id", "numero_procedimiento", "titulo", "partes", "grupo", "resumen")


class DocumentoYaArchivado(Exception):
    """El documento ya está archivado en otro expediente; no se mueve."""


def _uuid(valor: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(valor))
    except ValueError:
        return None


def normalizar_nif(nif: str) -> str:
    """Mayúsculas y sin guiones ni espacios, como los devuelve `extraer_nifs`."""
    return nif.replace("-", "").replace(" ", "").upper()


def _literal_vector(valores: Sequence[float]) -> str:
    """Vector en el formato de texto de pgvector, para usarlo con `::vector`."""
    if len(valores) != DIMENSION_EMBEDDING:
        raise ValueError(f"El vector tiene {len(valores)} posiciones y se esperaban {DIMENSION_EMBEDDING}")
    return "[" + ",".join(repr(float(valor)) for valor in valores) + "]"


def _nifs_de_partes(partes: Any) -> list[str]:
    if not isinstance(partes, list):
        return []
    nifs = (parte.get("nif") for parte in partes if isinstance(parte, dict))
    return list(dict.fromkeys(normalizar_nif(nif) for nif in nifs if isinstance(nif, str) and nif))


def _candidato(fila: dict[str, Any], puntuacion: float) -> Candidato:
    return Candidato(
        id=fila["id"],
        numero_procedimiento=fila["numero_procedimiento"],
        titulo=fila["titulo"],
        nifs=_nifs_de_partes(fila["partes"]),
        grupo=fila["grupo"],
        puntuacion=puntuacion,
    )


async def guardar_documento(
    pool: AsyncConnectionPool,
    nombre_archivo: str,
    pdf: bytes,
    texto: str,
    grupos_permitidos: Iterable[str],
    subido_por: str,
) -> str:
    """Guarda el documento en la bandeja y devuelve su id (uuid en texto).

    Los números de procedimiento y los NIF se sacan aquí del texto, para que el
    gestor tenga su propia copia y no dependa de lo que diga quien llama.
    """
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            """
            INSERT INTO gestor.documentos
                (nombre_archivo, pdf, texto, numeros_procedimiento, nifs, grupos_permitidos, subido_por)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                nombre_archivo,
                pdf,
                texto,
                extraer_numeros_procedimiento(texto),
                extraer_nifs(texto),
                sorted(set(grupos_permitidos)),
                subido_por,
            ),
        )
        fila = await cursor.fetchone()
    return str(fila["id"])


async def obtener_documento(pool: AsyncConnectionPool, documento_id: str) -> dict[str, Any] | None:
    """Datos del documento, sin el PDF. `None` si no existe o el id no es un uuid."""
    identificador = _uuid(documento_id)
    if identificador is None:
        return None
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            """
            SELECT id, nombre_archivo, texto, numeros_procedimiento, nifs, grupos_permitidos,
                   subido_por, estado, expediente_id, tipo_documento, archivado_por,
                   archivado_en, creado
            FROM gestor.documentos
            WHERE id = %s
            """,
            (identificador,),
        )
        fila = await cursor.fetchone()
    if fila is None:
        return None
    return {**fila, "id": str(fila["id"])}


async def buscar_expedientes(
    pool: AsyncConnectionPool,
    documento_id: str,
    numero: str | None,
    nifs: Sequence[str],
    embedding_consulta: Sequence[float],
    limite: int = 5,
) -> list[Candidato]:
    """Candidatos para un documento, solo entre los expedientes de sus grupos.

    El filtro por `grupos_permitidos` del documento va en el `WHERE`, antes de
    ordenar. Primero las coincidencias exactas por número de procedimiento o por
    NIF de alguna parte (puntuación 1.0) y después el resto por similitud coseno
    entre la consulta y el resumen del expediente.
    """
    identificador = _uuid(documento_id)
    if identificador is None:
        return []
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            """
            WITH visibles AS (
                SELECT e.id, e.numero_procedimiento, e.titulo, e.partes, e.grupo,
                       (
                           (%(numero)s::text IS NOT NULL AND e.numero_procedimiento = %(numero)s::text)
                           OR EXISTS (
                               SELECT 1
                               FROM jsonb_array_elements(e.partes) AS parte
                               WHERE upper(replace(replace(parte ->> 'nif', '-', ''), ' ', ''))
                                     = ANY(%(nifs)s::text[])
                           )
                       ) AS exacto,
                       coalesce(1 - (e.resumen_embedding <=> %(consulta)s::vector), 0) AS similitud
                FROM gestor.expedientes AS e
                JOIN gestor.documentos AS d ON d.id = %(documento)s
                WHERE e.grupo = ANY(d.grupos_permitidos)
            )
            SELECT id, numero_procedimiento, titulo, partes, grupo, exacto, similitud
            FROM visibles
            ORDER BY exacto DESC, similitud DESC, id
            LIMIT %(limite)s
            """,
            {
                "documento": identificador,
                "numero": numero or None,
                "nifs": [normalizar_nif(nif) for nif in nifs],
                "consulta": _literal_vector(embedding_consulta),
                "limite": limite,
            },
        )
        filas = await cursor.fetchall()
    return [_candidato(fila, 1.0 if fila["exacto"] else float(fila["similitud"])) for fila in filas]


async def describir_expedientes(
    pool: AsyncConnectionPool,
    ids: Sequence[str],
    grupos: frozenset[str] | None,
) -> list[Candidato]:
    """Datos de los expedientes pedidos, en el mismo orden; los que no existen se omiten.

    Con `grupos=None` no se filtra (la aplicación ve todos). Con un conjunto, solo
    los expedientes de esos grupos. Aquí no se puntúa: `puntuacion` vale 0.
    """
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            """
            SELECT id, numero_procedimiento, titulo, partes, grupo
            FROM gestor.expedientes
            WHERE id = ANY(%(ids)s::text[])
              AND (%(sin_filtro)s OR grupo = ANY(%(grupos)s::text[]))
            ORDER BY array_position(%(ids)s::text[], id)
            """,
            {"ids": list(ids), "sin_filtro": grupos is None, "grupos": sorted(grupos or ())},
        )
        filas = await cursor.fetchall()
    return [_candidato(fila, 0.0) for fila in filas]


async def archivar(
    pool: AsyncConnectionPool,
    documento_id: str,
    expediente_id: str,
    tipo: str,
    archivado_por: str,
) -> bool:
    """Archiva el documento en el expediente. Idempotente.

    Devuelve `True` si lo archiva ahora y `False` si ya estaba archivado en ese
    mismo expediente. Lanza `DocumentoYaArchivado` si está en otro expediente y
    `LookupError` si el documento no existe. La fila se bloquea mientras tanto,
    así que dos llamadas a la vez no lo archivan dos veces.
    """
    identificador = _uuid(documento_id)
    if identificador is None:
        raise LookupError("documento_no_encontrado")
    async with pool.connection() as conexion, conexion.transaction():
        cursor = await conexion.execute(
            "SELECT expediente_id FROM gestor.documentos WHERE id = %s FOR UPDATE",
            (identificador,),
        )
        fila = await cursor.fetchone()
        if fila is None:
            raise LookupError("documento_no_encontrado")
        if fila["expediente_id"] is not None:
            if fila["expediente_id"] == expediente_id:
                return False
            raise DocumentoYaArchivado
        await conexion.execute(
            """
            UPDATE gestor.documentos
            SET estado = 'archivado', expediente_id = %s, tipo_documento = %s,
                archivado_por = %s, archivado_en = now()
            WHERE id = %s
            """,
            (expediente_id, tipo, archivado_por, identificador),
        )
    return True


async def insertar_expediente(
    pool: AsyncConnectionPool,
    expediente: dict[str, Any],
    embedding: Sequence[float],
) -> None:
    """Crea el expediente con el embedding de su resumen, o lo actualiza si ya existe.

    `expediente` lleva `id`, `numero_procedimiento`, `titulo`, `partes` (lista de
    `{"nombre", "nif"}`), `grupo` y `resumen`.
    """
    faltan = [campo for campo in CAMPOS_EXPEDIENTE if campo not in expediente]
    if faltan:
        raise ValueError(f"Faltan campos del expediente: {', '.join(faltan)}")
    if not isinstance(expediente["partes"], list):
        raise ValueError("Las partes del expediente deben ser una lista")
    async with pool.connection() as conexion:
        await conexion.execute(
            """
            INSERT INTO gestor.expedientes
                (id, numero_procedimiento, titulo, partes, grupo, resumen, resumen_embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s::vector)
            ON CONFLICT (id) DO UPDATE SET
                numero_procedimiento = EXCLUDED.numero_procedimiento,
                titulo = EXCLUDED.titulo,
                partes = EXCLUDED.partes,
                grupo = EXCLUDED.grupo,
                resumen = EXCLUDED.resumen,
                resumen_embedding = EXCLUDED.resumen_embedding
            """,
            (
                expediente["id"],
                expediente["numero_procedimiento"],
                expediente["titulo"],
                Jsonb(expediente["partes"]),
                expediente["grupo"],
                expediente["resumen"],
                _literal_vector(embedding),
            ),
        )

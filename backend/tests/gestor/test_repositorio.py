"""Repositorio del gestor documental contra la base de test."""

import pytest

from expedientes.agente.modelos import Candidato
from expedientes.gestor import repositorio
from tests.identidad.claves_prueba import GRUPO_LABORAL, GRUPO_MERCANTIL, OID_ANA

from .apoyo import EXP_CONCURSO, EXP_LABORAL, EXP_NORDELIA, TEXTO_DEMANDA, vector

INEXISTENTE = "00000000-0000-4000-8000-000000000000"


async def test_guardar_documento_extrae_numeros_y_nifs(pool):
    documento_id = await repositorio.guardar_documento(
        pool,
        nombre_archivo="demanda.pdf",
        pdf=b"%PDF-1.4 ficticio",
        texto=TEXTO_DEMANDA,
        grupos_permitidos=frozenset({GRUPO_MERCANTIL}),
        subido_por=OID_ANA,
    )

    documento = await repositorio.obtener_documento(pool, documento_id)
    assert documento is not None
    assert documento["id"] == documento_id
    assert documento["nombre_archivo"] == "demanda.pdf"
    assert documento["texto"] == TEXTO_DEMANDA
    assert documento["numeros_procedimiento"] == ["214/2026"]
    assert documento["nifs"] == ["B12345674"]
    assert documento["grupos_permitidos"] == [GRUPO_MERCANTIL]
    assert documento["subido_por"] == OID_ANA
    assert documento["estado"] == "bandeja"
    assert documento["expediente_id"] is None


async def test_obtener_documento_inexistente_o_id_invalido(pool):
    assert await repositorio.obtener_documento(pool, INEXISTENTE) is None
    assert await repositorio.obtener_documento(pool, "no-es-un-uuid") is None


async def test_buscar_exacto_por_numero_y_luego_por_similitud(pool, datos):
    candidatos = await repositorio.buscar_expedientes(
        pool, datos["documento_id"], "214/2026", [], vector(1), limite=5
    )

    assert [c.id for c in candidatos] == ["EXP-001", "EXP-002"]
    assert candidatos[0] == Candidato(
        id="EXP-001",
        numero_procedimiento="214/2026",
        titulo=EXP_NORDELIA["titulo"],
        nifs=["B12345674", "A7654321C"],
        grupo=GRUPO_MERCANTIL,
        puntuacion=1.0,
    )
    assert candidatos[1].puntuacion == pytest.approx(1.0)


async def test_buscar_exacto_por_nif_normalizado(pool, datos):
    # El expediente guarda «B-1234567-4»; el documento trae «B12345674».
    candidatos = await repositorio.buscar_expedientes(
        pool, datos["documento_id"], None, ["B12345674"], vector(1), limite=5
    )

    assert candidatos[0].id == "EXP-001"
    assert candidatos[0].puntuacion == 1.0


async def test_buscar_por_similitud_coseno(pool, datos):
    # La consulta está a medio camino entre el eje 0 y el 1, algo más cerca del 0.
    consulta = vector(0)
    consulta[1] = 0.5

    candidatos = await repositorio.buscar_expedientes(pool, datos["documento_id"], None, [], consulta)

    assert [c.id for c in candidatos] == ["EXP-001", "EXP-002"]
    assert candidatos[0].puntuacion == pytest.approx(1 / (1.25**0.5))
    assert candidatos[1].puntuacion == pytest.approx(0.5 / (1.25**0.5))


async def test_buscar_nunca_sale_de_los_grupos_del_documento(pool, datos):
    candidatos = await repositorio.buscar_expedientes(
        pool, datos["documento_id"], "77/2026", ["12345678Z"], vector(2), limite=5
    )

    assert "EXP-005" not in [c.id for c in candidatos]
    assert {c.grupo for c in candidatos} == {GRUPO_MERCANTIL}


async def test_buscar_respeta_el_limite(pool, datos):
    candidatos = await repositorio.buscar_expedientes(
        pool, datos["documento_id"], None, [], vector(0), limite=1
    )

    assert [c.id for c in candidatos] == ["EXP-001"]


async def test_buscar_documento_inexistente_no_devuelve_nada(pool, datos):
    assert await repositorio.buscar_expedientes(pool, INEXISTENTE, "214/2026", [], vector(0)) == []
    assert await repositorio.buscar_expedientes(pool, "no-es-un-uuid", "214/2026", [], vector(0)) == []


async def test_describir_sin_grupos_ve_todo_y_en_el_orden_pedido(pool, datos):
    expedientes = await repositorio.describir_expedientes(pool, ["EXP-005", "EXP-002", "EXP-999"], None)

    assert [e.id for e in expedientes] == ["EXP-005", "EXP-002"]
    assert expedientes[0].nifs == ["12345678Z", "B1111111H"]


async def test_describir_con_grupos_filtra(pool, datos):
    expedientes = await repositorio.describir_expedientes(
        pool, ["EXP-001", "EXP-005"], frozenset({GRUPO_LABORAL})
    )

    assert [e.id for e in expedientes] == ["EXP-005"]
    assert await repositorio.describir_expedientes(pool, ["EXP-001"], frozenset()) == []


async def test_archivar_es_idempotente(pool, datos):
    documento_id = datos["documento_id"]

    assert await repositorio.archivar(pool, documento_id, "EXP-001", "demanda", OID_ANA) is True
    assert await repositorio.archivar(pool, documento_id, "EXP-001", "demanda", OID_ANA) is False

    documento = await repositorio.obtener_documento(pool, documento_id)
    assert documento["estado"] == "archivado"
    assert documento["expediente_id"] == "EXP-001"
    assert documento["tipo_documento"] == "demanda"
    assert documento["archivado_por"] == OID_ANA
    assert documento["archivado_en"] is not None


async def test_archivar_en_otro_expediente_falla(pool, datos):
    documento_id = datos["documento_id"]
    await repositorio.archivar(pool, documento_id, "EXP-001", "demanda", OID_ANA)

    with pytest.raises(repositorio.DocumentoYaArchivado):
        await repositorio.archivar(pool, documento_id, "EXP-002", "demanda", OID_ANA)


async def test_archivar_documento_inexistente_falla(pool, datos):
    with pytest.raises(LookupError):
        await repositorio.archivar(pool, INEXISTENTE, "EXP-001", "demanda", OID_ANA)


async def test_insertar_expediente_actualiza_si_ya_existe(pool):
    await repositorio.insertar_expediente(pool, EXP_CONCURSO, vector(0))
    await repositorio.insertar_expediente(pool, {**EXP_CONCURSO, "titulo": "Título nuevo"}, vector(1))

    expedientes = await repositorio.describir_expedientes(pool, ["EXP-002"], None)
    assert [e.titulo for e in expedientes] == ["Título nuevo"]


async def test_insertar_expediente_exige_vector_de_768(pool):
    with pytest.raises(ValueError):
        await repositorio.insertar_expediente(pool, EXP_LABORAL, [0.1, 0.2])

"""Permisos del servidor MCP del gestor: cada herramienta por HTTP, con tokens firmados."""

import json
import logging

import httpx
import pytest
import respx

from expedientes.config import obtener_ajustes
from expedientes.gestor import repositorio
from tests.identidad.claves_prueba import GRUPO_LABORAL, GRUPO_MERCANTIL, OID_ANA

from .apoyo import (
    CLIENTE_AJENO,
    EXP_CONCURSO,
    EXP_LABORAL,
    EXP_NORDELIA,
    OID_LUIS,
    TEXTO_DEMANDA,
    URL_GESTOR,
    token_agente,
    token_persona,
    vector,
)

PERMISO_DENEGADO = "permiso_denegado"


def _texto(resultado) -> str:
    return "".join(bloque.text for bloque in resultado.content)


def _denegado(resultado) -> bool:
    """Error de herramienta con el texto exacto y sin ningún dato."""
    return (
        resultado.is_error
        and _texto(resultado) == PERMISO_DENEGADO
        and resultado.structured_content is None
        and len(resultado.content) == 1
    )


async def _documento(pool, documento_id: str) -> dict:
    documento = await repositorio.obtener_documento(pool, documento_id)
    assert documento is not None
    return documento


# --- Archivar ---------------------------------------------------------------


async def test_app_no_puede_archivar(llamar, clave, datos, pool):
    argumentos = {
        "documento_id": datos["documento_id"],
        "expediente_id": "EXP-001",
        "tipo_documento": "demanda",
    }
    # Ni siquiera un token de aplicación que trajera grupos y un rol con el nombre del ámbito.
    reforzado = token_agente(
        clave, roles=["Documentos.Leer", "Documentos.Gestionar"], groups=[GRUPO_MERCANTIL]
    )

    for token in (token_agente(clave), reforzado):
        assert _denegado(await llamar(token, "archivar_documento", argumentos))

    documento = await _documento(pool, datos["documento_id"])
    assert documento["estado"] == "bandeja"
    assert documento["expediente_id"] is None


async def test_persona_sin_grupo_no_archiva(llamar, clave, datos, pool):
    luis = token_persona(clave, OID_LUIS, [GRUPO_LABORAL])

    resultado = await llamar(
        luis,
        "archivar_documento",
        {"documento_id": datos["documento_id"], "expediente_id": "EXP-001", "tipo_documento": "demanda"},
    )

    assert _denegado(resultado)
    assert (await _documento(pool, datos["documento_id"]))["estado"] == "bandeja"


async def test_persona_no_archiva_en_expediente_ajeno_al_documento(llamar, clave, datos, pool):
    # Luis tiene el grupo del expediente laboral, pero el documento es solo del mercantil.
    luis = token_persona(clave, OID_LUIS, [GRUPO_LABORAL])

    resultado = await llamar(
        luis,
        "archivar_documento",
        {"documento_id": datos["documento_id"], "expediente_id": "EXP-005", "tipo_documento": "demanda"},
    )

    assert _denegado(resultado)
    assert (await _documento(pool, datos["documento_id"]))["estado"] == "bandeja"


async def test_persona_con_grupo_archiva_e_idempotente(llamar, clave, datos, pool):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])
    argumentos = {
        "documento_id": datos["documento_id"],
        "expediente_id": "EXP-001",
        "tipo_documento": "demanda",
    }

    primera = await llamar(ana, "archivar_documento", argumentos)
    segunda = await llamar(ana, "archivar_documento", argumentos)

    assert not primera.is_error
    assert primera.structured_content == {"archivado": True, "ya_estaba": False}
    assert not segunda.is_error
    assert segunda.structured_content == {"archivado": True, "ya_estaba": True}
    documento = await _documento(pool, datos["documento_id"])
    assert documento["estado"] == "archivado"
    assert documento["expediente_id"] == "EXP-001"
    assert documento["tipo_documento"] == "demanda"
    assert documento["archivado_por"] == OID_ANA


async def test_archivar_en_otro_expediente_no_mueve_el_documento(llamar, clave, datos, pool):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])
    base = {"documento_id": datos["documento_id"], "tipo_documento": "demanda"}
    await llamar(ana, "archivar_documento", {**base, "expediente_id": "EXP-001"})

    resultado = await llamar(ana, "archivar_documento", {**base, "expediente_id": "EXP-002"})

    assert resultado.is_error
    assert _texto(resultado) == "ya_archivado_en_otro_expediente"
    assert (await _documento(pool, datos["documento_id"]))["expediente_id"] == "EXP-001"


async def test_persona_sin_ambito_no_archiva(llamar, clave, datos):
    # Token delegado de Ana, pero con el ámbito de la API en vez del del gestor.
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL], scp="Expedientes.Usar")

    resultado = await llamar(
        ana,
        "archivar_documento",
        {"documento_id": datos["documento_id"], "expediente_id": "EXP-001", "tipo_documento": "demanda"},
    )

    assert _denegado(resultado)


async def test_archivar_documento_inexistente_es_permiso_denegado(llamar, clave, datos):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])

    resultado = await llamar(
        ana,
        "archivar_documento",
        {
            "documento_id": "00000000-0000-4000-8000-000000000000",
            "expediente_id": "EXP-001",
            "tipo_documento": "demanda",
        },
    )

    assert _denegado(resultado)


# --- Leer -------------------------------------------------------------------


async def test_persona_ajena_no_lee(llamar, clave, datos):
    luis = token_persona(clave, OID_LUIS, [GRUPO_LABORAL])

    resultado = await llamar(luis, "leer_documento", {"documento_id": datos["documento_id"]})

    assert _denegado(resultado)


async def test_persona_del_grupo_lee(llamar, clave, datos):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])

    resultado = await llamar(ana, "leer_documento", {"documento_id": datos["documento_id"]})

    assert not resultado.is_error
    assert resultado.structured_content == {
        "documento_id": datos["documento_id"],
        "texto": TEXTO_DEMANDA,
        "numeros_procedimiento": ["214/2026"],
        "nifs": ["B12345674"],
    }


async def test_app_lee_con_el_rol(llamar, clave, datos):
    resultado = await llamar(token_agente(clave), "leer_documento", {"documento_id": datos["documento_id"]})

    assert not resultado.is_error
    assert resultado.structured_content["texto"] == TEXTO_DEMANDA


async def test_app_sin_rol_no_lee(llamar, clave, datos):
    resultado = await llamar(
        token_agente(clave, roles=["Otra.Cosa"]), "leer_documento", {"documento_id": datos["documento_id"]}
    )

    assert _denegado(resultado)


async def test_app_recibe_no_encontrado_si_el_documento_no_existe(llamar, clave, datos):
    resultado = await llamar(
        token_agente(clave), "leer_documento", {"documento_id": "00000000-0000-4000-8000-000000000000"}
    )

    assert resultado.is_error
    assert _texto(resultado) == "documento_no_encontrado"


async def test_persona_no_sabe_si_un_documento_existe(llamar, clave, datos):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])

    for documento_id in ("00000000-0000-4000-8000-000000000000", "no-es-un-uuid"):
        resultado = await llamar(ana, "leer_documento", {"documento_id": documento_id})
        assert _denegado(resultado)


# --- Buscar -----------------------------------------------------------------


async def test_buscar_filtra_por_grupos_del_documento(llamar, clave, datos, embebedor):
    # El número y los NIF son los del expediente laboral, y la consulta se le parece.
    embebedor.resultado = vector(2)

    resultado = await llamar(
        token_agente(clave),
        "buscar_expedientes",
        {
            "documento_id": datos["documento_id"],
            "numero_procedimiento": EXP_LABORAL["numero_procedimiento"],
            "nifs": ["12345678Z"],
            "consulta": "despido de una trabajadora",
        },
    )

    assert not resultado.is_error
    ids = [candidato["id"] for candidato in resultado.structured_content["candidatos"]]
    assert "EXP-005" not in ids
    assert set(ids) == {"EXP-001", "EXP-002"}
    assert embebedor.consultas == ["despido de una trabajadora"]


async def test_buscar_pone_primero_la_coincidencia_exacta(llamar, clave, datos):
    resultado = await llamar(
        token_agente(clave),
        "buscar_expedientes",
        {
            "documento_id": datos["documento_id"],
            "numero_procedimiento": "214/2026",
            "nifs": [],
            "consulta": "reclamación de cantidad",
        },
    )

    candidatos = resultado.structured_content["candidatos"]
    assert candidatos[0] == {
        "id": "EXP-001",
        "numero_procedimiento": "214/2026",
        "titulo": EXP_NORDELIA["titulo"],
        "nifs": ["B12345674", "A7654321C"],
        "grupo": GRUPO_MERCANTIL,
        "puntuacion": 1.0,
    }
    assert candidatos[1]["id"] == EXP_CONCURSO["id"]
    assert candidatos[1]["puntuacion"] == pytest.approx(1.0)


async def test_persona_no_puede_buscar(llamar, clave, datos):
    ana = token_persona(clave, OID_ANA, [GRUPO_MERCANTIL])

    resultado = await llamar(
        ana,
        "buscar_expedientes",
        {"documento_id": datos["documento_id"], "numero_procedimiento": None, "nifs": [], "consulta": "x"},
    )

    assert _denegado(resultado)


@respx.mock
async def test_buscar_embebe_la_consulta_con_prefijo_de_consulta(llamar, clave, datos):
    # Sin embebedor inyectado, la app usa el cliente real de Ollama (aquí, simulado).
    ajustes = obtener_ajustes()
    ruta = respx.post(f"{ajustes.ollama_url}/api/embed").mock(
        return_value=httpx.Response(200, json={"embeddings": [vector(1)]})
    )

    resultado = await llamar(
        token_agente(clave),
        "buscar_expedientes",
        {
            "documento_id": datos["documento_id"],
            "numero_procedimiento": None,
            "nifs": [],
            "consulta": "concurso",
        },
        embeber_consulta=None,
    )

    assert not resultado.is_error
    assert ruta.call_count == 1
    cuerpo = json.loads(ruta.calls.last.request.content)
    assert cuerpo == {"model": ajustes.modelo_embeddings, "input": "search_query: concurso"}


# --- Describir --------------------------------------------------------------


async def test_describir_app_ve_todos(llamar, clave, datos):
    resultado = await llamar(
        token_agente(clave), "describir_expedientes", {"expediente_ids": ["EXP-005", "EXP-001", "EXP-999"]}
    )

    assert not resultado.is_error
    assert [e["id"] for e in resultado.structured_content["expedientes"]] == ["EXP-005", "EXP-001"]


async def test_describir_persona_solo_ve_los_de_sus_grupos(llamar, clave, datos):
    luis = token_persona(clave, OID_LUIS, [GRUPO_LABORAL])

    resultado = await llamar(luis, "describir_expedientes", {"expediente_ids": ["EXP-001", "EXP-005"]})

    assert not resultado.is_error
    assert [e["id"] for e in resultado.structured_content["expedientes"]] == ["EXP-005"]


# --- Tokens -----------------------------------------------------------------


LISTAR_HERRAMIENTAS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


async def _post_mcp(app, token: str | None) -> httpx.Response:
    """Petición JSON-RPC en bruto a `/mcp`, para ver el código HTTP de la autenticación."""
    cabeceras = {"Accept": "application/json, text/event-stream"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=URL_GESTOR) as http:
            return await http.post("/mcp", json=LISTAR_HERRAMIENTAS, headers=cabeceras)


async def test_sin_token_401(nueva_app):
    respuesta = await _post_mcp(nueva_app(), None)

    assert respuesta.status_code == 401


async def test_token_de_otra_app_401(nueva_app, clave):
    # Firmado por Entra para el gestor y con el rol, pero pedido por otra aplicación.
    respuesta = await _post_mcp(nueva_app(), token_agente(clave, azp=CLIENTE_AJENO))

    assert respuesta.status_code == 401


async def test_token_para_otra_audiencia_401(nueva_app, clave):
    respuesta = await _post_mcp(nueva_app(), token_agente(clave, aud="api://otra-cosa"))

    assert respuesta.status_code == 401


async def test_el_token_no_aparece_en_logs_ni_respuestas(llamar, nueva_app, clave, datos, caplog):
    caplog.set_level(logging.DEBUG)
    luis = token_persona(clave, OID_LUIS, [GRUPO_LABORAL])
    ajeno = token_agente(clave, azp=CLIENTE_AJENO)

    denegado = await llamar(luis, "leer_documento", {"documento_id": datos["documento_id"]})
    rechazo = await _post_mcp(nueva_app(), ajeno)

    # Los rechazos sí quedan en el log, pero sin el token.
    assert "Permiso denegado en leer_documento" in caplog.text
    assert "no lo ha pedido la API" in caplog.text
    for token in (luis, ajeno):
        assert token not in caplog.text
        assert token not in rechazo.text
        assert token not in _texto(denegado)

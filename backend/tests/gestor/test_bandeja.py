"""`POST /bandeja` del gestor y extracción de texto de los PDF."""

import httpx
import pytest

from expedientes.gestor import repositorio
from expedientes.gestor.app import TAMANO_MAXIMO
from expedientes.gestor.texto import extraer_texto
from tests.identidad.claves_prueba import GRUPO_LABORAL, GRUPO_MERCANTIL, OID_ANA

from .apoyo import TEXTO_DEMANDA, URL_GESTOR, pdf_con_texto, pdf_sin_texto, token_agente, token_persona


async def _subir(app, token: str | None, contenido: bytes, nombre: str = "demanda.pdf") -> httpx.Response:
    cabeceras = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=URL_GESTOR) as http:
        return await http.post(
            "/bandeja",
            files={"archivo": (nombre, contenido, "application/pdf")},
            headers=cabeceras,
        )


@pytest.fixture
def ana(clave) -> str:
    return token_persona(clave, OID_ANA, [GRUPO_MERCANTIL, GRUPO_LABORAL])


async def _documentos(pool) -> list[dict]:
    async with pool.connection() as conexion:
        cursor = await conexion.execute("SELECT id FROM gestor.documentos")
        return await cursor.fetchall()


# --- Extracción de texto ----------------------------------------------------


def test_extraer_texto_de_un_pdf():
    texto = extraer_texto(pdf_con_texto(TEXTO_DEMANDA))

    assert "214/2026" in texto
    assert "B12345674" in texto
    assert "reclamación" in texto


def test_extraer_texto_rechaza_lo_que_no_es_pdf():
    with pytest.raises(ValueError, match="no_es_pdf"):
        extraer_texto(b"esto no es un PDF")


def test_extraer_texto_rechaza_un_pdf_roto():
    with pytest.raises(ValueError, match="no_es_pdf"):
        extraer_texto(b"%PDF-1.7\nbasura sin estructura")


def test_extraer_texto_rechaza_un_pdf_sin_texto():
    with pytest.raises(ValueError, match="sin_texto"):
        extraer_texto(pdf_sin_texto())


# --- POST /bandeja ----------------------------------------------------------


async def test_bandeja_rechaza_no_pdf(nueva_app, ana, pool):
    respuesta = await _subir(nueva_app(), ana, b"PK\x03\x04 esto es un zip", "demanda.pdf")

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "El archivo no es un PDF"}
    assert await _documentos(pool) == []


async def test_bandeja_rechaza_pdf_sin_texto(nueva_app, ana, pool):
    respuesta = await _subir(nueva_app(), ana, pdf_sin_texto())

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "El PDF no tiene texto"}
    assert await _documentos(pool) == []


async def test_bandeja_rechaza_mas_de_10_mb(nueva_app, ana, pool):
    contenido = b"%PDF-1.7\n" + b"0" * TAMANO_MAXIMO

    respuesta = await _subir(nueva_app(), ana, contenido)

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "El archivo supera el máximo de 10 MB"}
    assert await _documentos(pool) == []


async def test_bandeja_guarda_grupos_del_token(nueva_app, ana, pool):
    respuesta = await _subir(nueva_app(), ana, pdf_con_texto(TEXTO_DEMANDA), "../../demanda-nordelia.pdf")

    assert respuesta.status_code == 201
    documento_id = respuesta.json()["documento_id"]
    assert set(respuesta.json()) == {"documento_id"}
    documento = await repositorio.obtener_documento(pool, documento_id)
    assert documento is not None
    assert sorted(documento["grupos_permitidos"]) == sorted([GRUPO_MERCANTIL, GRUPO_LABORAL])
    assert documento["subido_por"] == OID_ANA
    assert documento["nombre_archivo"] == "demanda-nordelia.pdf"
    assert documento["numeros_procedimiento"] == ["214/2026"]
    assert documento["estado"] == "bandeja"


async def test_bandeja_sin_token_401(nueva_app, pool):
    respuesta = await _subir(nueva_app(), None, pdf_con_texto(TEXTO_DEMANDA))

    assert respuesta.status_code == 401
    assert await _documentos(pool) == []


async def test_bandeja_no_admite_token_de_aplicacion(nueva_app, clave, pool):
    respuesta = await _subir(nueva_app(), token_agente(clave), pdf_con_texto(TEXTO_DEMANDA))

    assert respuesta.status_code == 403
    assert await _documentos(pool) == []


async def test_salud(nueva_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=nueva_app()), base_url=URL_GESTOR) as http:
        respuesta = await http.get("/salud")

    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok"}

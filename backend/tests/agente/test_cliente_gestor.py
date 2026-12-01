"""Cliente MCP del gestor contra un servidor MCP en memoria (ASGI, sin red)."""

from contextlib import asynccontextmanager
from typing import Any, TypedDict

import httpx2
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from expedientes.agente.cliente_gestor import ClienteGestorMCP
from expedientes.agente.modelos import Candidato
from expedientes.agente.puertos import ErrorGestor, PermisoDenegado

TOKEN = "tok-agente-456"
URL = "http://127.0.0.1:8001/mcp"
CANDIDATO = {
    "id": "EXP-001",
    "numero_procedimiento": "214/2026",
    "titulo": "Nordelia S.L. contra Talleres Arganda S.A.",
    "nifs": ["B12345674"],
    "grupo": "grupo-mercantil",
    "puntuacion": 1.0,
}


class Documento(TypedDict):
    documento_id: str
    texto: str
    numeros_procedimiento: list[str]
    nifs: list[str]


class Busqueda(TypedDict):
    candidatos: list[dict[str, Any]]


class TransporteQueAnota(httpx2.AsyncBaseTransport):
    """Deja pasar las peticiones y anota la cabecera Authorization de cada una."""

    def __init__(self, interno: httpx2.AsyncBaseTransport):
        self.interno = interno
        self.autorizaciones: list[str | None] = []

    async def handle_async_request(self, request):
        self.autorizaciones.append(request.headers.get("authorization"))
        return await self.interno.handle_async_request(request)


@asynccontextmanager
async def gestor_en_memoria():
    servidor = MCPServer("gestor-de-prueba")
    recibidos: dict[str, dict] = {}

    @servidor.tool()
    def leer_documento(documento_id: str) -> Documento:
        return {
            "documento_id": documento_id,
            "texto": "Procedimiento 214/2026",
            "numeros_procedimiento": [],
            "nifs": [],
        }

    @servidor.tool()
    def buscar_expedientes(
        documento_id: str, numero_procedimiento: str | None, nifs: list[str], consulta: str
    ) -> Busqueda:
        recibidos["buscar_expedientes"] = {"numero_procedimiento": numero_procedimiento, "nifs": nifs}
        return {"candidatos": [CANDIDATO]}

    @servidor.tool()
    def describir_expedientes(expediente_ids: list[str]) -> dict:
        # Sin salida tipada: el cliente lo recibe como JSON en texto.
        return {"expedientes": [CANDIDATO] if "EXP-001" in expediente_ids else []}

    @servidor.tool()
    def archivar_documento(documento_id: str, expediente_id: str, tipo_documento: str) -> dict:
        if expediente_id == "EXP-AJENO":
            raise ToolError("permiso_denegado")
        raise ToolError("fallo interno")

    transporte = TransporteQueAnota(httpx2.ASGITransport(app=servidor.streamable_http_app()))
    async with servidor.session_manager.run():
        yield ClienteGestorMCP(URL, transporte=transporte), transporte, recibidos


async def test_lee_con_el_token_en_la_cabecera():
    async with gestor_en_memoria() as (cliente, transporte, _):
        documento = await cliente.leer_documento("doc-1", TOKEN)

    assert documento["texto"] == "Procedimiento 214/2026"
    assert transporte.autorizaciones
    assert set(transporte.autorizaciones) == {f"Bearer {TOKEN}"}


async def test_buscar_y_describir_devuelven_candidatos():
    async with gestor_en_memoria() as (cliente, _, recibidos):
        encontrados = await cliente.buscar_expedientes("doc-1", "214/2026", ["B12345674"], "consulta", TOKEN)
        descritos = await cliente.describir_expedientes(["EXP-001"], TOKEN)

    assert encontrados == [Candidato.model_validate(CANDIDATO)]
    assert descritos == [Candidato.model_validate(CANDIDATO)]
    assert recibidos["buscar_expedientes"] == {"numero_procedimiento": "214/2026", "nifs": ["B12345674"]}


async def test_permiso_denegado():
    async with gestor_en_memoria() as (cliente, _, _):
        with pytest.raises(PermisoDenegado):
            await cliente.archivar_documento("doc-1", "EXP-AJENO", "demanda", TOKEN)


async def test_otro_error_de_herramienta():
    async with gestor_en_memoria() as (cliente, _, _):
        with pytest.raises(ErrorGestor):
            await cliente.archivar_documento("doc-1", "EXP-001", "demanda", TOKEN)


async def test_gestor_inalcanzable_no_muestra_el_token():
    def sin_red(request):
        raise httpx2.ConnectError("sin red", request=request)

    cliente = ClienteGestorMCP(URL, transporte=httpx2.MockTransport(sin_red))
    with pytest.raises(ErrorGestor) as error:
        await cliente.leer_documento("doc-1", TOKEN)

    assert TOKEN not in str(error.value)
    assert error.value.__cause__ is None

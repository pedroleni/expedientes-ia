"""Cliente MCP del gestor documental (transporte streamable HTTP)."""

import json
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult, TextContent

from expedientes.agente.modelos import Candidato
from expedientes.agente.puertos import ErrorGestor, PermisoDenegado

__all__ = ["ClienteGestorMCP", "ErrorGestor", "PermisoDenegado"]

TEXTO_PERMISO_DENEGADO = "permiso_denegado"


class ClienteGestorMCP:
    """Implementa el puerto `ClienteGestor` llamando a las herramientas MCP del gestor.

    Abre una conexión por llamada con el token que corresponde: el del agente para leer
    y el OBO de la persona para archivar. El token solo vive en la cabecera de esa conexión.
    """

    def __init__(
        self,
        url: str,
        *,
        timeout: float = 30.0,
        transporte: httpx2.AsyncBaseTransport | None = None,
    ):
        self._url = url
        self._timeout = timeout
        # Solo para pruebas: permite servir el gestor en memoria (ASGI).
        self._transporte = transporte

    async def leer_documento(self, documento_id: str, token: str) -> dict[str, Any]:
        return await self._llamar("leer_documento", {"documento_id": documento_id}, token)

    async def buscar_expedientes(
        self,
        documento_id: str,
        numero: str | None,
        nifs: list[str],
        consulta: str,
        token: str,
    ) -> list[Candidato]:
        datos = await self._llamar(
            "buscar_expedientes",
            {
                "documento_id": documento_id,
                "numero_procedimiento": numero,
                "nifs": nifs,
                "consulta": consulta,
            },
            token,
        )
        return _candidatos(datos, "candidatos")

    async def describir_expedientes(self, ids: list[str], token: str) -> list[Candidato]:
        datos = await self._llamar("describir_expedientes", {"expediente_ids": ids}, token)
        return _candidatos(datos, "expedientes")

    async def archivar_documento(
        self, documento_id: str, expediente_id: str, tipo: str, token: str
    ) -> dict[str, Any]:
        return await self._llamar(
            "archivar_documento",
            {"documento_id": documento_id, "expediente_id": expediente_id, "tipo_documento": tipo},
            token,
        )

    async def _llamar(self, herramienta: str, argumentos: dict[str, Any], token: str) -> dict[str, Any]:
        cabeceras = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx2.AsyncClient(
                headers=cabeceras, timeout=self._timeout, transport=self._transporte
            ) as http:
                async with Client(streamable_http_client(self._url, http_client=http)) as cliente:
                    resultado = await cliente.call_tool(herramienta, argumentos)
        except Exception as exc:
            # Fallo de red, de autenticación HTTP o de protocolo. Solo se conservan los tipos de error:
            # los mensajes originales podrían repetir argumentos con texto del documento.
            raise ErrorGestor(f"{herramienta}: fallo de conexión ({_tipos(exc)})") from None
        return _contenido(herramienta, resultado)


def _tipos(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        return ", ".join(_tipos(e) for e in exc.exceptions)
    return type(exc).__name__


def _contenido(herramienta: str, resultado: CallToolResult) -> dict[str, Any]:
    textos = [b.text for b in resultado.content if isinstance(b, TextContent)]
    if resultado.is_error:
        if any(TEXTO_PERMISO_DENEGADO in t for t in textos):
            raise PermisoDenegado(herramienta)
        raise ErrorGestor(f"{herramienta}: error de la herramienta")
    if isinstance(resultado.structured_content, dict):
        return resultado.structured_content
    # Respaldo: una herramienta sin salida tipada devuelve el JSON como texto.
    if len(textos) == 1:
        try:
            datos = json.loads(textos[0])
        except ValueError:
            datos = None
        if isinstance(datos, dict):
            return datos
    raise ErrorGestor(f"{herramienta}: respuesta sin contenido estructurado")


def _candidatos(datos: dict[str, Any], clave: str) -> list[Candidato]:
    try:
        return [Candidato.model_validate(c) for c in datos[clave]]
    except (KeyError, TypeError, ValueError):
        # Sin encadenar: el error de validación repetiría los datos recibidos (NIF incluidos).
        raise ErrorGestor(f"respuesta inesperada: falta o es inválida la lista «{clave}»") from None

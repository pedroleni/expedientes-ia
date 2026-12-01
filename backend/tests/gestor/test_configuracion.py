"""Arranque y configuración del gestor: Azure OpenAI, hosts permitidos y URL del recurso MCP."""

import httpx
import pytest

from expedientes.config import Ajustes
from expedientes.ia_azure import ErrorConfiguracionIA

from .apoyo import AJUSTES, URL_GESTOR, token_agente

INICIAR = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "prueba", "version": "1"},
    },
}
CABECERAS_MCP = {"Accept": "application/json, text/event-stream"}
AZURE_COMPLETO = {
    "proveedor_ia": "azure",
    "azure_openai_endpoint": "https://ia.ejemplo.net",
    "azure_openai_despliegue_chat": "chat",
    "azure_openai_despliegue_embeddings": "embeddings",
}


async def _arrancar(app) -> None:
    async with app.router.lifespan_context(app):
        pass


async def _post_mcp(app, base_url: str = URL_GESTOR, token: str | None = None) -> httpx.Response:
    cabeceras = dict(CABECERAS_MCP)
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url) as http:
            return await http.post("/mcp", json=INICIAR, headers=cabeceras)


@pytest.fixture
def sin_claves_de_azure(monkeypatch):
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_AD_TOKEN", raising=False)


# --- Azure OpenAI al arrancar -----------------------------------------------------------


@pytest.mark.usefixtures("sin_claves_de_azure")
async def test_con_azure_incompleto_el_gestor_no_arranca(nueva_app):
    app = nueva_app(ajustes=AJUSTES.model_copy(update={**AZURE_COMPLETO, "azure_openai_endpoint": ""}))

    with pytest.raises(ErrorConfiguracionIA, match="azure_openai_endpoint"):
        await _arrancar(app)


async def test_con_azure_y_una_clave_en_el_entorno_el_gestor_no_arranca(nueva_app, monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "clave")
    app = nueva_app(ajustes=AJUSTES.model_copy(update=AZURE_COMPLETO))

    with pytest.raises(ErrorConfiguracionIA, match="AZURE_OPENAI_API_KEY"):
        await _arrancar(app)


@pytest.mark.usefixtures("sin_claves_de_azure")
async def test_con_azure_completo_el_gestor_arranca(nueva_app):
    await _arrancar(nueva_app(ajustes=AJUSTES.model_copy(update=AZURE_COMPLETO)))


async def test_con_ollama_no_se_comprueba_azure(nueva_app, monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "clave")

    await _arrancar(nueva_app())


# --- Hosts permitidos y URL del recurso ---------------------------------------------------


def test_hosts_permitidos_por_defecto_y_separados_por_comas(monkeypatch):
    monkeypatch.delenv("GESTOR_HOSTS_PERMITIDOS", raising=False)
    monkeypatch.delenv("GESTOR_URL_RECURSO", raising=False)
    por_defecto = Ajustes(_env_file=None)
    assert por_defecto.lista_hosts_gestor == ["gestor:8001", "localhost:8001", "127.0.0.1:8001"]
    assert por_defecto.gestor_url_recurso == "http://gestor:8001/mcp"
    ajustes = Ajustes(_env_file=None, gestor_hosts_permitidos=" gestor.interno:8443 , localhost:8001,, ")
    assert ajustes.lista_hosts_gestor == ["gestor.interno:8443", "localhost:8001"]


async def test_el_gestor_solo_atiende_los_hosts_configurados(nueva_app, clave):
    ajustes = AJUSTES.model_copy(update={"gestor_hosts_permitidos": "gestor.interno:8443"})
    token = token_agente(clave)

    configurado = await _post_mcp(nueva_app(ajustes=ajustes), "http://gestor.interno:8443", token)
    otro = await _post_mcp(nueva_app(ajustes=ajustes), URL_GESTOR, token)

    assert configurado.status_code == 200, configurado.text
    assert otro.status_code == 421


async def test_la_url_del_recurso_sale_de_la_configuracion(nueva_app):
    url = "https://gestor.ejemplo.net/mcp"
    app = nueva_app(ajustes=AJUSTES.model_copy(update={"gestor_url_recurso": url}))

    respuesta = await _post_mcp(app)

    assert respuesta.status_code == 401
    metadatos = "https://gestor.ejemplo.net/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{metadatos}"' in respuesta.headers["www-authenticate"]

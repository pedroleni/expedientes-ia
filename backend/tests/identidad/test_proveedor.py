"""Tokens de aplicación y On-Behalf-Of con MSAL, sustituido por un doble sin red."""

import logging
import traceback
from typing import Any

import msal
import pytest
import requests

from expedientes.config import Ajustes
from expedientes.identidad import proveedor
from expedientes.identidad.proveedor import ProveedorTokens
from expedientes.identidad.tokens_entra import ErrorToken

from .claves_prueba import CLIENTE_API, CLIENTE_GESTOR, TENANT, ClaveDePrueba, claims_entra

SECRETO = "secreto-de-cliente-de-prueba-0123456789"


class AplicacionFalsa:
    """Imita `msal.ConfidentialClientApplication` y apunta cada llamada."""

    def __init__(self, entra: "EntraFalso", client_id: str, **kwargs: Any) -> None:
        self.entra = entra
        self.client_id = client_id
        self.kwargs = kwargs
        self.llamadas: list[tuple[Any, ...]] = []

    def acquire_token_for_client(self, scopes: list[str], **kwargs: Any) -> Any:
        self.llamadas.append(("cliente", scopes))
        return self.entra.responder()

    def acquire_token_on_behalf_of(self, user_assertion: str, scopes: list[str], **kwargs: Any) -> Any:
        self.llamadas.append(("obo", user_assertion, scopes))
        return self.entra.responder()


class EntraFalso:
    def __init__(self) -> None:
        self.aplicaciones: list[AplicacionFalsa] = []
        self.respuesta: Any = {"access_token": "token-emitido", "token_type": "Bearer", "expires_in": 3599}
        self.fallo_al_pedir: Exception | None = None
        self.fallos_al_crear: list[Exception] = []

    def crear(self, client_id: str, **kwargs: Any) -> AplicacionFalsa:
        if self.fallos_al_crear:
            raise self.fallos_al_crear.pop(0)
        aplicacion = AplicacionFalsa(self, client_id, **kwargs)
        self.aplicaciones.append(aplicacion)
        return aplicacion

    def responder(self) -> Any:
        if self.fallo_al_pedir is not None:
            raise self.fallo_al_pedir
        return self.respuesta

    @property
    def llamadas(self) -> list[tuple[Any, ...]]:
        return [llamada for aplicacion in self.aplicaciones for llamada in aplicacion.llamadas]


@pytest.fixture
def entra(monkeypatch: pytest.MonkeyPatch) -> EntraFalso:
    falso = EntraFalso()
    monkeypatch.setattr(msal, "ConfidentialClientApplication", falso.crear)
    return falso


@pytest.fixture
def proveedor_tokens(entra: EntraFalso) -> ProveedorTokens:
    return ProveedorTokens(
        tenant_id=TENANT,
        api_client_id=CLIENTE_API,
        api_client_secret=SECRETO,
        gestor_client_id=CLIENTE_GESTOR,
    )


@pytest.fixture(scope="module")
def token_usuario() -> str:
    return ClaveDePrueba().firmar(claims_entra())


def _textos(exc: BaseException, caplog: pytest.LogCaptureFixture) -> str:
    """Todo lo que podría acabar en un log: mensaje, repr, traza completa y registros."""
    return "\n".join([str(exc), repr(exc), "".join(traceback.format_exception(exc)), caplog.text])


def test_no_crea_la_aplicacion_hasta_el_primer_token(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso
) -> None:
    assert entra.aplicaciones == []


def test_envuelve_una_unica_aplicacion_confidencial(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso, token_usuario: str
) -> None:
    proveedor_tokens.token_agente()
    proveedor_tokens.token_agente()
    proveedor_tokens.token_obo(token_usuario)

    assert len(entra.aplicaciones) == 1
    aplicacion = entra.aplicaciones[0]
    assert aplicacion.client_id == CLIENTE_API
    assert aplicacion.kwargs == {
        "authority": f"https://login.microsoftonline.com/{TENANT}",
        "client_credential": SECRETO,
    }


def test_token_agente_pide_el_default_del_gestor(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso
) -> None:
    assert proveedor_tokens.token_agente() == "token-emitido"
    assert entra.llamadas == [("cliente", [f"api://{CLIENTE_GESTOR}/.default"])]


def test_token_obo_pide_documentos_gestionar_en_nombre_del_usuario(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso, token_usuario: str
) -> None:
    assert proveedor_tokens.token_obo(token_usuario) == "token-emitido"
    assert entra.llamadas == [("obo", token_usuario, [f"api://{CLIENTE_GESTOR}/Documentos.Gestionar"])]


def test_error_de_entra_lleva_codigo_y_descripcion(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso
) -> None:
    entra.respuesta = {
        "error": "invalid_client",
        "error_description": "AADSTS7000215: Invalid client secret provided.",
    }

    with pytest.raises(ErrorToken) as info:
        proveedor_tokens.token_agente()

    assert "invalid_client" in str(info.value)
    assert "AADSTS7000215: Invalid client secret provided." in str(info.value)
    assert info.value.motivo == "entra"


def test_error_obo_no_contiene_el_token(
    proveedor_tokens: ProveedorTokens,
    entra: EntraFalso,
    token_usuario: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    otro_jwt = ClaveDePrueba(kid="otra").firmar(claims_entra(oid="otro"))
    entra.respuesta = {
        "error": "invalid_grant",
        "error_description": f"AADSTS50013: Assertion failed: {token_usuario} (también {otro_jwt})",
    }

    with pytest.raises(ErrorToken) as info:
        proveedor_tokens.token_obo(token_usuario)

    textos = _textos(info.value, caplog)
    assert "invalid_grant" in str(info.value)
    assert "AADSTS50013" in str(info.value)
    assert token_usuario not in textos
    assert otro_jwt not in textos
    for fragmento in token_usuario.split("."):
        assert fragmento not in textos


def test_error_no_contiene_el_secreto(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    entra.respuesta = {"error": "invalid_client", "error_description": f"El secreto {SECRETO} no vale"}

    with pytest.raises(ErrorToken) as info:
        proveedor_tokens.token_agente()

    assert SECRETO not in _textos(info.value, caplog)


@pytest.mark.parametrize("respuesta", [{}, {"access_token": ""}, {"access_token": None}, None, "texto"])
def test_respuesta_sin_access_token_da_error(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso, respuesta: Any
) -> None:
    entra.respuesta = respuesta

    with pytest.raises(ErrorToken) as info:
        proveedor_tokens.token_agente()

    assert info.value.motivo == "entra"


@pytest.mark.parametrize("token", ["", "   "])
def test_token_obo_sin_token_de_usuario_no_llama_a_entra(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso, token: str
) -> None:
    with pytest.raises(ErrorToken):
        proveedor_tokens.token_obo(token)

    assert entra.aplicaciones == []


def test_fallo_de_red_da_error_sin_el_token(
    proveedor_tokens: ProveedorTokens,
    entra: EntraFalso,
    token_usuario: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    entra.fallo_al_pedir = requests.ConnectionError(f"sin conexión al enviar {token_usuario}")

    with pytest.raises(ErrorToken) as info:
        proveedor_tokens.token_obo(token_usuario)

    assert info.value.motivo == "red"
    assert token_usuario not in _textos(info.value, caplog)


def test_si_falla_al_crear_la_aplicacion_lo_reintenta(
    proveedor_tokens: ProveedorTokens, entra: EntraFalso
) -> None:
    entra.fallos_al_crear = [
        requests.ConnectionError("sin red"),
        ValueError("Unable to get authority configuration"),
    ]

    with pytest.raises(ErrorToken) as sin_red:
        proveedor_tokens.token_agente()
    with pytest.raises(ErrorToken) as tenant_erroneo:
        proveedor_tokens.token_agente()
    assert proveedor_tokens.token_agente() == "token-emitido"

    assert sin_red.value.motivo == "red"
    assert tenant_erroneo.value.motivo == "configuracion"
    assert len(entra.aplicaciones) == 1


def test_sin_parametros_lee_la_configuracion(monkeypatch: pytest.MonkeyPatch, entra: EntraFalso) -> None:
    ajustes = Ajustes(
        entra_tenant_id=TENANT,
        api_client_id=CLIENTE_API,
        api_client_secret=SECRETO,
        gestor_client_id=CLIENTE_GESTOR,
    )
    monkeypatch.setattr(proveedor, "obtener_ajustes", lambda: ajustes)

    ProveedorTokens().token_agente()

    aplicacion = entra.aplicaciones[0]
    assert aplicacion.client_id == CLIENTE_API
    assert aplicacion.kwargs["authority"] == f"https://login.microsoftonline.com/{TENANT}"
    assert aplicacion.kwargs["client_credential"] == SECRETO
    assert aplicacion.llamadas == [("cliente", [f"api://{CLIENTE_GESTOR}/.default"])]


@pytest.mark.parametrize("vacio", ["tenant_id", "api_client_id", "api_client_secret", "gestor_client_id"])
def test_configuracion_incompleta_no_llama_a_entra(entra: EntraFalso, vacio: str) -> None:
    valores = {
        "tenant_id": TENANT,
        "api_client_id": CLIENTE_API,
        "api_client_secret": SECRETO,
        "gestor_client_id": CLIENTE_GESTOR,
    }
    valores[vacio] = ""

    with pytest.raises(ErrorToken) as info:
        ProveedorTokens(**valores).token_agente()

    assert info.value.motivo == "configuracion"
    assert entra.aplicaciones == []

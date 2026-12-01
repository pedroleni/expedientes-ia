"""Tokens que la API pide a Entra ID para hablar con el gestor documental."""

import logging
import re
import threading
from collections.abc import Callable
from typing import Any

import msal
import requests

from expedientes.config import obtener_ajustes
from expedientes.identidad.tokens_entra import AUTORIDAD_ENTRA, ErrorToken

logger = logging.getLogger(__name__)

AMBITO_GESTOR_OBO = "Documentos.Gestionar"
# Un JWT compacto: la cabecera y la carga útil empiezan por «eyJ» ('{"' en base64url).
_PATRON_JWT = re.compile(r"eyJ[\w-]*\.[\w-]+\.[\w-]*")


class ProveedorTokens:
    """Pide tokens a Entra ID con la identidad de la API.

    Envuelve una única `msal.ConfidentialClientApplication`, que guarda en memoria su
    caché de tokens:

    - `token_agente()`: token de aplicación (client credentials) para el gestor. MSAL
      lo reutiliza de su caché hasta poco antes de que caduque.
    - `token_obo(token_usuario)`: token On-Behalf-Of para actuar en el gestor en
      nombre de la persona que aprueba.

    Las llamadas son bloqueantes (HTTP con `requests`); desde código async conviene
    usar `asyncio.to_thread`. La aplicación de MSAL se crea con la primera petición,
    porque al construirse ya consulta por red la configuración del tenant.
    """

    def __init__(
        self,
        tenant_id: str | None = None,
        api_client_id: str | None = None,
        api_client_secret: str | None = None,
        gestor_client_id: str | None = None,
    ) -> None:
        if None in (tenant_id, api_client_id, api_client_secret, gestor_client_id):
            ajustes = obtener_ajustes()
            tenant_id = ajustes.entra_tenant_id if tenant_id is None else tenant_id
            api_client_id = ajustes.api_client_id if api_client_id is None else api_client_id
            api_client_secret = ajustes.api_client_secret if api_client_secret is None else api_client_secret
            gestor_client_id = ajustes.gestor_client_id if gestor_client_id is None else gestor_client_id

        self._configurado = all((tenant_id, api_client_id, api_client_secret, gestor_client_id))
        self._autoridad = f"{AUTORIDAD_ENTRA}/{tenant_id}"
        self._client_id = api_client_id
        self._secreto = api_client_secret
        self._ambitos_agente = [f"api://{gestor_client_id}/.default"]
        self._ambitos_obo = [f"api://{gestor_client_id}/{AMBITO_GESTOR_OBO}"]
        self._aplicacion: msal.ConfidentialClientApplication | None = None
        self._cerrojo = threading.Lock()

    def token_agente(self) -> str:
        """Token de aplicación para el gestor (su `roles` trae los permisos de la API)."""
        resultado = self._pedir(lambda aplicacion: aplicacion.acquire_token_for_client(self._ambitos_agente))
        return self._access_token(resultado)

    def token_obo(self, token_usuario: str) -> str:
        """Token para el gestor en nombre del usuario, a partir de su token ya validado."""
        if not isinstance(token_usuario, str) or not token_usuario.strip():
            raise ErrorToken("Falta el token del usuario para pedir el OBO", motivo="formato")
        resultado = self._pedir(
            lambda aplicacion: aplicacion.acquire_token_on_behalf_of(token_usuario, self._ambitos_obo)
        )
        return self._access_token(resultado, token_usuario)

    def _pedir(self, llamada: Callable[[msal.ConfidentialClientApplication], Any]) -> Any:
        if not self._configurado:
            logger.warning("Falta configurar la identidad de la API en Entra ID")
            raise ErrorToken("Falta configurar la identidad de la API en Entra ID", motivo="configuracion")
        # Del fallo solo se guarda el tipo: el mensaje o la petición adjunta podrían
        # llevar el token o el secreto.
        try:
            return llamada(self._msal())
        except requests.RequestException as exc:
            tipo, motivo, mensaje = type(exc).__name__, "red", "No se ha podido contactar con Entra ID"
        except ValueError as exc:
            # MSAL lo lanza, por ejemplo, si Entra no reconoce el tenant de la autoridad.
            tipo, motivo, mensaje = type(exc).__name__, "configuracion", "Entra ID no acepta la configuración"
        logger.warning("%s (%s)", mensaje, tipo)
        # Se lanza fuera del `except` para no encadenar la excepción original.
        raise ErrorToken(f"{mensaje} ({tipo})", motivo=motivo)

    def _msal(self) -> msal.ConfidentialClientApplication:
        with self._cerrojo:
            if self._aplicacion is None:
                self._aplicacion = msal.ConfidentialClientApplication(
                    self._client_id,
                    authority=self._autoridad,
                    client_credential=self._secreto,
                )
            return self._aplicacion

    def _access_token(self, resultado: Any, *secretos: str) -> str:
        if isinstance(resultado, dict):
            token = resultado.get("access_token")
            if isinstance(token, str) and token:
                return token
            error = resultado.get("error") or "sin_codigo"
            descripcion = resultado.get("error_description") or "sin descripción"
        else:
            error, descripcion = "respuesta_inesperada", "MSAL no ha devuelto un diccionario"
        mensaje = _ocultar(
            f"Entra ID no ha devuelto un token: {error}: {descripcion}", self._secreto, *secretos
        )
        logger.warning("%s", mensaje)
        raise ErrorToken(mensaje, motivo="entra")


def _ocultar(texto: str, *secretos: str | None) -> str:
    """Quita del texto los secretos dados y cualquier cosa con forma de JWT."""
    for secreto in secretos:
        if secreto:
            texto = texto.replace(secreto, "[oculto]")
    return _PATRON_JWT.sub("[token]", texto)

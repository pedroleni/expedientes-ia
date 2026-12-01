"""Validación de tokens de acceso v2 de Entra ID y dependencia de FastAPI.

El token nunca aparece en excepciones, logs ni respuestas: los errores llevan un
mensaje genérico y un `motivo` interno sacado de una lista cerrada.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

logger = logging.getLogger(__name__)

AUTORIDAD_ENTRA = "https://login.microsoftonline.com"
AMBITO_API = "Expedientes.Usar"
ALGORITMOS = ["RS256"]
# Entra siempre las emite; si falta alguna, el token no es de Entra.
CLAIMS_OBLIGATORIAS = ["exp", "iat", "nbf", "iss", "aud", "tid", "oid"]
# Tolerancia ante relojes algo desincronizados al comprobar exp, nbf e iat.
MARGEN_RELOJ_SEGUNDOS = 60
MENSAJE_TOKEN_NO_VALIDO = "Token no válido"

# Del más concreto al más general: varias excepciones de PyJWT heredan de otras.
_MOTIVOS_PYJWT: tuple[tuple[type[Exception], str], ...] = (
    (jwt.ExpiredSignatureError, "caducado"),
    (jwt.ImmatureSignatureError, "aun_no_valido"),
    (jwt.InvalidAudienceError, "audiencia"),
    (jwt.InvalidIssuerError, "emisor"),
    (jwt.MissingRequiredClaimError, "falta_claim"),
    (jwt.InvalidSignatureError, "firma"),
    (jwt.PyJWKClientConnectionError, "jwks"),
    (jwt.PyJWKClientError, "clave"),
    (jwt.InvalidAlgorithmError, "algoritmo"),
    (jwt.DecodeError, "formato"),
    (jwt.PyJWTError, "no_valido"),
)
# Motivos que apuntan a un problema de nuestro lado y no del token.
_MOTIVOS_DEL_SERVIDOR = {"jwks", "inesperado"}


class ErrorToken(Exception):
    """No se ha podido validar u obtener un token.

    El mensaje nunca incluye el token. `motivo` es un código interno (por ejemplo,
    «caducado» o «audiencia») que sirve para el log y los tests, nunca para el cliente.
    """

    def __init__(self, mensaje: str = MENSAJE_TOKEN_NO_VALIDO, motivo: str = "no_valido") -> None:
        super().__init__(mensaje)
        self.motivo = motivo


@dataclass(frozen=True)
class Identidad:
    """Quién llama, según las claims de un token ya validado. No guarda el token."""

    oid: str
    nombre: str | None
    tenant: str
    scopes: frozenset[str] = frozenset()
    roles: frozenset[str] = frozenset()
    grupos: frozenset[str] = frozenset()
    # Verdadero si el token no trae `scp` y sí `roles` (flujo client credentials).
    es_aplicacion: bool = False
    # Claim `azp`: client id de la aplicación que pidió el token.
    app_id: str | None = None
    # Claims `aud` y `exp`, para poder mostrarlas sin volver a leer el token.
    audiencia: str | None = None
    expira: int | None = None


class ValidadorEntra:
    """Valida tokens de acceso v2 de Entra ID emitidos para una aplicación concreta."""

    def __init__(self, tenant_id: str, audiencia: str, jwks: PyJWKClient | None = None) -> None:
        self._tenant_id = tenant_id
        self._audiencia = audiencia
        self.emisor = f"{AUTORIDAD_ENTRA}/{tenant_id}/v2.0"
        # Sin caché por `kid` (no caduca nunca): así una clave retirada deja de valer
        # en cuanto expira la caché del conjunto de claves.
        if jwks is None:
            jwks = PyJWKClient(
                f"{AUTORIDAD_ENTRA}/{tenant_id}/discovery/v2.0/keys",
                cache_jwk_set=True,
                lifespan=300,
                timeout=10,
            )
        self._jwks = jwks

    def validar(self, token: str) -> Identidad:
        """Comprueba firma, algoritmo, audiencia, emisor, fechas y tenant.

        Lanza `ErrorToken` con un mensaje genérico si algo falla. Puede consultar
        el JWKS de Entra por red (bloqueante), con caché de cinco minutos.
        """
        try:
            identidad = self._validar(token)
        except ErrorToken as exc:
            motivo = exc.motivo
        except Exception as exc:  # cualquier fallo, también uno inesperado, rechaza el token
            motivo = _motivo(exc)
            if motivo in _MOTIVOS_DEL_SERVIDOR:
                logger.warning(
                    "No se ha podido validar un token de Entra (%s, %s)", motivo, type(exc).__name__
                )
        else:
            return identidad
        # Se lanza fuera del `except` para no encadenar la excepción original.
        logger.info("Token de Entra rechazado: %s", motivo)
        raise ErrorToken(MENSAJE_TOKEN_NO_VALIDO, motivo)

    def _validar(self, token: str) -> Identidad:
        if not self._tenant_id or not self._audiencia:
            logger.warning("Falta configurar el tenant o la audiencia de Entra ID")
            raise ErrorToken(motivo="configuracion")
        if not isinstance(token, str) or not token.strip():
            raise ErrorToken(motivo="formato")

        # Comprobaciones baratas antes de ir a por la clave (y quizá a la red).
        cabecera = jwt.get_unverified_header(token)
        if cabecera.get("alg") not in ALGORITMOS:
            raise ErrorToken(motivo="algoritmo")
        kid = cabecera.get("kid")
        if not isinstance(kid, str) or not kid:
            raise ErrorToken(motivo="clave")

        clave = self._jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            clave.key,
            algorithms=ALGORITMOS,
            audience=self._audiencia,
            issuer=self.emisor,
            leeway=MARGEN_RELOJ_SEGUNDOS,
            options={
                "require": CLAIMS_OBLIGATORIAS,
                "strict_aud": True,
                "enforce_minimum_key_length": True,
            },
        )
        if claims["tid"] != self._tenant_id:
            raise ErrorToken(motivo="tenant")
        return _identidad_desde_claims(claims)


def _motivo(exc: Exception) -> str:
    for tipo, motivo in _MOTIVOS_PYJWT:
        if isinstance(exc, tipo):
            return motivo
    return "inesperado"


def _identidad_desde_claims(claims: dict[str, Any]) -> Identidad:
    oid = _cadena(claims, "oid")
    if not oid:
        raise ErrorToken(motivo="claims")
    scp = _cadena(claims, "scp")
    roles = _conjunto(claims, "roles")
    return Identidad(
        oid=oid,
        nombre=_cadena(claims, "name"),
        tenant=claims["tid"],
        scopes=frozenset(scp.split()) if scp else frozenset(),
        roles=roles,
        grupos=_conjunto(claims, "groups"),
        es_aplicacion=scp is None and bool(roles),
        app_id=_cadena(claims, "azp"),
        audiencia=claims["aud"],
        expira=int(claims["exp"]),
    )


def _cadena(claims: dict[str, Any], nombre: str) -> str | None:
    valor = claims.get(nombre)
    if valor is not None and not isinstance(valor, str):
        raise ErrorToken(motivo="claims")
    return valor


def _conjunto(claims: dict[str, Any], nombre: str) -> frozenset[str]:
    valor = claims.get(nombre)
    if valor is None:
        return frozenset()
    if not isinstance(valor, list) or not all(isinstance(elemento, str) for elemento in valor):
        raise ErrorToken(motivo="claims")
    return frozenset(valor)


# Público para que una ruta pueda pedir también el token en bruto (por ejemplo, para
# el OBO): FastAPI resuelve una sola vez por petición la misma dependencia.
esquema_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="EntraID",
    bearerFormat="JWT",
    description="Token de acceso v2 de Entra ID",
)


def dependencia_identidad(validador: ValidadorEntra, *, ambito: str = AMBITO_API) -> Callable[..., Identidad]:
    """Dependencia de FastAPI que exige `Authorization: Bearer` con el ámbito indicado.

    Responde 401 sin cabecera o con un token no válido, y 403 si falta el ámbito.
    Los tokens de aplicación no traen `scp`, así que aquí siempre reciben 403.
    """

    # Síncrona a propósito: FastAPI la ejecuta en un hilo y la posible consulta
    # del JWKS por red no bloquea el bucle de eventos.
    def identidad_actual(
        credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
    ) -> Identidad:
        if credenciales is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Falta el token de acceso",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            identidad = validador.validar(credenciales.credentials)
        except ErrorToken:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Token de acceso no válido",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            ) from None
        if ambito not in identidad.scopes:
            logger.info("Acceso denegado: el token no tiene el ámbito %s", ambito)
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Falta el ámbito {ambito}",
                headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{ambito}"'},
            )
        return identidad

    return identidad_actual

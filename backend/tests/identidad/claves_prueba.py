"""Clave RSA de prueba y tokens con las claims de Entra ID v2, sin red.

Los tests de otros módulos (el gestor, la API) pueden reutilizarlo: se crea una
`ClaveDePrueba`, se inyecta `JWKSFalso(clave)` en `ValidadorEntra(..., jwks=...)`
y se firman tokens con `clave.firmar(claims_entra(...))`.
"""

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

TENANT = "11111111-1111-4111-8111-111111111111"
OTRO_TENANT = "99999999-9999-4999-8999-999999999999"
CLIENTE_API = "22222222-2222-4222-8222-222222222222"
CLIENTE_GESTOR = "33333333-3333-4333-8333-333333333333"
CLIENTE_WEB = "44444444-4444-4444-8444-444444444444"
OID_ANA = "55555555-5555-4555-8555-555555555555"
GRUPO_MERCANTIL = "66666666-6666-4666-8666-666666666666"
GRUPO_LABORAL = "77777777-7777-4777-8777-777777777777"


def emisor(tenant: str = TENANT) -> str:
    """Emisor de los tokens v2 de Entra para un tenant."""
    return f"https://login.microsoftonline.com/{tenant}/v2.0"


class ClaveDePrueba:
    """Par RSA de 2048 bits generado en el momento, con su `kid`."""

    def __init__(self, kid: str = "clave-prueba") -> None:
        self.kid = kid
        self.privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(self.privada.public_key()))
        jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
        self.jwk_publica = jwt.PyJWK(jwk)

    def firmar(self, claims: dict[str, Any], cabecera: dict[str, Any] | None = None) -> str:
        """Firma con RS256 y el `kid` de esta clave (la cabecera extra puede pisarlo)."""
        return jwt.encode(
            claims, self.privada, algorithm="RS256", headers={"kid": self.kid, **(cabecera or {})}
        )


class JWKSFalso:
    """Sustituye a `PyJWKClient`: devuelve la clave pública cuyo `kid` coincide."""

    def __init__(self, *claves: ClaveDePrueba) -> None:
        self._claves = {clave.kid: clave.jwk_publica for clave in claves}
        self.consultas = 0

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        self.consultas += 1
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self._claves:
            raise jwt.PyJWKClientError("No hay ninguna clave con ese kid")
        return self._claves[kid]


def claims_entra(
    *,
    tenant: str = TENANT,
    audiencia: str = CLIENTE_API,
    scp: str | None = "Expedientes.Usar",
    roles: list[str] | None = None,
    grupos: list[str] | None = None,
    oid: str = OID_ANA,
    nombre: str | None = "Ana Mercantil",
    azp: str = CLIENTE_WEB,
    caduca_en: int = 3600,
    **extra: Any,
) -> dict[str, Any]:
    """Claims de un token de acceso v2 de Entra.

    Por defecto, un token delegado de Ana para la API. Con `scp=None` y `roles`
    se obtiene un token de aplicación (client credentials).
    """
    ahora = int(time.time())
    claims: dict[str, Any] = {
        "aud": audiencia,
        "iss": emisor(tenant),
        "iat": ahora - 60,
        "nbf": ahora - 60,
        "exp": ahora + caduca_en,
        "tid": tenant,
        "oid": oid,
        "sub": f"sujeto-{oid}",
        "azp": azp,
        "azpacr": "1",
        "ver": "2.0",
    }
    if nombre is not None:
        claims["name"] = nombre
    if scp is not None:
        claims["scp"] = scp
    if roles is not None:
        claims["roles"] = roles
    if grupos is not None:
        claims["groups"] = grupos
    claims.update(extra)
    return claims

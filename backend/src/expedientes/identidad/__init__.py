"""Identidad con Entra ID: validar tokens de acceso v2 y obtener tokens para el gestor."""

from expedientes.identidad.proveedor import ProveedorTokens
from expedientes.identidad.tokens_entra import (
    AMBITO_API,
    ErrorToken,
    Identidad,
    ValidadorEntra,
    dependencia_identidad,
    esquema_bearer,
)

__all__ = [
    "AMBITO_API",
    "ErrorToken",
    "Identidad",
    "ProveedorTokens",
    "ValidadorEntra",
    "dependencia_identidad",
    "esquema_bearer",
]

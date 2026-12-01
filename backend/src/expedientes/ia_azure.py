"""Autenticación con Entra ID para Azure OpenAI: nunca se usa una clave de API."""

from collections.abc import Callable

from azure.identity import DefaultAzureCredential, ManagedIdentityCredential, get_bearer_token_provider

from expedientes.config import Ajustes

AMBITO_AZURE_OPENAI = "https://cognitiveservices.azure.com/.default"

ProveedorTokenAzure = Callable[[], str]


def crear_proveedor_token(ajustes: Ajustes) -> ProveedorTokenAzure:
    """Proveedor de tokens Bearer de Entra con la identidad gestionada de la app.

    Con `azure_client_id_identidad` usa esa identidad asignada por el usuario;
    si no, `DefaultAzureCredential`.
    """
    if ajustes.azure_client_id_identidad:
        credencial = ManagedIdentityCredential(client_id=ajustes.azure_client_id_identidad)
    else:
        credencial = DefaultAzureCredential()
    return get_bearer_token_provider(credencial, AMBITO_AZURE_OPENAI)

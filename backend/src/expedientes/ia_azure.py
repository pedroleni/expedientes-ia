"""Autenticación con Entra ID para Azure OpenAI: nunca se usa una clave de API."""

import os
from collections.abc import Callable
from functools import lru_cache

from azure.identity import DefaultAzureCredential, ManagedIdentityCredential, get_bearer_token_provider

from expedientes.config import Ajustes

AMBITO_AZURE_OPENAI = "https://cognitiveservices.azure.com/.default"

ProveedorTokenAzure = Callable[[], str]


VARIABLES_PROHIBIDAS = ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_AD_TOKEN")


class ErrorConfiguracionIA(RuntimeError):
    """La configuración de Azure OpenAI es incompleta o rompe la autenticación solo con Entra."""


def comprobar_config_azure(ajustes: Ajustes) -> None:
    """Falla al arrancar si Azure OpenAI no puede autenticarse solo con la identidad gestionada.

    El cliente de openai lee `AZURE_OPENAI_API_KEY` y `AZURE_OPENAI_AD_TOKEN` del entorno y enviaría
    la clave además del Bearer, así que su presencia es un error.
    """
    presentes = [nombre for nombre in VARIABLES_PROHIBIDAS if os.environ.get(nombre)]
    if presentes:
        raise ErrorConfiguracionIA(
            f"Con proveedor_ia=azure no debe haber {', '.join(presentes)} en el entorno: solo se usa Entra ID"
        )
    obligatorios = {
        "azure_openai_endpoint": ajustes.azure_openai_endpoint,
        "azure_openai_despliegue_chat": ajustes.azure_openai_despliegue_chat,
        "azure_openai_despliegue_embeddings": ajustes.azure_openai_despliegue_embeddings,
    }
    vacios = [nombre for nombre, valor in obligatorios.items() if not valor]
    if vacios:
        raise ErrorConfiguracionIA(f"Falta configuración de Azure OpenAI: {', '.join(vacios)}")


@lru_cache
def _proveedor_para(client_id: str) -> ProveedorTokenAzure:
    if client_id:
        credencial = ManagedIdentityCredential(client_id=client_id)
    else:
        credencial = DefaultAzureCredential()
    return get_bearer_token_provider(credencial, AMBITO_AZURE_OPENAI)


def crear_proveedor_token(ajustes: Ajustes) -> ProveedorTokenAzure:
    """Proveedor de tokens Bearer de Entra, único por identidad y por proceso.

    Con `azure_client_id_identidad` usa esa identidad asignada por el usuario;
    si no, `DefaultAzureCredential`. La credencial y su caché de token se reutilizan.
    """
    return _proveedor_para(ajustes.azure_client_id_identidad)

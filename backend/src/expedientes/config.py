from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Ajustes(BaseSettings):
    """Configuración leída de variables de entorno (y de `.env` en local)."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    # Entra ID
    entra_tenant_id: str = ""
    api_client_id: str = ""
    api_client_secret: str = ""
    gestor_client_id: str = ""
    web_client_id: str = ""
    grupo_mercantil_id: str = ""
    grupo_laboral_id: str = ""

    # Servicios
    database_url: str = "postgresql://expedientes:expedientes@localhost:5433/expedientes"
    gestor_url: str = "http://localhost:8001"
    ollama_url: str = "http://localhost:11434"
    cors_origenes: str = "http://localhost:5173"

    # Modelos locales
    modelo_llm: str = "qwen2.5:7b"
    modelo_embeddings: str = "nomic-embed-text"
    umbral_confianza: float = 0.9

    # Proveedor de IA: Ollama en local o Azure OpenAI con identidad gestionada (sin claves)
    proveedor_ia: Literal["ollama", "azure"] = "ollama"
    azure_openai_endpoint: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_despliegue_chat: str = ""
    azure_openai_despliegue_embeddings: str = ""
    azure_client_id_identidad: str = ""

    @property
    def lista_cors(self) -> list[str]:
        return [o.strip() for o in self.cors_origenes.split(",") if o.strip()]


@lru_cache
def obtener_ajustes() -> Ajustes:
    return Ajustes()

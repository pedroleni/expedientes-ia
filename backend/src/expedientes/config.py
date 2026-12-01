from functools import lru_cache
from typing import Literal

from pydantic import Field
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

    # Gestor documental: hosts que acepta su servidor MCP (separados por comas) y URL pública
    # de ese servidor, que anuncia como recurso protegido.
    gestor_hosts_permitidos: str = "gestor:8001,localhost:8001,127.0.0.1:8001"
    gestor_url_recurso: str = "http://gestor:8001/mcp"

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

    # Juez LLM de la evaluación: del mismo proveedor que el agente, pero nunca el modelo evaluado
    modelo_juez: str = "gemma3:12b"
    azure_openai_despliegue_juez: str = "gpt-4.1"
    # Puerta de la evaluación con el juez (la determinista, 0 validados erróneos, no se configura).
    # Los justificados (entre las propuestas validadas) no tienen tope: con 1.01 la puerta falla
    # siempre que haya alguna validada y el juez bloquee (prueba del despliegue).
    juez_umbral_justificados: float = Field(default=0.9, ge=0)
    juez_max_datos_personales: int = Field(default=0, ge=0)
    juez_umbral_concordancia: float = Field(default=0.8, ge=0, le=1)
    # Pares de calibración revisados por una persona por debajo de los cuales el juez solo informa
    juez_min_pares: int = Field(default=10, ge=1)

    @property
    def modelo_evaluado(self) -> str:
        """El modelo que propone: en Azure, el despliegue de chat; en local, el modelo de Ollama."""
        return self.azure_openai_despliegue_chat if self.proveedor_ia == "azure" else self.modelo_llm

    @property
    def modelo_del_juez(self) -> str:
        """El juez de la evaluación, del mismo proveedor que el modelo evaluado."""
        return self.azure_openai_despliegue_juez if self.proveedor_ia == "azure" else self.modelo_juez

    @property
    def lista_cors(self) -> list[str]:
        return _lista(self.cors_origenes)

    @property
    def lista_hosts_gestor(self) -> list[str]:
        return _lista(self.gestor_hosts_permitidos)


def _lista(valor: str) -> list[str]:
    """Valores de una variable separada por comas, sin espacios ni elementos vacíos."""
    return [elemento.strip() for elemento in valor.split(",") if elemento.strip()]


@lru_cache
def obtener_ajustes() -> Ajustes:
    return Ajustes()

"""Puertos del grafo: lo que necesita del exterior, sin atarse a una implementación concreta."""

from typing import Any, Protocol

from expedientes.agente.modelos import Candidato, PropuestaLLM


class PermisoDenegado(Exception):
    """El gestor documental ha denegado la operación a la identidad que llama."""


class ErrorGestor(Exception):
    """El gestor documental ha fallado o ha devuelto una respuesta inesperada."""


class ErrorLLM(Exception):
    """El modelo no ha devuelto una propuesta válida (error, respuesta rota o tiempo agotado)."""


class ClienteGestor(Protocol):
    """Herramientas del gestor documental. Cada llamada lleva el token con el que se autoriza."""

    async def leer_documento(self, documento_id: str, token: str) -> dict[str, Any]: ...

    async def buscar_expedientes(
        self,
        documento_id: str,
        numero: str | None,
        nifs: list[str],
        consulta: str,
        token: str,
    ) -> list[Candidato]: ...

    async def describir_expedientes(self, ids: list[str], token: str) -> list[Candidato]: ...

    async def archivar_documento(
        self, documento_id: str, expediente_id: str, tipo: str, token: str
    ) -> dict[str, Any]: ...


class Proponedor(Protocol):
    """Propone expediente y tipo para un documento. Lanza `ErrorLLM` si no puede."""

    async def proponer(self, texto: str, candidatos: list[Candidato]) -> PropuestaLLM: ...


class Registro(Protocol):
    """Auditoría y estado visible de cada hilo en la base de datos de la aplicación."""

    async def auditar(self, documento_id: str, paso: str, actor: str, detalle: dict[str, Any]) -> None: ...

    async def actualizar_hilo(self, documento_id: str, **campos: Any) -> None: ...


class ProveedorTokenAgente(Protocol):
    """Cualquier objeto que entregue el token de aplicación del agente (solo lectura)."""

    def token_agente(self) -> str: ...

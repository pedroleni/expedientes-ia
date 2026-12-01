"""Servidor MCP del gestor documental: cuatro herramientas y sus permisos.

Cada petición trae un token de acceso de Entra ID que `VerificadorEntra` valida
antes de llegar a ninguna herramienta (sin token válido, 401). Después, cada
herramienta decide con las claims ya validadas y nunca con datos de quien llama:

- El agente usa un token de aplicación de la API con el rol `Documentos.Leer`:
  lee, busca y describe, pero nunca archiva.
- Una persona usa un token delegado (OBO) con el ámbito `Documentos.Gestionar`:
  lee y archiva solo lo que pertenece a sus grupos.

Un permiso denegado es un error de herramienta con el texto `permiso_denegado`,
sin ningún dato. El token nunca se escribe en logs ni en respuestas.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from expedientes.agente.modelos import Candidato, TipoDocumento
from expedientes.config import Ajustes, obtener_ajustes
from expedientes.gestor import repositorio
from expedientes.identidad.tokens_entra import ErrorToken, ValidadorEntra

logger = logging.getLogger(__name__)

NOMBRE_SERVIDOR = "gestor-documental"
URL_RECURSO = "http://gestor:8001/mcp"
ROL_LEER = "Documentos.Leer"
AMBITO_GESTIONAR = "Documentos.Gestionar"
PERMISO_DENEGADO = "permiso_denegado"
DOCUMENTO_NO_ENCONTRADO = "documento_no_encontrado"
YA_ARCHIVADO_EN_OTRO = "ya_archivado_en_otro_expediente"
MAX_IDS = 50
MAX_CANDIDATOS = 5

Embebedor = Callable[[str], Awaitable[list[float]]]


class VerificadorEntra(TokenVerifier):
    """Valida el token de Entra de cada petición MCP con `ValidadorEntra`.

    El validador debe tener como audiencia el client id del gestor. Además, solo
    acepta tokens de aplicación pedidos por la API (`azp == api_client_id`): así
    ni un token de otra aplicación ni un ID token con roles pasan por el agente.
    Devuelve `None` (y el SDK responde 401) si el token no vale.
    """

    def __init__(self, validador: ValidadorEntra, api_client_id: str) -> None:
        self._validador = validador
        self._api_client_id = api_client_id

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            # La validación puede consultar el JWKS por red con urllib: bloqueante.
            identidad = await asyncio.to_thread(self._validador.validar, token)
        except ErrorToken:
            # `ValidadorEntra` ya deja el motivo en el log, nunca el token.
            return None
        if not identidad.scopes and not identidad.roles:
            logger.info("Token rechazado en el gestor: no trae ámbitos ni roles")
            return None
        if identidad.es_aplicacion and (not self._api_client_id or identidad.app_id != self._api_client_id):
            logger.info("Token de aplicación rechazado en el gestor: no lo ha pedido la API")
            return None
        return AccessToken(
            token=token,
            client_id=identidad.app_id or "",
            scopes=sorted(identidad.scopes or identidad.roles),
            subject=identidad.oid,
            claims={
                "groups": sorted(identidad.grupos),
                "roles": sorted(identidad.roles),
                "oid": identidad.oid,
                "es_aplicacion": identidad.es_aplicacion,
                # El SDK identifica al titular de una sesión por (client_id, iss, subject).
                "iss": self._validador.emisor,
            },
        )


@dataclass(frozen=True)
class Llamante:
    """Quién llama a una herramienta, según el token ya validado."""

    oid: str
    es_aplicacion: bool
    scopes: frozenset[str]
    roles: frozenset[str]
    grupos: frozenset[str]

    @property
    def es_agente(self) -> bool:
        """Token de aplicación con el rol de lectura."""
        return self.es_aplicacion and ROL_LEER in self.roles

    @property
    def es_persona(self) -> bool:
        """Token delegado con el ámbito de gestión."""
        return not self.es_aplicacion and AMBITO_GESTIONAR in self.scopes


def llamante_actual() -> Llamante | None:
    """Llamante de la petición en curso, o `None` si no hay token validado."""
    acceso = get_access_token()
    if acceso is None or not acceso.claims:
        return None
    claims = acceso.claims
    return Llamante(
        oid=str(claims.get("oid", "")),
        es_aplicacion=claims.get("es_aplicacion") is True,
        scopes=frozenset(acceso.scopes),
        roles=frozenset(claims.get("roles") or ()),
        grupos=frozenset(claims.get("groups") or ()),
    )


# Salidas estructuradas de las herramientas -----------------------------------


class DocumentoLeido(BaseModel):
    documento_id: str
    texto: str
    numeros_procedimiento: list[str]
    nifs: list[str]


class ResultadoBusqueda(BaseModel):
    candidatos: list[Candidato]


class ExpedientesDescritos(BaseModel):
    expedientes: list[Candidato]


class ResultadoArchivo(BaseModel):
    archivado: bool = Field(description="El documento queda archivado en ese expediente")
    ya_estaba: bool = Field(description="Ya estaba archivado ahí antes de esta llamada")


def _resultado(salida: BaseModel) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=salida.model_dump_json())],
        structured_content=salida.model_dump(mode="json"),
    )


def _error(codigo: str) -> CallToolResult:
    """Error de herramienta con un código fijo y ningún dato más."""
    return CallToolResult(content=[TextContent(type="text", text=codigo)], is_error=True)


def _denegado(herramienta: str, llamante: Llamante | None) -> CallToolResult:
    tipo = "sin identidad" if llamante is None else "aplicación" if llamante.es_aplicacion else "persona"
    logger.info("Permiso denegado en %s (%s)", herramienta, tipo)
    return _error(PERMISO_DENEGADO)


def crear_servidor(
    pool: AsyncConnectionPool,
    embeber: Embebedor,
    *,
    validador: ValidadorEntra | None = None,
    ajustes: Ajustes | None = None,
) -> MCPServer:
    """Servidor MCP del gestor, con autenticación por token de Entra ID.

    `embeber` recibe la consulta tal cual y devuelve su vector como consulta de
    búsqueda (en producción, `nomic-embed-text` con el prefijo `search_query: `).
    `validador` y `ajustes` se pueden inyectar en los tests; si no, salen de la
    configuración, con el client id del gestor como audiencia.
    """
    ajustes = ajustes or obtener_ajustes()
    if validador is None:
        validador = ValidadorEntra(ajustes.entra_tenant_id, ajustes.gestor_client_id)

    servidor = MCPServer(
        NOMBRE_SERVIDOR,
        instructions=(
            "Gestor documental: leer documentos de la bandeja, buscar y describir expedientes y archivar."
        ),
        token_verifier=VerificadorEntra(validador, ajustes.api_client_id),
        auth=AuthSettings(
            issuer_url=validador.emisor,
            resource_server_url=URL_RECURSO,
            required_scopes=None,
            # El `aud` de Entra es el client id del gestor, no esta URL: la audiencia
            # ya la comprueba `ValidadorEntra`.
            validate_token_resource=False,
        ),
    )

    @servidor.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def leer_documento(documento_id: str) -> Annotated[CallToolResult, DocumentoLeido]:
        """Texto de un documento y los números de procedimiento y NIF que el gestor sacó de él."""
        llamante = llamante_actual()
        if llamante is None or not (llamante.es_agente or llamante.es_persona):
            return _denegado("leer_documento", llamante)
        documento = await repositorio.obtener_documento(pool, documento_id)
        if documento is None:
            # A una persona no se le dice si el documento existe.
            if llamante.es_persona:
                return _denegado("leer_documento", llamante)
            return _error(DOCUMENTO_NO_ENCONTRADO)
        if llamante.es_persona and not llamante.grupos & set(documento["grupos_permitidos"]):
            return _denegado("leer_documento", llamante)
        return _resultado(
            DocumentoLeido(
                documento_id=documento["id"],
                texto=documento["texto"],
                numeros_procedimiento=documento["numeros_procedimiento"],
                nifs=documento["nifs"],
            )
        )

    @servidor.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def buscar_expedientes(
        documento_id: str,
        numero_procedimiento: str | None,
        nifs: Annotated[list[str], Field(max_length=MAX_IDS)],
        consulta: str,
    ) -> Annotated[CallToolResult, ResultadoBusqueda]:
        """Hasta cinco expedientes candidatos para un documento, solo entre los de sus grupos.

        Primero las coincidencias exactas por número de procedimiento o NIF y después
        los más parecidos a la consulta. Los grupos los pone el gestor, no quien llama.
        """
        llamante = llamante_actual()
        if llamante is None or not llamante.es_agente:
            return _denegado("buscar_expedientes", llamante)
        vector = await embeber(consulta)
        candidatos = await repositorio.buscar_expedientes(
            pool, documento_id, numero_procedimiento, nifs, vector, limite=MAX_CANDIDATOS
        )
        return _resultado(ResultadoBusqueda(candidatos=candidatos))

    @servidor.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def describir_expedientes(
        expediente_ids: Annotated[list[str], Field(max_length=MAX_IDS)],
    ) -> Annotated[CallToolResult, ExpedientesDescritos]:
        """Datos de los expedientes pedidos. Una persona solo ve los de sus grupos."""
        llamante = llamante_actual()
        if llamante is None or not (llamante.es_agente or llamante.es_persona):
            return _denegado("describir_expedientes", llamante)
        grupos = None if llamante.es_agente else llamante.grupos
        expedientes = await repositorio.describir_expedientes(pool, expediente_ids, grupos)
        return _resultado(ExpedientesDescritos(expedientes=expedientes))

    @servidor.tool(
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
    )
    async def archivar_documento(
        documento_id: str,
        expediente_id: str,
        tipo_documento: TipoDocumento,
    ) -> Annotated[CallToolResult, ResultadoArchivo]:
        """Archiva un documento de la bandeja en un expediente, en nombre de una persona.

        Solo con un token delegado: el grupo del expediente tiene que estar entre los
        de la persona y entre los guardados con el documento. Es idempotente.
        """
        llamante = llamante_actual()
        if llamante is None or not llamante.es_persona:
            return _denegado("archivar_documento", llamante)
        documento = await repositorio.obtener_documento(pool, documento_id)
        expedientes = await repositorio.describir_expedientes(pool, [expediente_id], llamante.grupos)
        if documento is None or not expedientes or expedientes[0].grupo not in documento["grupos_permitidos"]:
            return _denegado("archivar_documento", llamante)
        try:
            archivado_ahora = await repositorio.archivar(
                pool, documento["id"], expediente_id, tipo_documento, llamante.oid
            )
        except repositorio.DocumentoYaArchivado:
            return _error(YA_ARCHIVADO_EN_OTRO)
        if archivado_ahora:
            logger.info("Documento %s archivado en %s", documento["id"], expediente_id)
        return _resultado(ResultadoArchivo(archivado=True, ya_estaba=not archivado_ahora))

    return servidor

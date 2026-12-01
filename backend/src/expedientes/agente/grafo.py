"""Grafo de archivo: el agente propone, el código valida y una persona decide.

El estado que se guarda en los checkpoints es mínimo: ids, enumerados, puntuaciones y
posiciones. El texto del documento, los NIF y los tokens nunca entran en él: los nodos
piden el texto al gestor cada vez que lo necesitan y el token OBO de quien aprueba
llega solo por el contexto de ejecución, que LangGraph no persiste.

Limitación: sí se guardan dos textos libres. El `motivo` de la propuesta lo escribe el
modelo y se guarda con los NIF enmascarados, pero puede contener nombres de las partes;
el `comentario` lo escribe quien decide. El siguiente paso es seudonimizar esos nombres.
"""

import asyncio
import itertools
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired, TypedDict

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from psycopg_pool import AsyncConnectionPool

from expedientes.agente.extractores import (
    enmascarar_nifs,
    extraer_nifs,
    extraer_numeros_procedimiento,
    localizar_citas,
)
from expedientes.agente.modelos import (
    Candidato,
    Decision,
    Propuesta,
    PropuestaLLM,
    RefCandidato,
    Tramo,
    Validacion,
)
from expedientes.agente.puertos import (
    ClienteGestor,
    ErrorLLM,
    Proponedor,
    ProveedorTokenAgente,
    Registro,
)
from expedientes.agente.validar import validar as validar_propuesta
from expedientes.db import crear_pool_checkpointer

logger = logging.getLogger(__name__)

ACTOR_AGENTE = "agente"
MOTIVO_ERROR_LLM = "error_llm"
MASCARA_NIF = "[NIF]"
# Límite de huecos [NIF] por cita que se intentan resolver (las combinaciones crecen rápido).
MAX_HUECOS_NIF = 3
# Longitud del texto que se manda al gestor como consulta semántica.
LIMITE_CONSULTA = 2000
# Únicos tipos propios que el checkpointer puede reconstruir al leer de la base de datos.
TIPOS_DEL_ESTADO = (RefCandidato, Propuesta, Tramo, Validacion, Decision)
# Nodos donde se queda un hilo si falla después de recibir la decisión.
NODOS_TRAS_DECISION = (("archivar_con_obo",), ("cerrar_rechazado",))
# Puntos en que la parte del agente ya terminó: lo que falta lo decide una persona por la API.
NODOS_DE_LA_PERSONA = (("revision_humana",), *NODOS_TRAS_DECISION)


class Estado(TypedDict):
    documento_id: str
    candidatos: list[RefCandidato]
    propuesta: Propuesta | None
    validacion: Validacion | None
    decision: Decision | None
    resultado: str | None
    # Cuántas citas del modelo no aparecen en el texto. Solo el número: las citas son texto.
    citas_no_literales: NotRequired[int]


@dataclass
class Contexto:
    """Contexto de una ejecución. Vive en memoria durante la llamada y no se guarda nunca."""

    token_obo: str | None = field(default=None, repr=False)


@dataclass
class Servicios:
    gestor: ClienteGestor
    proponedor: Proponedor
    tokens: ProveedorTokenAgente
    registro: Registro
    umbral: float


class _Nodos:
    """Nodos del grafo. Ninguno devuelve al estado el texto del documento, NIF ni tokens."""

    def __init__(self, servicios: Servicios):
        self._s = servicios

    async def leer_documento(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        texto = await self._texto(documento_id, await self._token_agente())
        await self._auditar(documento_id, "leido", ACTOR_AGENTE, {"caracteres": len(texto)})
        return {}

    async def buscar_candidatos(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        token = await self._token_agente()
        texto = await self._texto(documento_id, token)
        numeros = extraer_numeros_procedimiento(texto)
        candidatos = await self._s.gestor.buscar_expedientes(
            documento_id,
            numeros[0] if numeros else None,
            extraer_nifs(texto),
            enmascarar_nifs(texto)[:LIMITE_CONSULTA],
            token,
        )
        refs = [RefCandidato(id=c.id, grupo=c.grupo, puntuacion=c.puntuacion) for c in candidatos]
        await self._auditar(
            documento_id,
            "candidatos_buscados",
            ACTOR_AGENTE,
            {"candidatos": [{"id": r.id, "puntuacion": r.puntuacion} for r in refs]},
        )
        return {"candidatos": refs}

    async def proponer(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        token = await self._token_agente()
        texto = await self._texto(documento_id, token)
        # El modelo nunca ve un NIF: ni en el texto ni en los candidatos.
        candidatos = [c.model_copy(update={"nifs": []}) for c in await self._candidatos(estado, token)]
        citas_no_literales = 0
        try:
            sugerencia = await self._s.proponedor.proponer(enmascarar_nifs(texto), candidatos)
        except ErrorLLM as exc:
            logger.warning("Propuesta no válida del modelo (%s) para %s", exc, documento_id)
            propuesta = Propuesta(
                expediente_id=None, tipo_documento=None, confianza=0, motivo=MOTIVO_ERROR_LLM, citas=[]
            )
        else:
            citas = [_quitar_mascara(cita, texto) for cita in sugerencia.citas]
            tramos, no_encontradas = localizar_citas(texto, citas)
            citas_no_literales = len(no_encontradas)
            propuesta = Propuesta(
                expediente_id=sugerencia.expediente_id,
                tipo_documento=sugerencia.tipo_documento,
                confianza=sugerencia.confianza,
                motivo=enmascarar_nifs(sugerencia.motivo),
                citas=tramos,
            )
        await self._auditar(
            documento_id,
            "propuesta",
            ACTOR_AGENTE,
            {
                "expediente_id": propuesta.expediente_id,
                "tipo_documento": propuesta.tipo_documento,
                "confianza": propuesta.confianza,
                "error_llm": _es_error_llm(propuesta),
            },
        )
        return {"propuesta": propuesta, "citas_no_literales": citas_no_literales}

    async def validar(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        token = await self._token_agente()
        texto = await self._texto(documento_id, token)
        candidatos = await self._candidatos(estado, token)
        propuesta = estado["propuesta"]
        # Se reconstruye la propuesta del modelo a partir de las posiciones guardadas.
        reconstruida = PropuestaLLM(
            expediente_id=propuesta.expediente_id,
            tipo_documento=propuesta.tipo_documento or "otro",
            confianza=propuesta.confianza,
            motivo=propuesta.motivo,
            citas=[texto[t.inicio : t.fin] for t in propuesta.citas],
        )
        motivos = validar_propuesta(reconstruida, candidatos, texto, self._s.umbral).motivos
        if estado.get("citas_no_literales") and "cita_no_literal" not in motivos:
            motivos.append("cita_no_literal")
        if _es_error_llm(propuesta):
            motivos.insert(0, MOTIVO_ERROR_LLM)
        validacion = Validacion(ok=not motivos, motivos=motivos)
        await self._auditar(
            documento_id, "validado", ACTOR_AGENTE, {"ok": validacion.ok, "motivos": validacion.motivos}
        )
        return {"validacion": validacion}

    async def preparar_revision(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        refs = estado.get("candidatos") or []
        propuesta = estado.get("propuesta")
        expediente_propuesto = propuesta.expediente_id if propuesta else None
        campos: dict[str, Any] = {
            "estado": "pendiente_revision",
            "expediente_propuesto": expediente_propuesto,
            "candidatos": [r.model_dump() for r in refs],
        }
        # Sin candidatos se conservan los grupos que puso la API al crear el hilo (los de
        # quien subió el documento); si no, el documento no aparecería en ninguna bandeja.
        if refs:
            campos["grupos_decision"] = sorted({r.grupo for r in refs})
        await self._s.registro.actualizar_hilo(documento_id, **campos)
        await self._auditar(
            documento_id, "esperando_revision", ACTOR_AGENTE, {"expediente_propuesto": expediente_propuesto}
        )
        return {}

    async def revision_humana(self, estado: Estado) -> dict[str, Any]:
        # Al reanudar, el nodo se ejecuta de nuevo desde el principio: aquí no hay más efectos.
        # Con `response_schema`, una decisión inválida se rechaza antes de guardarse y el hilo
        # sigue esperando una decisión válida en lugar de reutilizar la inválida.
        decision = interrupt({"documento_id": estado["documento_id"]}, response_schema=Decision)
        return {"decision": Decision.model_validate(decision)}

    async def archivar_con_obo(self, estado: Estado, runtime: Runtime[Contexto]) -> dict[str, Any]:
        contexto = runtime.context
        token_obo = contexto.token_obo if contexto else None
        if not token_obo:
            raise RuntimeError("falta_token_obo")

        documento_id = estado["documento_id"]
        decision = estado["decision"]
        propuesta = estado.get("propuesta")
        if decision.accion == "aprobar":
            destino = propuesta.expediente_id if propuesta else None
        else:
            destino = decision.expediente_id
        if destino is None:
            raise RuntimeError("sin_expediente_destino")
        tipo = decision.tipo_documento or (propuesta.tipo_documento if propuesta else None) or "otro"

        await self._auditar(
            documento_id,
            "decision",
            decision.decidido_por,
            {
                "accion": decision.accion,
                "expediente_id": destino,
                "tipo_documento": tipo,
                "comentario": decision.comentario,
            },
        )
        resultado = await self._s.gestor.archivar_documento(documento_id, destino, tipo, token_obo)
        await self._auditar(
            documento_id,
            "archivado",
            decision.decidido_por,
            {"expediente_id": destino, "tipo_documento": tipo, "ya_estaba": bool(resultado.get("ya_estaba"))},
        )
        await self._s.registro.actualizar_hilo(documento_id, estado="archivado")
        return {"resultado": "archivado"}

    async def cerrar_rechazado(self, estado: Estado) -> dict[str, Any]:
        documento_id = estado["documento_id"]
        decision = estado["decision"]
        await self._auditar(
            documento_id,
            "decision",
            decision.decidido_por,
            {"accion": decision.accion, "comentario": decision.comentario},
        )
        await self._auditar(documento_id, "rechazado", decision.decidido_por, {})
        await self._s.registro.actualizar_hilo(documento_id, estado="rechazado")
        return {"resultado": "rechazado"}

    # Auxiliares ------------------------------------------------------------------

    async def _token_agente(self) -> str:
        # MSAL es síncrono (y puede ir a la red): fuera del bucle de eventos.
        return await asyncio.to_thread(self._s.tokens.token_agente)

    async def _texto(self, documento_id: str, token: str) -> str:
        documento = await self._s.gestor.leer_documento(documento_id, token)
        return documento["texto"]

    async def _candidatos(self, estado: Estado, token: str) -> list[Candidato]:
        """Candidatos del estado descritos por el gestor, con la puntuación de la búsqueda."""
        refs = estado.get("candidatos") or []
        if not refs:
            return []
        descritos = {c.id: c for c in await self._s.gestor.describir_expedientes([r.id for r in refs], token)}
        return [
            descritos[r.id].model_copy(update={"puntuacion": r.puntuacion}) for r in refs if r.id in descritos
        ]

    async def _auditar(self, documento_id: str, paso: str, actor: str, detalle: dict[str, Any]) -> None:
        await self._s.registro.auditar(documento_id, paso, actor, detalle)


def _quitar_mascara(cita: str, texto: str) -> str:
    """Devuelve la cita tal como está en el texto original si solo difiere en los NIF enmascarados.

    El modelo ve «[NIF]» en lugar de cada NIF y puede citarlo así. Se prueban los NIF del
    texto en cada hueco; si ninguna combinación aparece, la cita se queda como estaba y la
    validación la marcará como no literal.
    """
    huecos = cita.count(MASCARA_NIF)
    if not huecos or huecos > MAX_HUECOS_NIF:
        return cita
    partes = cita.split(MASCARA_NIF)
    for nifs in itertools.product(extraer_nifs(texto), repeat=huecos):
        candidata = partes[0] + "".join(nif + parte for nif, parte in zip(nifs, partes[1:], strict=True))
        if not localizar_citas(texto, [candidata])[1]:
            return candidata
    return cita


def _es_error_llm(propuesta: Propuesta) -> bool:
    return propuesta.motivo == MOTIVO_ERROR_LLM and propuesta.tipo_documento is None


def _tras_revision(estado: Estado) -> Literal["archivar_con_obo", "cerrar_rechazado"]:
    return "cerrar_rechazado" if estado["decision"].accion == "rechazar" else "archivar_con_obo"


def construir_grafo(servicios: Servicios, checkpointer: Any) -> CompiledStateGraph:
    """Compila el grafo de archivo con el checkpointer dado (`thread_id` = id del documento)."""
    nodos = _Nodos(servicios)
    grafo = StateGraph(Estado, context_schema=Contexto)
    grafo.add_node("leer_documento", nodos.leer_documento)
    grafo.add_node("buscar_candidatos", nodos.buscar_candidatos)
    grafo.add_node("proponer", nodos.proponer)
    grafo.add_node("validar", nodos.validar)
    grafo.add_node("preparar_revision", nodos.preparar_revision)
    grafo.add_node("revision_humana", nodos.revision_humana)
    grafo.add_node("archivar_con_obo", nodos.archivar_con_obo)
    grafo.add_node("cerrar_rechazado", nodos.cerrar_rechazado)

    grafo.add_edge(START, "leer_documento")
    grafo.add_edge("leer_documento", "buscar_candidatos")
    grafo.add_edge("buscar_candidatos", "proponer")
    grafo.add_edge("proponer", "validar")
    grafo.add_edge("validar", "preparar_revision")
    grafo.add_edge("preparar_revision", "revision_humana")
    grafo.add_conditional_edges("revision_humana", _tras_revision, ["archivar_con_obo", "cerrar_rechazado"])
    grafo.add_edge("archivar_con_obo", END)
    grafo.add_edge("cerrar_rechazado", END)
    return grafo.compile(checkpointer=checkpointer)


async def reanudar(
    grafo: CompiledStateGraph, documento_id: str, decision: dict[str, Any], token_obo: str
) -> dict[str, Any]:
    """Reanuda un hilo en revisión con la decisión de una persona y su token OBO.

    Si un intento anterior falló después de recibir la decisión (por ejemplo, el gestor
    denegó el archivo), el hilo se quedó en `archivar_con_obo` o `cerrar_rechazado` con la
    decisión antigua, y un `Command(resume=…)` nuevo se ignoraría. Por eso se vuelve antes
    a la revisión: así cuenta siempre la decisión de esta petición.
    """
    config = {"configurable": {"thread_id": documento_id}}
    estado = await grafo.aget_state(config)
    if estado.next in NODOS_TRAS_DECISION:
        await grafo.aupdate_state(config, None, as_node="preparar_revision")
    elif estado.next != ("revision_humana",):
        raise RuntimeError("hilo_no_pendiente")
    return await grafo.ainvoke(Command(resume=decision), config, context=Contexto(token_obo=token_obo))


async def preparar_checkpointer(pool: AsyncConnectionPool) -> AsyncPostgresSaver:
    """Checkpointer de Postgres sobre un pool ya abierto; crea sus tablas si faltan.

    El pool tiene que ir en autocommit y con filas como diccionarios (`crear_pool_checkpointer`).
    Cada operación toma su propia conexión, así que las peticiones no se esperan unas a otras.
    Al leer un checkpoint solo se reconstruyen los tipos seguros de LangGraph y los del
    estado; cualquier otro se queda en datos planos.
    """
    serde = JsonPlusSerializer(allowed_msgpack_modules=TIPOS_DEL_ESTADO)
    guardado = AsyncPostgresSaver(pool, serde=serde)
    await guardado.setup()
    return guardado


@asynccontextmanager
async def abrir_checkpointer(url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Checkpointer listo para usar con un pool propio, que se cierra al salir."""
    pool = await crear_pool_checkpointer(url)
    try:
        yield await preparar_checkpointer(pool)
    finally:
        await pool.close()

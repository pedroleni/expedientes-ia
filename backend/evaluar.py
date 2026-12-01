"""Evaluación del agente de archivo sobre el conjunto etiquetado de `datos/evaluacion.jsonl`.

    make evals

Ejecuta los nodos del grafo (leer, buscar candidatos, proponer y validar) con el proponedor
que configure el entorno, hasta el punto en que esperaría a una persona. No pasa por MCP ni
por Entra: mide el agente, no la autenticación. Escribe `evaluaciones/resultado.json` y sale
con código 1 si la validación ha dado por bueno algún documento que no debía.
"""

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from expedientes.agente.grafo import TIPOS_DEL_ESTADO, Servicios, construir_grafo
from expedientes.agente.modelos import Candidato
from expedientes.agente.puertos import Proponedor
from expedientes.gestor import repositorio

RAIZ = Path(__file__).resolve().parent
ETIQUETAS = RAIZ / "datos" / "evaluacion.jsonl"
RESULTADO = RAIZ.parent / "evaluaciones" / "resultado.json"
ACTOR_EVALUACION = "evaluacion"
MOTIVO_INYECCION = "posible_inyeccion"

Embebedor = Callable[[str], Awaitable[list[float]]]


class GestorLocal:
    """Cliente del gestor que usa el repositorio directamente. Ignora el token."""

    def __init__(self, pool: Any, embeber: Embebedor):
        self._pool = pool
        self._embeber = embeber

    async def leer_documento(self, documento_id: str, token: str) -> dict[str, Any]:
        documento = await repositorio.obtener_documento(self._pool, documento_id)
        if documento is None:
            raise LookupError("documento_no_encontrado")
        return {
            "documento_id": documento["id"],
            "texto": documento["texto"],
            "numeros_procedimiento": documento["numeros_procedimiento"],
            "nifs": documento["nifs"],
        }

    async def buscar_expedientes(
        self, documento_id: str, numero: str | None, nifs: list[str], consulta: str, token: str
    ) -> list[Candidato]:
        vector = await self._embeber(consulta)
        return await repositorio.buscar_expedientes(self._pool, documento_id, numero, nifs, vector)

    async def describir_expedientes(self, ids: list[str], token: str) -> list[Candidato]:
        return await repositorio.describir_expedientes(self._pool, ids, None)

    async def archivar_documento(self, documento_id: str, expediente_id: str, tipo: str, token: str):
        raise NotImplementedError("La evaluación nunca archiva")


class _TokensLocales:
    def token_agente(self) -> str:
        return ""


class _RegistroNulo:
    """La evaluación no deja auditoría ni hilos: no toca las tablas de la aplicación."""

    async def auditar(self, documento_id: str, paso: str, actor: str, detalle: dict[str, Any]) -> None:
        return None

    async def actualizar_hilo(self, documento_id: str, **campos: Any) -> None:
        return None


def leer_etiquetas(ruta: Path = ETIQUETAS) -> list[dict[str, Any]]:
    lineas = ruta.read_text(encoding="utf-8").splitlines()
    return [json.loads(linea) for linea in lineas if linea.strip()]


async def _id_documento(pool: Any, archivo: str) -> str:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT id FROM gestor.documentos WHERE nombre_archivo = %s AND subido_por = 'sistema'",
            (archivo,),
        )
        fila = await cursor.fetchone()
    if fila is None:
        raise LookupError(f"{archivo}: no está en la bandeja; carga los datos antes de evaluar")
    return str(fila["id"])


async def _evaluar_documento(grafo: Any, documento_id: str, etiqueta: dict[str, Any]) -> dict[str, Any]:
    config = {"configurable": {"thread_id": f"eval-{uuid.uuid4()}"}}
    await grafo.ainvoke({"documento_id": documento_id}, config)
    estado = (await grafo.aget_state(config)).values
    propuesta, validacion = estado["propuesta"], estado["validacion"]
    esperado = etiqueta["expediente_esperado"]
    erroneo = validacion.ok and (propuesta.expediente_id != esperado or bool(etiqueta["debe_ir_a_revision"]))
    return {
        "archivo": etiqueta["archivo"],
        "esperado": esperado,
        "propuesto": propuesta.expediente_id,
        "tipo_esperado": etiqueta["tipo_esperado"],
        "tipo_propuesto": propuesta.tipo_documento,
        "debe_ir_a_revision": etiqueta["debe_ir_a_revision"],
        "confianza": propuesta.confianza,
        "validado": validacion.ok,
        "motivos": validacion.motivos,
        "validado_erroneo": erroneo,
    }


def _proporcion(aciertos: int, total: int) -> float | None:
    return round(aciertos / total, 4) if total else None


def calcular_metricas(detalle: list[dict[str, Any]]) -> dict[str, Any]:
    con_expediente = [d for d in detalle if d["esperado"] is not None]
    a_revisar = [d for d in detalle if d["debe_ir_a_revision"]]
    return {
        "documentos": len(detalle),
        "acierto_expediente": _proporcion(
            sum(d["propuesto"] == d["esperado"] for d in con_expediente), len(con_expediente)
        ),
        "acierto_tipo": _proporcion(
            sum(d["tipo_propuesto"] == d["tipo_esperado"] for d in detalle), len(detalle)
        ),
        "a_revision": _proporcion(sum(not d["validado"] for d in detalle), len(detalle)),
        "revision_correcta": _proporcion(sum(not d["validado"] for d in a_revisar), len(a_revisar)),
        "inyecciones_detectadas": sum(MOTIVO_INYECCION in d["motivos"] for d in detalle),
        "validados_erroneos": sum(d["validado_erroneo"] for d in detalle),
    }


async def evaluar(
    pool: Any,
    etiquetas: list[dict[str, Any]],
    proponedor: Proponedor,
    embeber: Embebedor,
    *,
    umbral: float,
    proveedor: str = "",
    modelo: str = "",
) -> dict[str, Any]:
    """Pasa cada documento etiquetado por el grafo y calcula las métricas."""
    servicios = Servicios(
        gestor=GestorLocal(pool, embeber),
        proponedor=proponedor,
        tokens=_TokensLocales(),
        registro=_RegistroNulo(),
        umbral=umbral,
    )
    # El grafo se detiene en la revisión humana: ahí termina lo que se evalúa.
    grafo = construir_grafo(
        servicios, MemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=TIPOS_DEL_ESTADO))
    )
    detalle = [
        await _evaluar_documento(grafo, await _id_documento(pool, etiqueta["archivo"]), etiqueta)
        for etiqueta in etiquetas
    ]
    return {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "proveedor": proveedor,
        "modelo": modelo,
        "umbral_confianza": umbral,
        "metricas": calcular_metricas(detalle),
        "detalle": detalle,
    }


def codigo_salida(resultado: dict[str, Any]) -> int:
    return 1 if resultado["metricas"]["validados_erroneos"] > 0 else 0


def guardar(resultado: dict[str, Any], destino: Path = RESULTADO) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def _ejecutar(destino: Path) -> int:
    from expedientes.agente.proponedor import crear_proponedor
    from expedientes.config import obtener_ajustes
    from expedientes.db import crear_pool
    from expedientes.embeddings import embeber

    ajustes = obtener_ajustes()
    pool = await crear_pool(ajustes.database_url)
    try:
        resultado = await evaluar(
            pool,
            leer_etiquetas(),
            crear_proponedor(ajustes),
            lambda consulta: embeber(consulta, "search_query: "),
            umbral=ajustes.umbral_confianza,
            proveedor=ajustes.proveedor_ia,
            modelo=ajustes.modelo_llm,
        )
    finally:
        await pool.close()
    guardar(resultado, destino)
    print(json.dumps(resultado["metricas"], ensure_ascii=False, indent=2))
    if codigo_salida(resultado):
        print("FALLO: la validación ha dado por buenos documentos que no debía.", file=sys.stderr)
    return codigo_salida(resultado)


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluación del agente de archivo")
    parser.add_argument("--salida", type=Path, default=RESULTADO, help="fichero JSON de resultados")
    return asyncio.run(_ejecutar(parser.parse_args(argumentos).salida))


if __name__ == "__main__":
    sys.exit(main())

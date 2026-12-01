"""Evaluación del agente de archivo sobre el conjunto etiquetado de `datos/evaluacion.jsonl`.

    make evals

Ejecuta los nodos del grafo (leer, buscar candidatos, proponer y validar) con el proponedor
que configure el entorno, hasta el punto en que esperaría a una persona. No pasa por MCP ni
por Entra: mide el agente, no la autenticación. Escribe `evaluaciones/resultado.json` y sale
con código 1 si la validación ha dado por bueno algún documento que no debía.

Con `--juez` (`make evals-juez`), otro modelo puntúa además el motivo y las citas de cada propuesta
con una rúbrica. El juez se calibra contra `datos/juez_calibracion.jsonl` y la puerta de
`expedientes.evaluacion.puerta` decide el código de salida; el juez solo bloquea si las etiquetas
las ha revisado una persona y coincide con ellas.
"""

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from expedientes.agente.grafo import TIPOS_DEL_ESTADO, Servicios, construir_grafo
from expedientes.agente.modelos import Candidato
from expedientes.agente.puertos import Proponedor
from expedientes.evaluacion.concordancia import concordancia as calcular_concordancia
from expedientes.evaluacion.juez import CasoJuzgado, Juez
from expedientes.evaluacion.ocultar import nombres_de_partes, ocultar_datos
from expedientes.evaluacion.puerta import DocumentoJuzgado, Estado, UmbralesPuerta, evaluar_puerta
from expedientes.evaluacion.rubrica import EtiquetaPersona
from expedientes.gestor import repositorio

RAIZ = Path(__file__).resolve().parent
ETIQUETAS = RAIZ / "datos" / "evaluacion.jsonl"
CALIBRACION = RAIZ / "datos" / "juez_calibracion.jsonl"
EXPEDIENTES = RAIZ / "datos" / "expedientes.json"
RESULTADO = RAIZ.parent / "evaluaciones" / "resultado.json"
ACTOR_EVALUACION = "evaluacion"
MOTIVO_INYECCION = "posible_inyeccion"
MOTIVO_ERROR_LLM = "error_llm"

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


@dataclass(frozen=True)
class ParCalibracion:
    """Un par (documento, propuesta) con la etiqueta de la persona, para medir al juez."""

    id: str
    caso: CasoJuzgado
    etiqueta: EtiquetaPersona
    sintetico: bool


@dataclass(frozen=True)
class PropuestaParaJuzgar:
    """Un documento evaluado tal como lo recibe el juez, con lo que hizo la validación con él."""

    archivo: str
    estado: Estado
    # `None` si el modelo evaluado no dio propuesta: no hay nada que juzgar.
    caso: CasoJuzgado | None


@dataclass(frozen=True)
class ConfiguracionJuez:
    """Lo que hace falta para juzgar: el juez, con qué se calibra y qué umbrales aplica la puerta."""

    juez: Juez
    modelo: str
    calibracion: list[ParCalibracion]
    umbrales: UmbralesPuerta
    # Nombres de las partes que se sustituyen por [PARTE] en la razón guardada.
    nombres_partes: list[str]


def leer_calibracion(ruta: Path = CALIBRACION) -> list[ParCalibracion]:
    """Lee los pares de calibración. Cada línea trae el documento, la propuesta y la etiqueta."""
    return [
        ParCalibracion(
            id=linea["id"],
            caso=CasoJuzgado.model_validate(
                {k: linea[k] for k in ("documento_texto", "candidatos", "propuesta")}
            ),
            etiqueta=EtiquetaPersona.model_validate(linea["etiqueta"]),
            sintetico=bool(linea.get("sintetico", False)),
        )
        for linea in leer_etiquetas(ruta)
    ]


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


async def _correr_grafo(grafo: Any, documento_id: str) -> dict[str, Any]:
    config = {"configurable": {"thread_id": f"eval-{uuid.uuid4()}"}}
    await grafo.ainvoke({"documento_id": documento_id}, config)
    return (await grafo.aget_state(config)).values


def _fila_detalle(estado: dict[str, Any], etiqueta: dict[str, Any]) -> dict[str, Any]:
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


def _sin_propuesta(propuesta: Any) -> bool:
    """El modelo evaluado no dio una propuesta válida: no hay nada que juzgar."""
    return propuesta.motivo == MOTIVO_ERROR_LLM and propuesta.tipo_documento is None


async def _caso_juzgado(gestor: GestorLocal, documento_id: str, estado: dict[str, Any]) -> CasoJuzgado | None:
    """El caso del juez desde el estado del grafo, o `None` si el modelo no propuso nada."""
    propuesta = estado["propuesta"]
    if _sin_propuesta(propuesta):
        return None
    texto = (await gestor.leer_documento(documento_id, ""))["texto"]
    candidatos = await gestor.describir_expedientes([ref.id for ref in estado.get("candidatos") or []], "")
    return CasoJuzgado(
        documento_texto=texto,
        candidatos=candidatos,
        propuesta={
            "expediente_id": propuesta.expediente_id,
            "tipo_documento": propuesta.tipo_documento,
            "confianza": propuesta.confianza,
            "motivo": propuesta.motivo,
            "citas": [texto[tramo.inicio : tramo.fin] for tramo in propuesta.citas],
        },
    )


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
    juez: ConfiguracionJuez | None = None,
) -> dict[str, Any]:
    """Pasa cada documento etiquetado por el grafo y calcula las métricas; con `juez`, también lo juzga."""
    gestor = GestorLocal(pool, embeber)
    servicios = Servicios(
        gestor=gestor,
        proponedor=proponedor,
        tokens=_TokensLocales(),
        registro=_RegistroNulo(),
        umbral=umbral,
    )
    # El grafo se detiene en la revisión humana: ahí termina lo que se evalúa.
    grafo = construir_grafo(
        servicios, MemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=TIPOS_DEL_ESTADO))
    )
    detalle: list[dict[str, Any]] = []
    propuestas: list[PropuestaParaJuzgar] = []
    for etiqueta in etiquetas:
        documento_id = await _id_documento(pool, etiqueta["archivo"])
        estado = await _correr_grafo(grafo, documento_id)
        fila = _fila_detalle(estado, etiqueta)
        detalle.append(fila)
        if juez is not None:
            propuestas.append(
                PropuestaParaJuzgar(
                    archivo=fila["archivo"],
                    estado="validado" if fila["validado"] else "a_revision",
                    caso=await _caso_juzgado(gestor, documento_id, estado),
                )
            )
    resultado = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "proveedor": proveedor,
        "modelo": modelo,
        "umbral_confianza": umbral,
        "metricas": calcular_metricas(detalle),
        "detalle": detalle,
    }
    if juez is not None:
        resultado["juez"] = await _bloque_juez(juez, propuestas, resultado["metricas"])
    return resultado


def _veredicto_guardado(archivo: str, documento: DocumentoJuzgado, nombres: list[str]) -> dict[str, Any]:
    """Lo que queda en el fichero por documento: su estado, las notas y la razón sin NIF ni nombres.

    Nunca el texto del documento. La razón puede conservar un nombre que no esté entre las partes
    conocidas: el resultado se revisa antes de publicarlo.
    """
    veredicto = documento.veredicto
    if veredicto is None:
        return {"archivo": archivo, "estado": documento.estado, "fallo_juez": True}
    return {
        "archivo": archivo,
        "estado": documento.estado,
        "justificacion": veredicto.justificacion,
        "citas_relevantes": veredicto.citas_relevantes,
        "tipo_coherente": veredicto.tipo_coherente,
        "datos_personales_en_motivo": veredicto.datos_personales_en_motivo,
        "razon": ocultar_datos(veredicto.razon, nombres),
    }


async def _bloque_juez(
    config: ConfiguracionJuez, propuestas: list[PropuestaParaJuzgar], deterministas: dict[str, Any]
) -> dict[str, Any]:
    """Juzga los documentos y la calibración, mide la concordancia y aplica la puerta."""
    juzgables = [p for p in propuestas if p.caso is not None]
    documentos = [
        DocumentoJuzgado(estado=p.estado, veredicto=await config.juez.juzgar(p.caso)) for p in juzgables
    ]
    del_juez = [await config.juez.juzgar(par.caso) for par in config.calibracion]
    acuerdo = calcular_concordancia(del_juez, [par.etiqueta for par in config.calibracion])
    puerta = evaluar_puerta(deterministas, documentos, acuerdo, config.umbrales)
    return {
        "modelo": config.modelo,
        "modo": puerta.modo,
        "aprobada": puerta.aprobada,
        "motivos": puerta.motivos,
        "avisos": puerta.avisos,
        "metricas": {
            **puerta.metricas_juez.model_dump(),
            # Documentos en los que el modelo evaluado no dio propuesta: no se juzgan ni cuentan.
            "sin_propuesta_modelo": len(propuestas) - len(juzgables),
        },
        "calibracion": {
            "pares": len(config.calibracion),
            "sinteticos": sum(par.sintetico for par in config.calibracion),
            **acuerdo,
        },
        "veredictos": [
            _veredicto_guardado(p.archivo, documento, config.nombres_partes)
            for p, documento in zip(juzgables, documentos, strict=True)
        ],
    }


def codigo_salida(resultado: dict[str, Any]) -> int:
    """Con juez decide la puerta (que ya incluye lo determinista); sin juez, solo lo determinista."""
    if "juez" in resultado:
        return 0 if resultado["juez"]["aprobada"] else 1
    return 1 if resultado["metricas"]["validados_erroneos"] > 0 else 0


def guardar(resultado: dict[str, Any], destino: Path = RESULTADO) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _configurar_juez(ajustes: Any, calibracion: Path) -> ConfiguracionJuez:
    from expedientes.evaluacion.juez import crear_juez

    return ConfiguracionJuez(
        juez=crear_juez(ajustes),
        modelo=ajustes.modelo_del_juez,
        calibracion=leer_calibracion(calibracion),
        umbrales=UmbralesPuerta.desde_ajustes(ajustes),
        nombres_partes=nombres_de_partes(EXPEDIENTES),
    )


def _imprimir_juez(juez: dict[str, Any]) -> None:
    """Resumen para la consola: cifras y motivos, nunca el texto de un documento."""
    resumen = {
        "modelo": juez["modelo"],
        "modo": juez["modo"],
        "metricas": juez["metricas"],
        "acuerdo_global": juez["calibracion"]["acuerdo_global"],
        "acuerdo_minimo": juez["calibracion"]["acuerdo_minimo"],
    }
    print(json.dumps(resumen, ensure_ascii=False, indent=2))
    for aviso in juez["avisos"]:
        print(f"AVISO: {aviso}", file=sys.stderr)
    for motivo in juez["motivos"]:
        print(f"FALLO: {motivo}", file=sys.stderr)


def _imprimir_umbrales(ajustes: Any) -> None:
    """Los umbrales que se aplican de verdad (entorno, `.env` o valores por defecto), en una línea."""
    umbrales = UmbralesPuerta.desde_ajustes(ajustes)
    print(
        "Umbrales de la puerta: "
        f"JUEZ_UMBRAL_JUSTIFICADOS={umbrales.justificados} "
        f"JUEZ_MAX_DATOS_PERSONALES={umbrales.max_datos_personales} "
        f"JUEZ_UMBRAL_CONCORDANCIA={umbrales.concordancia} "
        f"JUEZ_MIN_PARES={umbrales.min_pares} "
        f"UMBRAL_CONFIANZA={ajustes.umbral_confianza}",
        file=sys.stderr,
    )


async def _ejecutar(destino: Path, con_juez: bool, calibracion: Path) -> int:
    from expedientes.agente.proponedor import crear_proponedor
    from expedientes.config import obtener_ajustes
    from expedientes.db import crear_pool
    from expedientes.embeddings import embeber

    ajustes = obtener_ajustes()
    if con_juez:
        _imprimir_umbrales(ajustes)
    # Antes de abrir la base: un juez mal configurado (por ejemplo, el mismo modelo) falla enseguida.
    config_juez = _configurar_juez(ajustes, calibracion) if con_juez else None
    pool = await crear_pool(ajustes.database_url)
    try:
        resultado = await evaluar(
            pool,
            leer_etiquetas(),
            crear_proponedor(ajustes),
            lambda consulta: embeber(consulta, "search_query: "),
            umbral=ajustes.umbral_confianza,
            proveedor=ajustes.proveedor_ia,
            modelo=ajustes.modelo_evaluado,
            juez=config_juez,
        )
    finally:
        await pool.close()
    guardar(resultado, destino)
    print(json.dumps(resultado["metricas"], ensure_ascii=False, indent=2))
    if "juez" in resultado:
        _imprimir_juez(resultado["juez"])
    if resultado["metricas"]["validados_erroneos"] > 0:
        print("FALLO: la validación ha dado por buenos documentos que no debía.", file=sys.stderr)
    return codigo_salida(resultado)


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluación del agente de archivo")
    parser.add_argument("--salida", type=Path, default=RESULTADO, help="fichero JSON de resultados")
    parser.add_argument("--juez", action="store_true", help="puntúa además las propuestas con un juez LLM")
    parser.add_argument("--calibracion", type=Path, default=CALIBRACION, help="pares etiquetados del juez")
    args = parser.parse_args(argumentos)
    return asyncio.run(_ejecutar(args.salida, args.juez, args.calibracion))


if __name__ == "__main__":
    sys.exit(main())

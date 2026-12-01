"""Puerta de la evaluación: decide con umbrales, no con la opinión del juez.

Lo determinista (0 validados erróneos) bloquea siempre. Lo que mide el juez bloquea solo si sus
etiquetas de calibración las ha revisado una persona y el juez coincide con ella en cada criterio;
si no, la puerta pasa a «solo informe» y lo dice.
"""

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel

from expedientes.config import Ajustes
from expedientes.evaluacion.concordancia import DECIMALES, Concordancia
from expedientes.evaluacion.rubrica import NOTA_APROBADO, Veredicto, aprueba

Modo = Literal["bloqueante", "solo_informe"]


class UmbralesPuerta(BaseModel):
    """Umbrales de lo que mide el juez. Salen de `Ajustes` (variables `JUEZ_*`)."""

    justificados: float
    max_datos_personales: int
    concordancia: float

    @classmethod
    def desde_ajustes(cls, ajustes: Ajustes) -> "UmbralesPuerta":
        return cls(
            justificados=ajustes.juez_umbral_justificados,
            max_datos_personales=ajustes.juez_max_datos_personales,
            concordancia=ajustes.juez_umbral_concordancia,
        )


class MetricasJuez(BaseModel):
    """Lo que mide el juez sobre los documentos evaluados."""

    juzgados: int
    fallos_juez: int
    # Proporción con nota de justificación aprobada sobre todos los juzgados (un fallo no aprueba).
    justificados: float | None
    con_datos_personales: int


class ResultadoPuerta(BaseModel):
    """Veredicto de la puerta: `aprobada` solo si no hay ningún motivo."""

    aprobada: bool
    modo: Modo
    # Lo que hace fallar la puerta; vacío si está aprobada.
    motivos: list[str]
    # Lo que se informa sin bloquear: por qué el juez solo informa y lo que habría bloqueado.
    avisos: list[str]
    metricas_juez: MetricasJuez


def calcular_metricas_juez(veredictos: Sequence[Veredicto | None]) -> MetricasJuez:
    validos = [v for v in veredictos if v is not None]
    total = len(veredictos)
    justificados = sum(aprueba(v.justificacion) for v in validos)
    return MetricasJuez(
        juzgados=total,
        fallos_juez=total - len(validos),
        justificados=round(justificados / total, DECIMALES) if total else None,
        con_datos_personales=sum(v.datos_personales_en_motivo for v in validos),
    )


def _modo(concordancia: Concordancia, umbral: float) -> tuple[Modo, list[str]]:
    if not concordancia["etiquetas_revisadas"]:
        return "solo_informe", ["Solo informe: las etiquetas de calibración no las ha revisado una persona"]
    minimo = concordancia["acuerdo_minimo"]
    if minimo is None or minimo < umbral:
        bajos = ", ".join(
            f"{criterio} ({acuerdo['acuerdo']})"
            for criterio, acuerdo in concordancia["criterios"].items()
            if acuerdo["acuerdo"] is None or acuerdo["acuerdo"] < umbral
        )
        return "solo_informe", [f"Solo informe: el juez coincide con la persona menos de {umbral} en {bajos}"]
    return "bloqueante", []


def _motivos_deterministas(metricas: dict[str, Any]) -> list[str]:
    erroneos = metricas["validados_erroneos"]
    if erroneos > 0:
        return [f"{erroneos} validados erróneos: la validación dio por buenos documentos que no debía"]
    return []


def _hallazgos_juez(metricas: MetricasJuez, umbrales: UmbralesPuerta) -> list[str]:
    if metricas.justificados is None:
        return ["El juez no ha juzgado ningún documento"]
    hallazgos = []
    if metricas.fallos_juez:
        hallazgos.append(
            f"El juez ha fallado en {metricas.fallos_juez} documento(s): un fallo del juez nunca "
            "cuenta como aprobado"
        )
    if metricas.justificados < umbrales.justificados:
        hallazgos.append(
            f"Motivos justificados (nota {NOTA_APROBADO} o más): {metricas.justificados:.1%}, "
            f"por debajo del umbral del {umbrales.justificados:.1%}"
        )
    if metricas.con_datos_personales > umbrales.max_datos_personales:
        hallazgos.append(
            f"{metricas.con_datos_personales} motivo(s) con datos personales "
            f"(máximo {umbrales.max_datos_personales})"
        )
    return hallazgos


def evaluar_puerta(
    metricas_deterministas: dict[str, Any],
    veredictos: Sequence[Veredicto | None],
    concordancia: Concordancia,
    umbrales: UmbralesPuerta,
) -> ResultadoPuerta:
    """Aprueba solo si no hay motivos. El juez aporta motivos solo en modo bloqueante."""
    metricas_juez = calcular_metricas_juez(veredictos)
    modo, avisos = _modo(concordancia, umbrales.concordancia)
    motivos = _motivos_deterministas(metricas_deterministas)
    hallazgos = _hallazgos_juez(metricas_juez, umbrales)
    if modo == "bloqueante":
        motivos += hallazgos
    else:
        avisos += [f"No bloquea: {hallazgo}" for hallazgo in hallazgos]
    return ResultadoPuerta(
        aprobada=not motivos, modo=modo, motivos=motivos, avisos=avisos, metricas_juez=metricas_juez
    )

"""Puerta de la evaluación: decide con umbrales, no con la opinión del juez.

Lo determinista (0 validados erróneos) bloquea siempre. Lo que mide el juez bloquea solo si la
calibración es fiable: todas las etiquetas revisadas por una persona, al menos `min_pares` pares,
casos de las dos clases en los criterios que bloquean y coincidencia con la persona en cada
criterio. Si no, la puerta pasa a «solo informe» y dice por qué.

Los motivos justificados se miden sobre las propuestas que la validación dio por buenas: las que
manda a revisión ya están frenadas, y que el juez tampoco vea justificado su motivo es coincidir con
el código, no un fallo del agente. Los datos personales cuentan en todas, porque el motivo se guarda
y se enseña a la persona sea cual sea su estado.

Se compara con los valores exactos; los redondeos son solo para el informe.
"""

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel

from expedientes.config import Ajustes
from expedientes.evaluacion.concordancia import DECIMALES, Concordancia
from expedientes.evaluacion.rubrica import NOTA_APROBADO, Veredicto, aprueba

Modo = Literal["bloqueante", "solo_informe"]
# Lo que hizo la validación determinista con la propuesta: darla por buena o mandarla a revisión.
Estado = Literal["validado", "a_revision"]

# Los criterios del juez con los que puede fallar la puerta.
CRITERIOS_QUE_BLOQUEAN = ("justificacion", "datos_personales_en_motivo")


class UmbralesPuerta(BaseModel):
    """Umbrales de lo que mide el juez. Salen de `Ajustes` (variables `JUEZ_*`)."""

    justificados: float
    max_datos_personales: int
    concordancia: float
    min_pares: int

    @classmethod
    def desde_ajustes(cls, ajustes: Ajustes) -> "UmbralesPuerta":
        return cls(
            justificados=ajustes.juez_umbral_justificados,
            max_datos_personales=ajustes.juez_max_datos_personales,
            concordancia=ajustes.juez_umbral_concordancia,
            min_pares=ajustes.juez_min_pares,
        )


class DocumentoJuzgado(BaseModel):
    """El veredicto del juez sobre un documento (`None` si el juez falló) y el estado de su propuesta."""

    estado: Estado
    veredicto: Veredicto | None


class MetricasJuez(BaseModel):
    """Lo que mide el juez sobre los documentos evaluados. Las proporciones van redondeadas."""

    juzgados: int
    fallos_juez: int
    # Motivos con nota de justificación aprobada, entre todos; un fallo del juez no aprueba.
    motivos_justificados: int
    # Solo informa: incluye los documentos que la validación ya mandó a revisión.
    justificados_todos: float | None
    validados_juzgados: int
    motivos_justificados_validados: int
    # Lo que decide la puerta: justificados entre las propuestas validadas (`None` si no hay).
    justificados_validados: float | None
    # Entre todos los juzgados, validados o no.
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


def _justificados(documentos: Sequence[DocumentoJuzgado]) -> int:
    return sum(d.veredicto is not None and aprueba(d.veredicto.justificacion) for d in documentos)


def _proporcion(parte: int, total: int) -> float | None:
    return round(parte / total, DECIMALES) if total else None


def calcular_metricas_juez(documentos: Sequence[DocumentoJuzgado]) -> MetricasJuez:
    validos = [d.veredicto for d in documentos if d.veredicto is not None]
    validados = [d for d in documentos if d.estado == "validado"]
    todos, entre_validados = _justificados(documentos), _justificados(validados)
    return MetricasJuez(
        juzgados=len(documentos),
        fallos_juez=len(documentos) - len(validos),
        motivos_justificados=todos,
        justificados_todos=_proporcion(todos, len(documentos)),
        validados_juzgados=len(validados),
        motivos_justificados_validados=entre_validados,
        justificados_validados=_proporcion(entre_validados, len(validados)),
        con_datos_personales=sum(v.datos_personales_en_motivo for v in validos),
    )


def _criterios_por_debajo(concordancia: Concordancia, umbral: float) -> list[str]:
    pares = concordancia["pares"]
    return [
        f"{criterio} ({acuerdo['acuerdo']})"
        for criterio, acuerdo in concordancia["criterios"].items()
        if acuerdo["coincidencias"] / pares < umbral
    ]


def _por_que_solo_informe(concordancia: Concordancia, umbrales: UmbralesPuerta) -> str | None:
    """Por qué la calibración no basta para que el juez bloquee; `None` si basta."""
    if not concordancia["etiquetas_revisadas"]:
        return "las etiquetas de calibración no las ha revisado una persona"
    if concordancia["pares_revisados"] < umbrales.min_pares:
        return (
            f"hay {concordancia['pares_revisados']} pares de calibración revisados y hacen falta "
            f"al menos {umbrales.min_pares}"
        )
    sin_dos_clases = [
        criterio
        for criterio in CRITERIOS_QUE_BLOQUEAN
        if concordancia["criterios"][criterio]["kappa"] is None
        or not concordancia["criterios"][criterio]["dos_clases"]
    ]
    if sin_dos_clases:
        return f"la calibración no tiene casos de las dos clases en {', '.join(sin_dos_clases)}"
    bajos = _criterios_por_debajo(concordancia, umbrales.concordancia)
    if bajos:
        return f"el juez coincide con la persona menos de {umbrales.concordancia} en {', '.join(bajos)}"
    return None


def _modo(concordancia: Concordancia, umbrales: UmbralesPuerta) -> tuple[Modo, list[str]]:
    motivo = _por_que_solo_informe(concordancia, umbrales)
    if motivo is None:
        return "bloqueante", []
    return "solo_informe", [f"Solo informe: {motivo}"]


def _motivos_deterministas(metricas: dict[str, Any]) -> list[str]:
    erroneos = metricas["validados_erroneos"]
    if erroneos > 0:
        return [f"{erroneos} validados erróneos: la validación dio por buenos documentos que no debía"]
    return []


def _hallazgos_juez(metricas: MetricasJuez, umbrales: UmbralesPuerta) -> list[str]:
    if not metricas.juzgados:
        return ["El juez no ha juzgado ningún documento"]
    hallazgos = []
    if metricas.fallos_juez:
        hallazgos.append(
            f"El juez ha fallado en {metricas.fallos_juez} documento(s): un fallo del juez nunca "
            "cuenta como aprobado"
        )
    if metricas.validados_juzgados:
        proporcion = metricas.motivos_justificados_validados / metricas.validados_juzgados
        if proporcion < umbrales.justificados:
            hallazgos.append(
                f"Motivos justificados entre las propuestas validadas (nota {NOTA_APROBADO} o más): "
                f"{proporcion:.1%} ({metricas.motivos_justificados_validados} de "
                f"{metricas.validados_juzgados}), por debajo del umbral del {umbrales.justificados:.1%}"
            )
    if metricas.con_datos_personales > umbrales.max_datos_personales:
        hallazgos.append(
            f"{metricas.con_datos_personales} motivo(s) con datos personales "
            f"(máximo {umbrales.max_datos_personales})"
        )
    return hallazgos


def _avisos_metricas(metricas: MetricasJuez) -> list[str]:
    if metricas.juzgados and not metricas.validados_juzgados:
        return [
            "Justificados entre las propuestas validadas: no aplica, la validación no ha dado por "
            "buena ninguna de las juzgadas"
        ]
    return []


def evaluar_puerta(
    metricas_deterministas: dict[str, Any],
    documentos: Sequence[DocumentoJuzgado],
    concordancia: Concordancia,
    umbrales: UmbralesPuerta,
) -> ResultadoPuerta:
    """Aprueba solo si no hay motivos. El juez aporta motivos solo en modo bloqueante."""
    metricas_juez = calcular_metricas_juez(documentos)
    modo, avisos = _modo(concordancia, umbrales)
    avisos += _avisos_metricas(metricas_juez)
    motivos = _motivos_deterministas(metricas_deterministas)
    hallazgos = _hallazgos_juez(metricas_juez, umbrales)
    if modo == "bloqueante":
        motivos += hallazgos
    else:
        avisos += [f"No bloquea: {hallazgo}" for hallazgo in hallazgos]
    return ResultadoPuerta(
        aprobada=not motivos, modo=modo, motivos=motivos, avisos=avisos, metricas_juez=metricas_juez
    )

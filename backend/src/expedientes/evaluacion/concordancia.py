"""Concordancia del juez con las etiquetas de una persona: acuerdo por criterio y kappa de Cohen.

Cada criterio se binariza (las notas de 1 a 5, aprobado con 4 o más) y se compara caso a caso.
Un fallo del juez (`None`) es una categoría más que la persona nunca usa: siempre desacuerdo.
Los acuerdos y la kappa se redondean para el informe; las coincidencias son exactas, y la puerta
compara con ellas.
"""

import math
from collections.abc import Sequence
from typing import TypedDict

from expedientes.evaluacion.rubrica import EtiquetaPersona, Veredicto, aprueba

CRITERIOS = ("justificacion", "citas_relevantes", "tipo_coherente", "datos_personales_en_motivo")
DECIMALES = 4


class AcuerdoCriterio(TypedDict):
    coincidencias: int
    acuerdo: float | None
    # None si no da para calcularla: sin pares, o los dos dicen siempre lo mismo.
    kappa: float | None
    # Si las etiquetas de la persona tienen casos de las dos clases (sí y no) en este criterio.
    dos_clases: bool


class Concordancia(TypedDict):
    pares: int
    pares_revisados: int
    fallos_juez: int
    etiquetas_revisadas: bool
    criterios: dict[str, AcuerdoCriterio]
    acuerdo_global: float | None
    acuerdo_minimo: float | None


def _decisiones(notas: Veredicto | None) -> dict[str, bool | None]:
    """Cada criterio como sí o no; todo `None` si el juez ha fallado."""
    if notas is None:
        return dict.fromkeys(CRITERIOS)
    return {
        "justificacion": aprueba(notas.justificacion),
        "citas_relevantes": aprueba(notas.citas_relevantes),
        "tipo_coherente": notas.tipo_coherente,
        "datos_personales_en_motivo": notas.datos_personales_en_motivo,
    }


def _redondear(valor: float | None) -> float | None:
    return None if valor is None else round(valor, DECIMALES)


def _kappa(juez: list[bool | None], persona: list[bool | None], observado: float) -> float | None:
    total = len(persona)
    esperado = sum((juez.count(clase) / total) * (persona.count(clase) / total) for clase in (True, False))
    return None if math.isclose(esperado, 1) else (observado - esperado) / (1 - esperado)


def _acuerdo(juez: list[bool | None], persona: list[bool | None]) -> AcuerdoCriterio:
    total = len(persona)
    coincidencias = sum(j is p for j, p in zip(juez, persona, strict=True))
    dos_clases = {True, False} <= set(persona)
    if not total:
        return {"coincidencias": 0, "acuerdo": None, "kappa": None, "dos_clases": dos_clases}
    observado = coincidencias / total
    return {
        "coincidencias": coincidencias,
        "acuerdo": _redondear(observado),
        "kappa": _redondear(_kappa(juez, persona, observado)),
        "dos_clases": dos_clases,
    }


def _acuerdos_resumen(criterios: dict[str, AcuerdoCriterio], pares: int) -> tuple[float | None, float | None]:
    """Acuerdo global (todas las decisiones) y el del peor criterio, para el informe."""
    if not pares:
        return None, None
    coincidencias = [c["coincidencias"] for c in criterios.values()]
    global_ = sum(coincidencias) / (len(coincidencias) * pares)
    return _redondear(global_), _redondear(min(coincidencias) / pares)


def concordancia(
    veredictos: Sequence[Veredicto | None], etiquetas: Sequence[EtiquetaPersona]
) -> Concordancia:
    """Compara el veredicto del juez con la etiqueta de la persona, caso a caso y en el mismo orden."""
    if len(veredictos) != len(etiquetas):
        raise ValueError("Los veredictos y las etiquetas deben tener la misma longitud")
    del_juez = [_decisiones(v) for v in veredictos]
    de_la_persona = [_decisiones(e) for e in etiquetas]
    criterios = {
        criterio: _acuerdo([d[criterio] for d in del_juez], [d[criterio] for d in de_la_persona])
        for criterio in CRITERIOS
    }
    acuerdo_global, acuerdo_minimo = _acuerdos_resumen(criterios, len(etiquetas))
    pares_revisados = sum(e.revisado_por_persona for e in etiquetas)
    return {
        "pares": len(etiquetas),
        "pares_revisados": pares_revisados,
        "fallos_juez": sum(v is None for v in veredictos),
        "etiquetas_revisadas": bool(etiquetas) and pares_revisados == len(etiquetas),
        "criterios": criterios,
        "acuerdo_global": acuerdo_global,
        "acuerdo_minimo": acuerdo_minimo,
    }

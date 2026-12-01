"""Reglas deterministas que validan la propuesta del modelo."""

from expedientes.agente.extractores import (
    detectar_inyeccion,
    extraer_nifs,
    extraer_numeros_procedimiento,
    localizar_citas,
)
from expedientes.agente.modelos import Candidato, PropuestaLLM, Validacion


def validar(propuesta: PropuestaLLM, candidatos: list[Candidato], texto: str, umbral: float) -> Validacion:
    """Comprueba la propuesta contra los candidatos y el texto; ok solo si no hay motivos."""
    motivos: list[str] = []

    elegido: Candidato | None = None
    if propuesta.expediente_id is None:
        motivos.append("sin_expediente")
    else:
        elegido = next((c for c in candidatos if c.id == propuesta.expediente_id), None)
        if elegido is None:
            motivos.append("expediente_fuera_de_candidatos")

    numeros = extraer_numeros_procedimiento(texto)
    if not numeros:
        motivos.append("procedimiento_ausente")
    elif elegido is not None and elegido.numero_procedimiento not in numeros:
        motivos.append("procedimiento_no_coincide")

    nifs = extraer_nifs(texto)
    if elegido is not None and nifs and not set(nifs) & {n.upper() for n in elegido.nifs}:
        motivos.append("nif_no_coincide")

    _, no_encontradas = localizar_citas(texto, propuesta.citas)
    if no_encontradas:
        motivos.append("cita_no_literal")

    if propuesta.confianza < umbral:
        motivos.append("confianza_baja")

    if detectar_inyeccion(texto):
        motivos.append("posible_inyeccion")

    return Validacion(ok=not motivos, motivos=motivos)

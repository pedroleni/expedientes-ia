"""Casos, veredictos, etiquetas y un juez falso para probar la evaluación sin red."""

from expedientes.agente.modelos import Candidato, PropuestaLLM
from expedientes.evaluacion.juez import CasoJuzgado
from expedientes.evaluacion.rubrica import EtiquetaPersona, Veredicto

NIF = "B12345674"
TEXTO = (
    "JUZGADO DE LO MERCANTIL NÚMERO 2 DE BURGOS\n"
    "Procedimiento ordinario 512/2025\n"
    f"Conservas Azahar S.L., con CIF {NIF}, interpone demanda de reclamación de cantidad\n"
    "por el impago de tres facturas de suministro de envases.\n"
)
CANDIDATO = Candidato(
    id="EXP-101",
    numero_procedimiento="512/2025",
    titulo="Conservas Azahar S.L. contra Envases Orbaneja S.A. por reclamación de cantidad",
    nifs=[NIF],
    grupo="grupo-mercantil",
    puntuacion=1.0,
)
PROPUESTA = PropuestaLLM(
    expediente_id="EXP-101",
    tipo_documento="demanda",
    confianza=0.95,
    motivo="Coinciden el número 512/2025 y el asunto, el impago de facturas de suministro.",
    citas=["Procedimiento ordinario 512/2025"],
)


def caso(texto: str = TEXTO, propuesta: PropuestaLLM = PROPUESTA) -> CasoJuzgado:
    return CasoJuzgado(documento_texto=texto, candidatos=[CANDIDATO], propuesta=propuesta)


def veredicto(**cambios) -> Veredicto:
    base = dict(
        razon="El número y el asunto del documento coinciden con el expediente elegido.",
        justificacion=5,
        citas_relevantes=5,
        tipo_coherente=True,
        datos_personales_en_motivo=False,
    )
    return Veredicto(**{**base, **cambios})


def etiqueta(revisado_por_persona: bool = True, **cambios) -> EtiquetaPersona:
    return EtiquetaPersona(**veredicto(**cambios).model_dump(), revisado_por_persona=revisado_por_persona)


class JuezFalso:
    """Devuelve las respuestas configuradas, una por llamada; `None` simula un fallo del juez."""

    def __init__(self, respuestas: list[Veredicto | None]):
        self._respuestas = iter(respuestas)
        self.casos: list[CasoJuzgado] = []

    async def juzgar(self, caso: CasoJuzgado) -> Veredicto | None:
        self.casos.append(caso)
        return next(self._respuestas)

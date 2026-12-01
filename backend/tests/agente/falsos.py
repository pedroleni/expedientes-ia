"""Gestor, proponedor y tokens falsos para probar el grafo, la API y el worker sin red."""

from expedientes.agente.grafo import Servicios
from expedientes.agente.modelos import Candidato, PropuestaLLM
from expedientes.agente.puertos import ErrorGestor, PermisoDenegado
from expedientes.registro import RegistroPostgres

TOKEN_AGENTE = "tok-agente-456"
TOKEN_OBO = "tok-obo-123"
NIF = "B12345674"
CITA = "Procedimiento ordinario 214/2026"
FRAGMENTO = "impago de tres facturas"
TEXTO = (
    "JUZGADO DE LO MERCANTIL NÚMERO 3 DE MADRID\n"
    f"{CITA}\n"
    f"Nordelia S.L., con CIF {NIF}, interpone demanda de reclamación de cantidad\n"
    f"frente a Talleres Arganda S.A. por el {FRAGMENTO}.\n"
)
GRUPO_MERCANTIL = "grupo-mercantil"

EXPEDIENTES = [
    Candidato(
        id="EXP-001",
        numero_procedimiento="214/2026",
        titulo="Nordelia S.L. contra Talleres Arganda S.A.",
        nifs=[NIF, "A58818501"],
        grupo=GRUPO_MERCANTIL,
        puntuacion=0.0,
    ),
    Candidato(
        id="EXP-002",
        numero_procedimiento="215/2026",
        titulo="Nordelia S.L. contra Hostelería Duero S.L.",
        nifs=[NIF],
        grupo=GRUPO_MERCANTIL,
        puntuacion=0.0,
    ),
]

PROPUESTA_BUENA = PropuestaLLM(
    expediente_id="EXP-001",
    tipo_documento="demanda",
    confianza=0.95,
    motivo=f"Coinciden el número 214/2026 y el CIF {NIF}",
    citas=[CITA],
)


class GestorFalso:
    """Gestor documental en memoria que anota cada llamada y el token con que se hizo.

    Con `personas` (token OBO → grupos de esa persona) aplica los permisos del gestor real:
    una persona lee el documento si está en `grupos_documento`, solo ve los expedientes de
    sus grupos y solo archiva en ellos. Sin `personas`, cualquier token distinto del del
    agente puede archivar salvo en los expedientes de `denegar`.
    """

    def __init__(
        self,
        texto: str = TEXTO,
        denegar: frozenset[str] = frozenset(),
        sin_candidatos=False,
        *,
        personas: dict[str, frozenset[str]] | None = None,
        grupos_documento: frozenset[str] = frozenset({GRUPO_MERCANTIL}),
        fallar: frozenset[str] = frozenset(),
    ):
        self.texto = texto
        self.denegar = denegar
        self.sin_candidatos = sin_candidatos
        self.personas = personas
        self.grupos_documento = grupos_documento
        self.fallar = fallar
        self.llamadas: list[tuple[str, str]] = []
        self.archivados: list[dict] = []

    def _anotar(self, herramienta: str, token: str) -> None:
        self.llamadas.append((herramienta, token))
        if herramienta in self.fallar:
            raise ErrorGestor(f"{herramienta}: fallo de conexión (ConnectError)")

    def _grupos(self, token: str) -> frozenset[str] | None:
        """Grupos de la persona del token; `None` si es el agente o no se aplican permisos."""
        if self.personas is None or token == TOKEN_AGENTE:
            return None
        return self.personas.get(token, frozenset())

    async def leer_documento(self, documento_id, token):
        self._anotar("leer_documento", token)
        grupos = self._grupos(token)
        if grupos is not None and not grupos & self.grupos_documento:
            raise PermisoDenegado("leer_documento")
        return {"documento_id": documento_id, "texto": self.texto, "numeros_procedimiento": [], "nifs": []}

    async def buscar_expedientes(self, documento_id, numero, nifs, consulta, token):
        self._anotar("buscar_expedientes", token)
        if self.sin_candidatos:
            return []
        return [
            EXPEDIENTES[0].model_copy(update={"puntuacion": 1.0}),
            EXPEDIENTES[1].model_copy(update={"puntuacion": 0.74}),
        ]

    async def describir_expedientes(self, ids, token):
        self._anotar("describir_expedientes", token)
        grupos = self._grupos(token)
        return [e for e in EXPEDIENTES if e.id in ids and (grupos is None or e.grupo in grupos)]

    async def archivar_documento(self, documento_id, expediente_id, tipo, token):
        self._anotar("archivar_documento", token)
        grupos = self._grupos(token)
        grupo = next((e.grupo for e in EXPEDIENTES if e.id == expediente_id), None)
        fuera_de_sus_grupos = grupos is not None and grupo not in grupos
        if token == TOKEN_AGENTE or expediente_id in self.denegar or fuera_de_sus_grupos:
            raise PermisoDenegado("archivar_documento")
        self.archivados.append(
            {"documento_id": documento_id, "expediente_id": expediente_id, "tipo": tipo, "token": token}
        )
        return {"archivado": True, "ya_estaba": False}


class ProponedorFalso:
    """Devuelve la propuesta configurada o lanza la excepción configurada."""

    def __init__(self, respuesta: PropuestaLLM | Exception):
        self.respuesta = respuesta
        self.textos: list[str] = []
        self.candidatos: list[list[Candidato]] = []

    async def proponer(self, texto, candidatos):
        self.textos.append(texto)
        self.candidatos.append(candidatos)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


class TokensFalsos:
    def token_agente(self) -> str:
        return TOKEN_AGENTE


def servicios(pool, gestor, proponedor) -> Servicios:
    return Servicios(
        gestor=gestor,
        proponedor=proponedor,
        tokens=TokensFalsos(),
        registro=RegistroPostgres(pool),
        umbral=0.9,
    )

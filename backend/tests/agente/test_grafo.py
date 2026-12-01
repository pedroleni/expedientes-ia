"""Grafo de archivo: pausa humana, reanudación con token OBO y estado mínimo en Postgres."""

import json
import logging
import os
import uuid

import pytest
from langgraph.types import Command
from pydantic import BaseModel, ValidationError

from expedientes.agente.grafo import Contexto, Servicios, abrir_checkpointer, construir_grafo, reanudar
from expedientes.agente.modelos import Candidato, Decision, Propuesta, PropuestaLLM, Tramo
from expedientes.agente.puertos import ErrorLLM, PermisoDenegado
from expedientes.registro import RegistroPostgres

URL_TEST = os.environ.get(
    "DATABASE_URL_TEST",
    "postgresql://expedientes:expedientes@localhost:5433/expedientes_test",
)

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
SECRETOS = [TOKEN_OBO, TOKEN_AGENTE, NIF, FRAGMENTO, TEXTO]

EXPEDIENTES = [
    Candidato(
        id="EXP-001",
        numero_procedimiento="214/2026",
        titulo="Nordelia S.L. contra Talleres Arganda S.A.",
        nifs=[NIF, "A58818501"],
        grupo="grupo-mercantil",
        puntuacion=0.0,
    ),
    Candidato(
        id="EXP-002",
        numero_procedimiento="215/2026",
        titulo="Nordelia S.L. contra Hostelería Duero S.L.",
        nifs=[NIF],
        grupo="grupo-mercantil",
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

APROBAR = {"accion": "aprobar", "decidido_por": "oid-ana"}


class GestorFalso:
    """Gestor documental en memoria que anota cada llamada y el token con que se hizo."""

    def __init__(self, texto: str = TEXTO, denegar: frozenset[str] = frozenset(), sin_candidatos=False):
        self.texto = texto
        self.denegar = denegar
        self.sin_candidatos = sin_candidatos
        self.llamadas: list[tuple[str, str]] = []
        self.archivados: list[dict] = []

    async def leer_documento(self, documento_id, token):
        self.llamadas.append(("leer_documento", token))
        return {"documento_id": documento_id, "texto": self.texto, "numeros_procedimiento": [], "nifs": []}

    async def buscar_expedientes(self, documento_id, numero, nifs, consulta, token):
        self.llamadas.append(("buscar_expedientes", token))
        if self.sin_candidatos:
            return []
        return [
            EXPEDIENTES[0].model_copy(update={"puntuacion": 1.0}),
            EXPEDIENTES[1].model_copy(update={"puntuacion": 0.74}),
        ]

    async def describir_expedientes(self, ids, token):
        self.llamadas.append(("describir_expedientes", token))
        return [e for e in EXPEDIENTES if e.id in ids]

    async def archivar_documento(self, documento_id, expediente_id, tipo, token):
        self.llamadas.append(("archivar_documento", token))
        if token == TOKEN_AGENTE or expediente_id in self.denegar:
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


def nuevo_hilo() -> tuple[str, dict]:
    documento_id = str(uuid.uuid4())
    return documento_id, {"configurable": {"thread_id": documento_id}}


async def leer_hilo(pool, documento_id) -> dict | None:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT estado, expediente_propuesto, candidatos, grupos_decision FROM app.hilos "
            "WHERE documento_id = %s",
            (documento_id,),
        )
        return await cursor.fetchone()


async def leer_pasos(pool, documento_id) -> list[tuple[str, str]]:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT paso, actor FROM app.auditoria WHERE documento_id = %s ORDER BY id",
            (documento_id,),
        )
        return [(fila["paso"], fila["actor"]) for fila in await cursor.fetchall()]


def _en_bytes(fila: dict) -> bytes:
    partes = []
    for valor in fila.values():
        if isinstance(valor, bytes | memoryview):
            partes.append(bytes(valor))
        else:
            partes.append(json.dumps(valor, ensure_ascii=False, default=str).encode())
    return b"\x00".join(partes)


async def volcar(pool, consulta: str, documento_id: str) -> list[bytes]:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(consulta, (documento_id,))
        return [_en_bytes(fila) for fila in await cursor.fetchall()]


PASOS_AGENTE = [
    ("leido", "agente"),
    ("candidatos_buscados", "agente"),
    ("propuesta", "agente"),
    ("validado", "agente"),
    ("esperando_revision", "agente"),
]


@pytest.fixture
async def checkpointer():
    async with abrir_checkpointer(URL_TEST) as guardado:
        yield guardado


async def test_se_pausa_en_revision(pool, checkpointer):
    gestor = GestorFalso()
    proponedor = ProponedorFalso(PROPUESTA_BUENA)
    grafo = construir_grafo(servicios(pool, gestor, proponedor), checkpointer)
    documento_id, config = nuevo_hilo()

    resultado = await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    assert "__interrupt__" in resultado
    assert resultado["__interrupt__"][0].value == {"documento_id": documento_id}
    estado = await grafo.aget_state(config)
    assert estado.next == ("revision_humana",)

    propuesta = estado.values["propuesta"]
    assert propuesta.expediente_id == "EXP-001"
    assert propuesta.motivo == "Coinciden el número 214/2026 y el CIF [NIF]"
    assert [TEXTO[t.inicio : t.fin] for t in propuesta.citas] == [CITA]
    assert estado.values["validacion"].ok is True
    assert estado.values["validacion"].motivos == []
    assert [c.id for c in estado.values["candidatos"]] == ["EXP-001", "EXP-002"]

    hilo = await leer_hilo(pool, documento_id)
    assert hilo["estado"] == "pendiente_revision"
    assert hilo["expediente_propuesto"] == "EXP-001"
    assert hilo["candidatos"] == [
        {"id": "EXP-001", "grupo": "grupo-mercantil", "puntuacion": 1.0},
        {"id": "EXP-002", "grupo": "grupo-mercantil", "puntuacion": 0.74},
    ]
    assert hilo["grupos_decision"] == ["grupo-mercantil"]
    assert await leer_pasos(pool, documento_id) == PASOS_AGENTE

    # El agente solo usa su propio token y el modelo nunca ve un NIF.
    assert {token for _, token in gestor.llamadas} == {TOKEN_AGENTE}
    assert NIF not in proponedor.textos[0]
    assert all(c.nifs == [] for c in proponedor.candidatos[0])


async def test_reanuda_y_archiva_con_token_obo(pool, checkpointer):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    await grafo.ainvoke(Command(resume=APROBAR), config, context=Contexto(token_obo=TOKEN_OBO))

    assert gestor.archivados == [
        {"documento_id": documento_id, "expediente_id": "EXP-001", "tipo": "demanda", "token": TOKEN_OBO}
    ]
    estado = await grafo.aget_state(config)
    assert estado.next == ()
    assert estado.values["resultado"] == "archivado"
    assert estado.values["decision"].decidido_por == "oid-ana"
    assert (await leer_hilo(pool, documento_id))["estado"] == "archivado"
    assert await leer_pasos(pool, documento_id) == PASOS_AGENTE + [
        ("decision", "oid-ana"),
        ("archivado", "oid-ana"),
    ]


async def test_reanuda_en_otro_proceso(pool):
    documento_id, config = nuevo_hilo()
    async with abrir_checkpointer(URL_TEST) as primero:
        grafo = construir_grafo(servicios(pool, GestorFalso(), ProponedorFalso(PROPUESTA_BUENA)), primero)
        await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    gestor = GestorFalso()
    proponedor = ProponedorFalso(AssertionError("no se debe volver a proponer"))
    async with abrir_checkpointer(URL_TEST) as segundo:
        grafo = construir_grafo(servicios(pool, gestor, proponedor), segundo)
        await grafo.ainvoke(Command(resume=APROBAR), config, context=Contexto(token_obo=TOKEN_OBO))
        estado = await grafo.aget_state(config)

    assert estado.values["resultado"] == "archivado"
    assert [nombre for nombre, _ in gestor.llamadas] == ["archivar_documento"]
    assert gestor.archivados[0]["token"] == TOKEN_OBO
    assert proponedor.textos == []


async def test_token_no_se_persiste(pool, checkpointer, caplog):
    caplog.set_level(logging.DEBUG)
    grafo = construir_grafo(servicios(pool, GestorFalso(), ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())
    await grafo.ainvoke(Command(resume=APROBAR), config, context=Contexto(token_obo=TOKEN_OBO))

    filas_checkpoint = []
    for tabla in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        filas = await volcar(pool, f"SELECT * FROM {tabla} WHERE thread_id = %s", documento_id)
        assert filas, f"{tabla} no tiene filas de este hilo"
        filas_checkpoint += filas
    filas_app = await volcar(pool, "SELECT * FROM app.hilos WHERE documento_id = %s", documento_id)
    filas_app += await volcar(pool, "SELECT * FROM app.auditoria WHERE documento_id = %s", documento_id)

    for secreto in SECRETOS:
        assert not [f for f in filas_checkpoint if secreto.encode() in f], f"{secreto!r} en los checkpoints"
        assert not [f for f in filas_app if secreto.encode() in f], (
            f"{secreto!r} en app.hilos o app.auditoria"
        )
        assert secreto not in caplog.text


@pytest.mark.parametrize(
    ("sin_candidatos", "grupos_esperados"),
    [(True, ["g-x"]), (False, ["grupo-mercantil"])],
    ids=["sin_candidatos_conserva", "con_candidatos_sobrescribe"],
)
async def test_grupos_decision_de_la_api_sin_candidatos(pool, checkpointer, sin_candidatos, grupos_esperados):
    documento_id, config = nuevo_hilo()
    # La API crea el hilo al subir el documento con los grupos de quien lo sube.
    await RegistroPostgres(pool).actualizar_hilo(documento_id, estado="procesando", grupos_decision=["g-x"])
    sugerencia = PROPUESTA_BUENA.model_copy(update={"expediente_id": None})
    gestor = GestorFalso(sin_candidatos=sin_candidatos)
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(sugerencia)), checkpointer)

    resultado = await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    assert "__interrupt__" in resultado
    hilo = await leer_hilo(pool, documento_id)
    assert hilo["estado"] == "pendiente_revision"
    assert hilo["grupos_decision"] == grupos_esperados


async def test_rechazar_no_archiva(pool, checkpointer):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    rechazo = {"accion": "rechazar", "comentario": "No es de este expediente", "decidido_por": "oid-ana"}
    await grafo.ainvoke(Command(resume=rechazo), config, context=Contexto(token_obo=TOKEN_OBO))

    assert gestor.archivados == []
    assert "archivar_documento" not in [nombre for nombre, _ in gestor.llamadas]
    estado = await grafo.aget_state(config)
    assert estado.values["resultado"] == "rechazado"
    assert (await leer_hilo(pool, documento_id))["estado"] == "rechazado"
    assert await leer_pasos(pool, documento_id) == PASOS_AGENTE + [
        ("decision", "oid-ana"),
        ("rechazado", "oid-ana"),
    ]


async def test_error_llm_va_a_revision_sin_excepcion(pool, checkpointer):
    proponedor = ProponedorFalso(ErrorLLM("tiempo_agotado"))
    grafo = construir_grafo(servicios(pool, GestorFalso(), proponedor), checkpointer)
    documento_id, config = nuevo_hilo()

    resultado = await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    assert "__interrupt__" in resultado
    estado = await grafo.aget_state(config)
    assert estado.next == ("revision_humana",)
    assert estado.values["propuesta"] == Propuesta(
        expediente_id=None, tipo_documento=None, confianza=0, motivo="error_llm", citas=[]
    )
    assert estado.values["validacion"].ok is False
    assert estado.values["validacion"].motivos[0] == "error_llm"
    hilo = await leer_hilo(pool, documento_id)
    assert hilo["estado"] == "pendiente_revision"
    assert hilo["expediente_propuesto"] is None


async def test_expediente_inventado_va_a_revision(pool, checkpointer):
    inventada = PROPUESTA_BUENA.model_copy(update={"expediente_id": "EXP-999"})
    grafo = construir_grafo(servicios(pool, GestorFalso(), ProponedorFalso(inventada)), checkpointer)
    documento_id, config = nuevo_hilo()

    resultado = await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    assert "__interrupt__" in resultado
    validacion = (await grafo.aget_state(config)).values["validacion"]
    assert validacion.ok is False
    assert "expediente_fuera_de_candidatos" in validacion.motivos


async def test_cita_con_nif_enmascarado_se_localiza_en_el_original(pool, checkpointer):
    # El modelo ve «[NIF]» en lugar del CIF y lo cita tal cual: no es una cita inventada.
    con_mascara = PROPUESTA_BUENA.model_copy(update={"citas": ["con CIF [NIF], interpone demanda"]})
    grafo = construir_grafo(servicios(pool, GestorFalso(), ProponedorFalso(con_mascara)), checkpointer)
    documento_id, config = nuevo_hilo()

    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    estado = await grafo.aget_state(config)
    assert [TEXTO[t.inicio : t.fin] for t in estado.values["propuesta"].citas] == [
        f"con CIF {NIF}, interpone demanda"
    ]
    assert estado.values["validacion"].motivos == []


async def test_cita_inventada_se_marca_como_no_literal(pool, checkpointer):
    con_cita_falsa = PROPUESTA_BUENA.model_copy(
        update={"citas": [CITA, "frase que el documento no contiene"]}
    )
    grafo = construir_grafo(servicios(pool, GestorFalso(), ProponedorFalso(con_cita_falsa)), checkpointer)
    documento_id, config = nuevo_hilo()

    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    estado = await grafo.aget_state(config)
    assert [TEXTO[t.inicio : t.fin] for t in estado.values["propuesta"].citas] == [CITA]
    assert estado.values["validacion"].motivos == ["cita_no_literal"]


async def test_corregir_archiva_en_el_elegido(pool, checkpointer):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    correccion = {
        "accion": "corregir",
        "expediente_id": "EXP-002",
        "tipo_documento": "escrito",
        "decidido_por": "oid-ana",
    }
    await grafo.ainvoke(Command(resume=correccion), config, context=Contexto(token_obo=TOKEN_OBO))

    assert gestor.archivados == [
        {"documento_id": documento_id, "expediente_id": "EXP-002", "tipo": "escrito", "token": TOKEN_OBO}
    ]
    assert (await grafo.aget_state(config)).values["resultado"] == "archivado"


@pytest.mark.parametrize("contexto", [Contexto(), None], ids=["sin_token", "sin_contexto"])
async def test_reanudar_sin_token_falla(pool, checkpointer, contexto):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    with pytest.raises(RuntimeError, match="falta_token_obo"):
        await grafo.ainvoke(Command(resume=APROBAR), config, context=contexto)

    assert gestor.archivados == []
    assert "archivar_documento" not in [nombre for nombre, _ in gestor.llamadas]
    assert (await leer_hilo(pool, documento_id))["estado"] == "pendiente_revision"
    assert (await grafo.aget_state(config)).values.get("resultado") is None


def test_el_contexto_no_muestra_el_token():
    assert TOKEN_OBO not in repr(Contexto(token_obo=TOKEN_OBO))


async def test_decision_invalida_no_bloquea_el_hilo(pool, checkpointer):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    invalida = {"accion": "borrar", "decidido_por": "oid-ana"}
    with pytest.raises(ValidationError):
        await grafo.ainvoke(Command(resume=invalida), config, context=Contexto(token_obo=TOKEN_OBO))
    assert (await grafo.aget_state(config)).next == ("revision_humana",)

    await grafo.ainvoke(Command(resume=APROBAR), config, context=Contexto(token_obo=TOKEN_OBO))

    assert (await grafo.aget_state(config)).values["resultado"] == "archivado"
    assert len(gestor.archivados) == 1


async def test_nueva_decision_tras_un_fallo_sustituye_a_la_anterior(pool, checkpointer):
    gestor = GestorFalso(denegar=frozenset({"EXP-001"}))
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())

    with pytest.raises(PermisoDenegado):
        await reanudar(grafo, documento_id, APROBAR, TOKEN_OBO)
    rechazo = {"accion": "rechazar", "comentario": "Lo revisa otro equipo", "decidido_por": "oid-ana"}
    await reanudar(grafo, documento_id, rechazo, TOKEN_OBO)

    estado = await grafo.aget_state(config)
    assert estado.values["resultado"] == "rechazado"
    assert estado.values["decision"].accion == "rechazar"
    assert gestor.archivados == []
    assert (await leer_hilo(pool, documento_id))["estado"] == "rechazado"
    assert (await leer_pasos(pool, documento_id))[-2:] == [("decision", "oid-ana"), ("rechazado", "oid-ana")]


async def test_reanudar_un_hilo_cerrado_falla(pool, checkpointer):
    gestor = GestorFalso()
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    documento_id, config = nuevo_hilo()
    await grafo.ainvoke({"documento_id": documento_id}, config, context=Contexto())
    await reanudar(grafo, documento_id, APROBAR, TOKEN_OBO)

    with pytest.raises(RuntimeError, match="hilo_no_pendiente"):
        await reanudar(grafo, documento_id, APROBAR, TOKEN_OBO)
    assert len(gestor.archivados) == 1


class Ajeno(BaseModel):
    valor: int


async def test_checkpointer_solo_revive_los_tipos_del_estado(checkpointer):
    serde = checkpointer.serde
    propuesta = Propuesta(
        expediente_id="EXP-001", tipo_documento=None, confianza=0, motivo="m", citas=[Tramo(inicio=0, fin=3)]
    )
    decision = Decision(accion="aprobar", decidido_por="oid-ana")

    assert serde.loads_typed(serde.dumps_typed(propuesta)) == propuesta
    assert serde.loads_typed(serde.dumps_typed(decision)) == decision
    assert not isinstance(serde.loads_typed(serde.dumps_typed(Ajeno(valor=1))), Ajeno)

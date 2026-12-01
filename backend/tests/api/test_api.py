"""API: subida con OBO, bandeja por grupos, vista del documento y decisión con reserva atómica.

La identidad se sustituye con `dependency_overrides` (salvo en los tests del validador real),
el gestor documental es un falso en memoria, su `POST /bandeja` se simula con respx y el
grafo es el real, con servicios falsos y el checkpointer sobre la base de test.
"""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Annotated

import httpx
import pytest
import respx
from fastapi import Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from psycopg.types.json import Jsonb

from expedientes.agente.grafo import construir_grafo, preparar_checkpointer
from expedientes.agente.puertos import ErrorLLM
from expedientes.api import app as modulo_api
from expedientes.api.app import Recursos, _liberar, _reservar, crear_app, identidad_actual
from expedientes.identidad import AMBITO_API, ErrorToken, Identidad, ValidadorEntra, esquema_bearer
from expedientes.worker import procesar_siguiente
from tests.agente.falsos import (
    FRAGMENTO,
    GRUPO_MERCANTIL,
    NIF,
    PROPUESTA_BUENA,
    TEXTO,
    GestorFalso,
    ProponedorFalso,
    servicios,
)
from tests.identidad.claves_prueba import CLIENTE_API, TENANT, ClaveDePrueba, JWKSFalso, claims_entra

GESTOR_URL = "http://gestor.test"
GRUPO_LABORAL = "grupo-laboral"
PDF = b"%PDF-1.7\n" + b"0" * 64


def _identidad(
    oid: str, nombre: str, grupos: set[str], roles: set[str] = frozenset({"Abogado"})
) -> Identidad:
    return Identidad(
        oid=oid,
        nombre=nombre,
        tenant=TENANT,
        scopes=frozenset({AMBITO_API}),
        roles=frozenset(roles),
        grupos=frozenset(grupos),
        audiencia=CLIENTE_API,
        expira=1767225600,
    )


ANA = _identidad("oid-ana", "Ana Mercantil", {GRUPO_MERCANTIL, "grupo-comun"})
LUIS = _identidad("oid-luis", "Luis Laboral", {GRUPO_LABORAL})
BEA = _identidad("oid-bea", "Bea Becaria", {GRUPO_MERCANTIL}, roles=set())
SIN_EQUIPO = _identidad("oid-sin-equipo", "Sin Equipo", set())
IDENTIDADES = {"tok-ana": ANA, "tok-luis": LUIS, "tok-bea": BEA, "tok-sin-equipo": SIN_EQUIPO}
# Grupos con los que el gestor falso autoriza cada token OBO (los mismos del token de la persona).
PERSONAS = {f"obo-{token}": identidad.grupos for token, identidad in IDENTIDADES.items()}


def identidad_por_token(
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> Identidad:
    """Sustituye a la validación de Entra: cada token de prueba es una persona."""
    return IDENTIDADES[credenciales.credentials]


class ProveedorOboFalso:
    """Cambia el token del usuario por un OBO predecible y anota a quién se lo pidió."""

    def __init__(self) -> None:
        self.pedidos: list[str] = []
        self.fallar = False

    def token_obo(self, token_usuario: str) -> str:
        self.pedidos.append(token_usuario)
        if self.fallar:
            raise ErrorToken(f"Entra ID no ha devuelto un token: invalid_grant: AADSTS50013 {token_usuario}")
        return f"obo-{token_usuario}"


@dataclass
class Entorno:
    app: FastAPI
    cliente: httpx.AsyncClient
    pool: object
    grafo: object
    gestor: GestorFalso
    proponedor: ProponedorFalso
    tokens: ProveedorOboFalso
    bandeja: respx.Route

    async def pedir(self, metodo: str, ruta: str, token: str = "tok-ana", **kwargs) -> httpx.Response:
        return await self.cliente.request(
            metodo, ruta, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )

    async def subir(self, token: str = "tok-ana", contenido: bytes = PDF, nombre="escrito-01.pdf"):
        return await self.pedir(
            "POST", "/documentos", token, files={"archivo": (nombre, contenido, "application/pdf")}
        )

    async def subir_y_procesar(self, token: str = "tok-ana") -> str:
        """Sube un PDF y deja su hilo en revisión, como haría el worker."""
        respuesta = await self.subir(token)
        assert respuesta.status_code == 201, respuesta.text
        assert await procesar_siguiente(self.pool, self.grafo) is True
        return respuesta.json()["documento_id"]

    async def decidir(self, documento_id: str, cuerpo: dict, token: str = "tok-ana") -> httpx.Response:
        return await self.pedir("POST", f"/hilos/{documento_id}/decision", token, json=cuerpo)


def _respuesta_bandeja(peticion: httpx.Request) -> httpx.Response:
    return httpx.Response(201, json={"documento_id": str(uuid.uuid4())})


async def _crear_entorno(pool, gestor: GestorFalso, proponedor: ProponedorFalso, ruta: respx.Route):
    checkpointer = await preparar_checkpointer(pool)
    grafo = construir_grafo(servicios(pool, gestor, proponedor), checkpointer)
    tokens = ProveedorOboFalso()
    http = httpx.AsyncClient()
    recursos = Recursos(
        pool=pool,
        grafo=grafo,
        gestor=gestor,
        tokens=tokens,
        http=http,
        url_bandeja=f"{GESTOR_URL}/bandeja",
    )
    app = crear_app(recursos=recursos)
    app.dependency_overrides[identidad_actual] = identidad_por_token
    cliente = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test")
    return Entorno(app, cliente, pool, grafo, gestor, proponedor, tokens, ruta), http


@pytest.fixture
async def gestor_http():
    with respx.mock(base_url=GESTOR_URL, assert_all_called=False) as simulado:
        yield simulado


@pytest.fixture
async def entorno(pool, gestor_http):
    ruta = gestor_http.post("/bandeja").mock(side_effect=_respuesta_bandeja)
    gestor = GestorFalso(personas=PERSONAS)
    entorno, http = await _crear_entorno(pool, gestor, ProponedorFalso(PROPUESTA_BUENA), ruta)
    async with entorno.cliente, http:
        yield entorno


async def _fila(pool, consulta: str, *parametros) -> dict | None:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(consulta, parametros)
        return await cursor.fetchone()


async def _filas(pool, consulta: str, *parametros) -> list[dict]:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(consulta, parametros)
        return await cursor.fetchall()


async def _estado_hilo(pool, documento_id: str) -> str:
    return (await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", documento_id))["estado"]


# --- /yo y autenticación ----------------------------------------------------------


async def test_yo_no_devuelve_token(entorno):
    respuesta = await entorno.pedir("GET", "/yo")

    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "oid": "oid-ana",
        "nombre": "Ana Mercantil",
        "roles": ["Abogado"],
        "grupos": ["grupo-comun", GRUPO_MERCANTIL],
        "scopes": [AMBITO_API],
        "aud": CLIENTE_API,
        "exp": 1767225600,
    }
    assert "tok-ana" not in respuesta.text


@pytest.fixture
async def entorno_con_validador(pool):
    """La API con el validador real de Entra y una clave de prueba: sin sustituir la identidad."""
    clave = ClaveDePrueba()
    gestor = GestorFalso()
    checkpointer = await preparar_checkpointer(pool)
    grafo = construir_grafo(servicios(pool, gestor, ProponedorFalso(PROPUESTA_BUENA)), checkpointer)
    async with httpx.AsyncClient() as http:
        recursos = Recursos(pool, grafo, gestor, ProveedorOboFalso(), http, f"{GESTOR_URL}/bandeja")
        validador = ValidadorEntra(TENANT, CLIENTE_API, jwks=JWKSFalso(clave))
        app = crear_app(recursos=recursos, validador=validador)
        transporte = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://api.test") as cliente:
            yield cliente, clave


async def test_token_firmado_de_entra_llega_a_yo(entorno_con_validador):
    cliente, clave = entorno_con_validador
    token = clave.firmar(claims_entra(roles=["Abogado"], grupos=[GRUPO_MERCANTIL]))

    respuesta = await cliente.get("/yo", headers={"Authorization": f"Bearer {token}"})

    assert respuesta.status_code == 200
    assert respuesta.json()["roles"] == ["Abogado"]
    assert respuesta.json()["aud"] == CLIENTE_API
    assert token not in respuesta.text


@pytest.mark.parametrize(
    ("cabeceras", "codigo", "detalle"),
    [
        ({}, 401, "Falta el token de acceso"),
        ({"Authorization": "Bearer no-es-un-jwt"}, 401, "Token de acceso no válido"),
    ],
    ids=["sin_token", "token_no_valido"],
)
async def test_sin_token_valido_401(entorno_con_validador, cabeceras, codigo, detalle):
    cliente, _ = entorno_con_validador

    respuesta = await cliente.get("/pendientes", headers=cabeceras)

    assert respuesta.status_code == codigo
    assert respuesta.json() == {"detail": detalle}


async def test_token_sin_ambito_403(entorno_con_validador):
    cliente, clave = entorno_con_validador
    token = clave.firmar(claims_entra(scp="Otro.Ambito", roles=["Abogado"]))

    respuesta = await cliente.get("/yo", headers={"Authorization": f"Bearer {token}"})

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": f"Falta el ámbito {AMBITO_API}"}


async def test_salud(entorno):
    respuesta = await entorno.cliente.get("/salud")

    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok"}


# --- Subida ------------------------------------------------------------------------


async def test_subir_crea_hilo_y_trabajo(entorno):
    respuesta = await entorno.subir()

    assert respuesta.status_code == 201
    documento_id = respuesta.json()["documento_id"]
    assert respuesta.json() == {"documento_id": documento_id}

    # El PDF va al gestor con el OBO de quien sube, nunca con su token.
    peticion = entorno.bandeja.calls.last.request
    assert peticion.headers["Authorization"] == "Bearer obo-tok-ana"
    assert entorno.tokens.pedidos == ["tok-ana"]
    cuerpo = peticion.content
    assert b'name="archivo"; filename="escrito-01.pdf"' in cuerpo
    assert PDF in cuerpo

    hilo = await _fila(entorno.pool, "SELECT * FROM app.hilos WHERE documento_id = %s", documento_id)
    assert hilo["estado"] == "procesando"
    assert hilo["nombre_archivo"] == "escrito-01.pdf"
    assert hilo["subido_por"] == "oid-ana"
    assert hilo["grupos_decision"] == ["grupo-comun", GRUPO_MERCANTIL]
    trabajos = await _filas(
        entorno.pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", documento_id
    )
    assert trabajos == [{"estado": "pendiente"}]
    auditoria = await _filas(
        entorno.pool, "SELECT paso, actor FROM app.auditoria WHERE documento_id = %s", documento_id
    )
    assert auditoria == [{"paso": "subido", "actor": "oid-ana"}]


async def test_subir_no_pdf_422(entorno):
    entorno.bandeja.mock(
        side_effect=None, return_value=httpx.Response(422, json={"detail": "El archivo no es un PDF"})
    )

    respuesta = await entorno.subir(contenido=b"esto no es un pdf", nombre="nota.txt")

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "El archivo no es un PDF"}
    assert await _filas(entorno.pool, "SELECT * FROM app.hilos") == []
    assert await _filas(entorno.pool, "SELECT * FROM app.trabajos") == []


async def test_subir_sin_grupos_403(entorno):
    respuesta = await entorno.subir("tok-sin-equipo")

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Tu usuario no pertenece a ningún equipo"}
    assert not entorno.bandeja.called
    assert await _filas(entorno.pool, "SELECT * FROM app.hilos") == []


async def test_subir_sin_rol_abogado_403(entorno):
    respuesta = await entorno.subir("tok-bea")

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Hace falta el rol Abogado"}
    assert not entorno.bandeja.called


async def test_subir_demasiado_grande_422(entorno):
    respuesta = await entorno.subir(contenido=b"%PDF-" + b"0" * (10 * 1024 * 1024))

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "El archivo supera el máximo de 10 MB"}
    assert not entorno.bandeja.called


async def test_subir_con_gestor_caido_502_sin_crear_hilo(entorno):
    entorno.bandeja.mock(side_effect=httpx.ConnectError("sin conexión"))

    respuesta = await entorno.subir()

    assert respuesta.status_code == 502
    assert respuesta.json() == {"detail": "El gestor documental no está disponible"}
    assert await _filas(entorno.pool, "SELECT * FROM app.hilos") == []


async def test_subir_sin_obo_502_sin_detalles_de_entra(entorno):
    entorno.tokens.fallar = True

    respuesta = await entorno.subir()

    assert respuesta.status_code == 502
    assert respuesta.json() == {"detail": "No se ha podido obtener el permiso para el gestor documental"}
    assert "AADSTS" not in respuesta.text
    assert not entorno.bandeja.called


# --- Vista del documento --------------------------------------------------------------


async def test_documento_procesando_sin_propuesta(entorno):
    documento_id = (await entorno.subir()).json()["documento_id"]

    respuesta = await entorno.pedir("GET", f"/documentos/{documento_id}")

    assert respuesta.status_code == 200
    vista = respuesta.json()
    assert vista["documento_id"] == documento_id
    assert vista["nombre_archivo"] == "escrito-01.pdf"
    assert vista["estado"] == "procesando"
    assert vista["propuesta"] is None
    assert vista["validacion"] is None
    assert vista["candidatos"] == []
    assert vista["puede_decidir"] is False
    assert [(e["paso"], e["actor"]) for e in vista["linea_tiempo"]] == [("subido", "oid-ana")]


async def test_documento_en_revision(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.pedir("GET", f"/documentos/{documento_id}")

    assert respuesta.status_code == 200
    vista = respuesta.json()
    assert vista["estado"] == "pendiente_revision"
    assert vista["texto"] == TEXTO
    assert vista["propuesta"]["expediente_id"] == "EXP-001"
    assert vista["propuesta"]["tipo_documento"] == "demanda"
    [cita] = vista["propuesta"]["citas"]
    assert TEXTO[cita["inicio"] : cita["fin"]] == "Procedimiento ordinario 214/2026"
    assert vista["validacion"] == {"ok": True, "motivos": []}
    assert vista["candidatos"] == [
        {
            "id": "EXP-001",
            "numero_procedimiento": "214/2026",
            "titulo": "Nordelia S.L. contra Talleres Arganda S.A.",
            "grupo": GRUPO_MERCANTIL,
            "puntuacion": 1.0,
        },
        {
            "id": "EXP-002",
            "numero_procedimiento": "215/2026",
            "titulo": "Nordelia S.L. contra Hostelería Duero S.L.",
            "grupo": GRUPO_MERCANTIL,
            "puntuacion": 0.74,
        },
    ]
    assert vista["puede_decidir"] is True
    assert [e["paso"] for e in vista["linea_tiempo"]] == [
        "subido",
        "leido",
        "candidatos_buscados",
        "propuesta",
        "validado",
        "esperando_revision",
    ]
    assert all(isinstance(e["cuando"], str) and isinstance(e["detalle"], dict) for e in vista["linea_tiempo"])
    # El gestor se consulta con el OBO de quien mira, no con el del agente.
    assert ("leer_documento", "obo-tok-ana") in entorno.gestor.llamadas
    assert ("describir_expedientes", "obo-tok-ana") in entorno.gestor.llamadas


async def test_documento_ajeno_404(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.pedir("GET", f"/documentos/{documento_id}", "tok-luis")

    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "Documento no encontrado"}


@pytest.mark.parametrize("documento_id", [str(uuid.uuid4()), "no-es-un-uuid"], ids=["inexistente", "id_raro"])
async def test_documento_inexistente_404(entorno, documento_id):
    respuesta = await entorno.pedir("GET", f"/documentos/{documento_id}")

    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "Documento no encontrado"}


async def test_documento_sin_rol_abogado_no_puede_decidir(entorno):
    documento_id = await entorno.subir_y_procesar()

    vista = (await entorno.pedir("GET", f"/documentos/{documento_id}", "tok-bea")).json()

    assert vista["estado"] == "pendiente_revision"
    assert vista["puede_decidir"] is False


async def test_documento_con_gestor_caido_se_ve_sin_texto(entorno):
    documento_id = await entorno.subir_y_procesar()
    entorno.gestor.fallar = frozenset({"leer_documento", "describir_expedientes"})

    propia = await entorno.pedir("GET", f"/documentos/{documento_id}")
    ajena = await entorno.pedir("GET", f"/documentos/{documento_id}", "tok-luis")

    assert propia.status_code == 200
    assert propia.json()["texto"] is None
    assert propia.json()["propuesta"]["expediente_id"] == "EXP-001"
    # Sin el gestor, la API no enseña el documento a quien no comparte grupo con el hilo.
    assert ajena.status_code == 404


async def test_documento_decidiendo_se_ve_pendiente_sin_poder_decidir(entorno):
    documento_id = await entorno.subir_y_procesar()
    async with entorno.pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.hilos SET estado = 'decidiendo' WHERE documento_id = %s", (documento_id,)
        )

    vista = (await entorno.pedir("GET", f"/documentos/{documento_id}")).json()
    pendientes = (await entorno.pedir("GET", "/pendientes")).json()

    assert vista["estado"] == "pendiente_revision"
    assert vista["puede_decidir"] is False
    assert pendientes == []


async def _dejar_decidiendo(pool, documento_id: str, hace: str) -> None:
    """Simula una API que murió a mitad de decidir: el hilo se quedó reservado hace `hace`."""
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.hilos SET estado = 'decidiendo', actualizado = now() - %s::interval "
            "WHERE documento_id = %s",
            (hace, documento_id),
        )


async def test_reserva_caducada_vuelve_a_poder_decidirse(entorno):
    documento_id = await entorno.subir_y_procesar()
    await _dejar_decidiendo(entorno.pool, documento_id, "10 minutes")

    [pendiente] = (await entorno.pedir("GET", "/pendientes")).json()
    vista = (await entorno.pedir("GET", f"/documentos/{documento_id}")).json()
    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert pendiente["documento_id"] == documento_id
    assert pendiente["estado"] == "pendiente_revision"
    assert vista["estado"] == "pendiente_revision"
    assert vista["puede_decidir"] is True
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["estado"] == "archivado"


async def test_reserva_reciente_sigue_bloqueada(entorno):
    documento_id = await entorno.subir_y_procesar()
    await _dejar_decidiendo(entorno.pool, documento_id, "1 minute")

    pendientes = (await entorno.pedir("GET", "/pendientes")).json()
    vista = (await entorno.pedir("GET", f"/documentos/{documento_id}")).json()
    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert pendientes == []
    assert vista["puede_decidir"] is False
    assert respuesta.status_code == 409
    assert entorno.gestor.archivados == []
    assert await _estado_hilo(entorno.pool, documento_id) == "decidiendo"


async def test_liberar_una_reserva_abandonada_no_suelta_la_nueva(entorno):
    # La petición que reservó hace 10 minutos acaba tarde, cuando otra ya ha tomado el relevo.
    documento_id = await entorno.subir_y_procesar()
    await _dejar_decidiendo(entorno.pool, documento_id, "10 minutes")
    abandonada = await _fila(
        entorno.pool, "SELECT actualizado FROM app.hilos WHERE documento_id = %s", documento_id
    )
    nueva = await _reservar(entorno.pool, documento_id)
    assert nueva is not None

    await _liberar(entorno.pool, documento_id, abandonada["actualizado"])
    assert await _estado_hilo(entorno.pool, documento_id) == "decidiendo"

    await _liberar(entorno.pool, documento_id, nueva["actualizado"])
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


# --- Bandeja de pendientes ---------------------------------------------------------------


async def test_pendientes_solo_de_mis_grupos(entorno):
    documento_id = await entorno.subir_y_procesar()

    de_ana = await entorno.pedir("GET", "/pendientes")
    de_luis = await entorno.pedir("GET", "/pendientes", "tok-luis")

    assert de_ana.status_code == 200
    [pendiente] = de_ana.json()
    assert pendiente["documento_id"] == documento_id
    assert pendiente["nombre_archivo"] == "escrito-01.pdf"
    assert pendiente["estado"] == "pendiente_revision"
    assert pendiente["expediente_propuesto"] == "EXP-001"
    assert isinstance(pendiente["actualizado"], str)
    assert de_luis.status_code == 200
    assert de_luis.json() == []


async def test_pendientes_sin_candidatos_los_ve_quien_subio(pool, gestor_http):
    ruta = gestor_http.post("/bandeja").mock(side_effect=_respuesta_bandeja)
    gestor = GestorFalso(personas=PERSONAS, sin_candidatos=True)
    sin_expediente = PROPUESTA_BUENA.model_copy(update={"expediente_id": None})
    entorno, http = await _crear_entorno(pool, gestor, ProponedorFalso(sin_expediente), ruta)
    async with entorno.cliente, http:
        documento_id = await entorno.subir_y_procesar()

        [pendiente] = (await entorno.pedir("GET", "/pendientes")).json()
        vista = (await entorno.pedir("GET", f"/documentos/{documento_id}")).json()
        rechazo = await entorno.decidir(documento_id, {"accion": "rechazar", "comentario": "No es nuestro"})

    assert pendiente["documento_id"] == documento_id
    assert vista["candidatos"] == []
    assert vista["puede_decidir"] is True
    assert rechazo.status_code == 200
    assert rechazo.json()["estado"] == "rechazado"


# --- Decisión --------------------------------------------------------------------------


async def test_decision_reanuda_y_archiva(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert respuesta.status_code == 200, respuesta.text
    vista = respuesta.json()
    assert vista["documento_id"] == documento_id
    assert vista["estado"] == "archivado"
    assert vista["puede_decidir"] is False
    assert [(e["paso"], e["actor"]) for e in vista["linea_tiempo"]][-2:] == [
        ("decision", "oid-ana"),
        ("archivado", "oid-ana"),
    ]
    assert entorno.gestor.archivados == [
        {"documento_id": documento_id, "expediente_id": "EXP-001", "tipo": "demanda", "token": "obo-tok-ana"}
    ]
    assert await _estado_hilo(entorno.pool, documento_id) == "archivado"
    estado = await entorno.grafo.aget_state({"configurable": {"thread_id": documento_id}})
    assert estado.values["decision"].decidido_por == "oid-ana"


async def test_corregir_archiva_en_el_elegido(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.decidir(
        documento_id, {"accion": "corregir", "expediente_id": "EXP-002", "tipo_documento": "escrito"}
    )

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["estado"] == "archivado"
    assert entorno.gestor.archivados[0]["expediente_id"] == "EXP-002"
    assert entorno.gestor.archivados[0]["tipo"] == "escrito"


async def test_rechazar_no_archiva(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.decidir(documento_id, {"accion": "rechazar", "comentario": "Duplicado"})

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["estado"] == "rechazado"
    assert entorno.gestor.archivados == []
    assert await _estado_hilo(entorno.pool, documento_id) == "rechazado"


async def test_doble_decision_409(entorno):
    documento_id = await entorno.subir_y_procesar()

    primera = await entorno.decidir(documento_id, {"accion": "aprobar"})
    segunda = await entorno.decidir(documento_id, {"accion": "rechazar", "comentario": "Tarde"})

    assert primera.status_code == 200
    assert segunda.status_code == 409
    assert segunda.json() == {"detail": "El documento ya no está pendiente"}
    assert len(entorno.gestor.archivados) == 1
    assert await _estado_hilo(entorno.pool, documento_id) == "archivado"


async def test_decisiones_simultaneas_solo_gana_una(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuestas = await asyncio.gather(
        entorno.decidir(documento_id, {"accion": "aprobar"}),
        entorno.decidir(documento_id, {"accion": "corregir", "expediente_id": "EXP-002"}),
    )

    assert sorted(r.status_code for r in respuestas) == [200, 409]
    assert len(entorno.gestor.archivados) == 1


async def _actualizado(pool, documento_id: str):
    return (await _fila(pool, "SELECT actualizado FROM app.hilos WHERE documento_id = %s", documento_id))[
        "actualizado"
    ]


async def _anadir_candidato_laboral(pool, documento_id: str) -> None:
    """Añade al hilo un candidato del grupo laboral: así Luis comparte grupo con el documento."""
    candidato = {"id": "EXP-005", "grupo": GRUPO_LABORAL, "puntuacion": 0.3}
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.hilos SET candidatos = candidatos || %s WHERE documento_id = %s",
            (Jsonb([candidato]), documento_id),
        )


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"accion": "aprobar"},
        {"accion": "corregir", "expediente_id": "EXP-002"},
        {"accion": "rechazar", "comentario": "No es nuestro"},
    ],
    ids=["aprobar", "corregir", "rechazar"],
)
async def test_decision_sin_grupo_comun_404_sin_tocar_el_hilo(entorno, cuerpo):
    documento_id = await entorno.subir_y_procesar()
    antes = await _actualizado(entorno.pool, documento_id)

    respuesta = await entorno.decidir(documento_id, cuerpo, "tok-luis")

    # Lo mismo que al pedir el documento: no se revela que existe.
    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "Documento no encontrado"}
    # Ni se reserva ni se pide el OBO de Luis.
    assert await _actualizado(entorno.pool, documento_id) == antes
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"
    assert entorno.tokens.pedidos == ["tok-ana"]
    assert entorno.gestor.archivados == []


async def test_decision_en_expediente_de_otro_grupo_403_sin_reservar(entorno):
    documento_id = await entorno.subir_y_procesar()
    await _anadir_candidato_laboral(entorno.pool, documento_id)
    antes = await _actualizado(entorno.pool, documento_id)

    # Luis comparte grupo con el documento, pero el expediente propuesto es mercantil.
    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"}, "tok-luis")

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "El expediente no es de tus grupos"}
    assert entorno.gestor.archivados == []
    assert await _actualizado(entorno.pool, documento_id) == antes
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"
    assert entorno.tokens.pedidos == ["tok-ana"]


async def _subir_en_estado(entorno, estado: str) -> str:
    """Documento de Ana en `estado`: sin procesar, o procesado y luego llevado a ese estado."""
    if estado == "procesando":
        respuesta = await entorno.subir()
        assert respuesta.status_code == 201, respuesta.text
        return respuesta.json()["documento_id"]
    documento_id = await entorno.subir_y_procesar()
    async with entorno.pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.hilos SET estado = %s WHERE documento_id = %s", (estado, documento_id)
        )
    return documento_id


@pytest.mark.parametrize(
    ("estado", "cuerpo"),
    [
        ("procesando", {"accion": "aprobar"}),
        ("procesando", {"accion": "corregir", "expediente_id": "EXP-002"}),
        ("error", {"accion": "corregir", "expediente_id": "EXP-999"}),
        ("rechazado", {"accion": "aprobar"}),
    ],
    ids=["procesando_aprobar", "procesando_corregir", "error_fuera_de_candidatos", "rechazado_aprobar"],
)
async def test_decision_de_un_hilo_no_decidible_409_sin_tocarlo(entorno, estado, cuerpo):
    documento_id = await _subir_en_estado(entorno, estado)
    antes = await _actualizado(entorno.pool, documento_id)

    respuesta = await entorno.decidir(documento_id, cuerpo)

    # Ni el 422 de «sin propuesta» ni el 403 de permisos: el documento ya no se puede decidir.
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detail": "El documento ya no está pendiente"}
    assert await _actualizado(entorno.pool, documento_id) == antes
    assert await _estado_hilo(entorno.pool, documento_id) == estado
    assert entorno.gestor.archivados == []


async def test_decision_fuera_de_candidatos_403_sin_reservar(entorno):
    documento_id = await entorno.subir_y_procesar()
    antes = await _actualizado(entorno.pool, documento_id)

    respuesta = await entorno.decidir(documento_id, {"accion": "corregir", "expediente_id": "EXP-999"})

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "El expediente no está entre los candidatos"}
    assert await _actualizado(entorno.pool, documento_id) == antes
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


async def test_permisos_se_repiten_sobre_el_hilo_reservado(entorno, monkeypatch):
    # El hilo cambia entre la comprobación y la reserva: cuenta lo que hay al reservarlo.
    documento_id = await entorno.subir_y_procesar()
    reservar = modulo_api._reservar

    async def reservar_tras_un_cambio(pool, identificador):
        async with pool.connection() as conexion:
            await conexion.execute(
                "UPDATE app.hilos SET candidatos = '[]' WHERE documento_id = %s", (identificador,)
            )
        return await reservar(pool, identificador)

    monkeypatch.setattr(modulo_api, "_reservar", reservar_tras_un_cambio)

    respuesta = await entorno.decidir(documento_id, {"accion": "corregir", "expediente_id": "EXP-002"})

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "El expediente no está entre los candidatos"}
    assert entorno.gestor.archivados == []
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


async def test_decision_sin_rol_abogado_403(entorno):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"}, "tok-bea")

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Hace falta el rol Abogado"}
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


async def test_aprobar_sin_propuesta_422(pool, gestor_http):
    ruta = gestor_http.post("/bandeja").mock(side_effect=_respuesta_bandeja)
    gestor = GestorFalso(personas=PERSONAS)
    entorno, http = await _crear_entorno(pool, gestor, ProponedorFalso(ErrorLLM("tiempo_agotado")), ruta)
    async with entorno.cliente, http:
        documento_id = await entorno.subir_y_procesar()

        respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": "No hay expediente propuesto: usa Corregir"}
    assert await _estado_hilo(pool, documento_id) == "pendiente_revision"
    assert gestor.archivados == []


@pytest.mark.parametrize(
    ("cuerpo", "detalle"),
    [
        ({"accion": "corregir"}, "Falta el expediente para corregir"),
        ({"accion": "rechazar"}, "El comentario es obligatorio para rechazar"),
        ({"accion": "rechazar", "comentario": "   "}, "El comentario es obligatorio para rechazar"),
        ({"accion": "borrar"}, "La petición no es válida (accion)"),
        ({"accion": "rechazar", "comentario": "x" * 501}, "La petición no es válida (comentario)"),
        ({"accion": "aprobar", "tipo_documento": "poema"}, "La petición no es válida (tipo_documento)"),
        ({"accion": "aprobar", "decidido_por": "oid-otro"}, "La petición no es válida (decidido_por)"),
    ],
    ids=[
        "corregir_sin_expediente",
        "rechazar_sin_comentario",
        "rechazar_comentario_vacio",
        "accion_desconocida",
        "comentario_largo",
        "tipo_desconocido",
        "decidido_por_no_se_admite",
    ],
)
async def test_cuerpo_de_decision_no_valido_422(entorno, cuerpo, detalle):
    documento_id = await entorno.subir_y_procesar()

    respuesta = await entorno.decidir(documento_id, cuerpo)

    assert respuesta.status_code == 422
    assert respuesta.json() == {"detail": detalle}
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


async def test_error_al_reanudar_vuelve_a_pendiente(entorno):
    documento_id = await entorno.subir_y_procesar()
    entorno.gestor.denegar = frozenset({"EXP-001"})

    denegada = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert denegada.status_code == 403
    assert denegada.json() == {"detail": "El gestor documental ha denegado el archivo"}
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"

    # Otra decisión posterior sí cuenta: la reserva se liberó y el grafo admite reanudar.
    corregida = await entorno.decidir(documento_id, {"accion": "corregir", "expediente_id": "EXP-002"})
    assert corregida.status_code == 200, corregida.text
    assert corregida.json()["estado"] == "archivado"
    assert entorno.gestor.archivados[0]["expediente_id"] == "EXP-002"


async def test_gestor_caido_al_reanudar_502_y_vuelve_a_pendiente(entorno):
    documento_id = await entorno.subir_y_procesar()
    entorno.gestor.fallar = frozenset({"archivar_documento"})

    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert respuesta.status_code == 502
    assert respuesta.json() == {"detail": "El gestor documental no está disponible"}
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"


async def test_sin_obo_al_decidir_502_y_vuelve_a_pendiente(entorno):
    documento_id = await entorno.subir_y_procesar()
    entorno.tokens.fallar = True

    respuesta = await entorno.decidir(documento_id, {"accion": "aprobar"})

    assert respuesta.status_code == 502
    assert respuesta.json() == {"detail": "No se ha podido obtener el permiso para el gestor documental"}
    assert "AADSTS" not in respuesta.text
    assert await _estado_hilo(entorno.pool, documento_id) == "pendiente_revision"
    assert entorno.gestor.archivados == []


async def test_decision_de_documento_inexistente_404(entorno):
    respuesta = await entorno.decidir(str(uuid.uuid4()), {"accion": "aprobar"})

    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "Documento no encontrado"}


# --- Errores en español y logs ------------------------------------------------------------


async def test_ruta_desconocida_en_espanol(entorno):
    respuesta = await entorno.pedir("GET", "/no-existe")

    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "No encontrado"}


async def test_logs_y_checkpoints_sin_tokens_ni_texto(entorno, caplog):
    caplog.set_level(logging.DEBUG)
    documento_id = await entorno.subir_y_procesar()
    await entorno.pedir("GET", f"/documentos/{documento_id}")
    await entorno.decidir(documento_id, {"accion": "aprobar"})

    checkpoints = []
    for tabla in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        for fila in await _filas(entorno.pool, f"SELECT * FROM {tabla} WHERE thread_id = %s", documento_id):
            checkpoints.append(json.dumps(fila, default=lambda v: bytes(v).hex() if v else None))
    volcado = "\n".join(checkpoints)

    for secreto in ("tok-ana", "obo-tok-ana", NIF, FRAGMENTO):
        assert secreto not in caplog.text, f"{secreto!r} en los logs"
        assert secreto.encode().hex() not in volcado and secreto not in volcado, f"{secreto!r} en checkpoints"

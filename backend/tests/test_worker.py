"""Worker: toma trabajos de la cola en Postgres y ejecuta el grafo hasta la pausa humana."""

import asyncio
import logging
import os
import uuid

import pytest

from expedientes.agente.grafo import construir_grafo, preparar_checkpointer, reanudar
from expedientes.agente.modelos import Decision
from expedientes.agente.puertos import PermisoDenegado
from expedientes.db import aplicar_esquema, crear_pool_checkpointer
from expedientes.worker import bucle_de_trabajo, procesar_siguiente, recuperar_trabajos_en_curso
from tests.agente.falsos import (
    FRAGMENTO,
    NIF,
    PROPUESTA_BUENA,
    TEXTO,
    GestorFalso,
    ProponedorFalso,
    servicios,
)

URL_TEST = os.environ.get(
    "DATABASE_URL_TEST",
    "postgresql://expedientes:expedientes@localhost:5433/expedientes_test",
)


async def _encolar(pool, estado_hilo: str = "procesando") -> str:
    documento_id = str(uuid.uuid4())
    async with pool.connection() as conexion:
        await conexion.execute(
            "INSERT INTO app.hilos (documento_id, nombre_archivo, subido_por, estado, grupos_decision) "
            "VALUES (%s, 'escrito-01.pdf', 'oid-ana', %s, %s)",
            (documento_id, estado_hilo, ["grupo-mercantil"]),
        )
        await conexion.execute("INSERT INTO app.trabajos (documento_id) VALUES (%s)", (documento_id,))
    return documento_id


async def _fila(pool, consulta: str, *parametros) -> dict | None:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(consulta, parametros)
        return await cursor.fetchone()


async def _pasos_auditados(pool, documento_id: str) -> list[str]:
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT paso FROM app.auditoria WHERE documento_id = %s ORDER BY id", (documento_id,)
        )
        return [fila["paso"] for fila in await cursor.fetchall()]


async def _devolver_a_la_cola(pool, documento_id: str) -> None:
    """Simula un worker que se cayó antes de marcar el trabajo como hecho."""
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.trabajos SET estado = 'pendiente' WHERE documento_id = %s", (documento_id,)
        )


@pytest.fixture
async def grafo_con(pool):
    checkpointer = await preparar_checkpointer(pool)

    def construir(gestor: GestorFalso | None = None, proponedor: ProponedorFalso | None = None):
        return construir_grafo(
            servicios(pool, gestor or GestorFalso(), proponedor or ProponedorFalso(PROPUESTA_BUENA)),
            checkpointer,
        )

    return construir


async def test_worker_procesa_hasta_pausa(pool, grafo_con):
    grafo = grafo_con()
    documento_id = await _encolar(pool)

    assert await procesar_siguiente(pool, grafo) is True

    trabajo = await _fila(
        pool, "SELECT estado, intentos, error FROM app.trabajos WHERE documento_id = %s", documento_id
    )
    assert trabajo == {"estado": "hecho", "intentos": 1, "error": None}
    hilo = await _fila(
        pool, "SELECT estado, expediente_propuesto FROM app.hilos WHERE documento_id = %s", documento_id
    )
    assert hilo == {"estado": "pendiente_revision", "expediente_propuesto": "EXP-001"}
    estado = await grafo.aget_state({"configurable": {"thread_id": documento_id}})
    assert estado.next == ("revision_humana",)
    # Sin más trabajos en la cola, no hace nada.
    assert await procesar_siguiente(pool, grafo) is False


async def test_worker_toma_los_trabajos_en_orden(pool, grafo_con):
    grafo = grafo_con()
    primero = await _encolar(pool)
    segundo = await _encolar(pool)

    await procesar_siguiente(pool, grafo)

    estados = {
        documento_id: (
            await _fila(pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", documento_id)
        )["estado"]
        for documento_id in (primero, segundo)
    }
    assert estados == {primero: "hecho", segundo: "pendiente"}


async def test_worker_no_toma_trabajos_en_curso(pool, grafo_con):
    documento_id = await _encolar(pool)
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.trabajos SET estado = 'en_curso' WHERE documento_id = %s", (documento_id,)
        )

    assert await procesar_siguiente(pool, grafo_con()) is False


async def test_worker_error_marca_trabajo_e_hilo(pool, grafo_con, caplog):
    caplog.set_level(logging.DEBUG)
    grafo = grafo_con(gestor=GestorFalso(fallar=frozenset({"leer_documento"})))
    documento_id = await _encolar(pool)

    assert await procesar_siguiente(pool, grafo) is True

    trabajo = await _fila(
        pool, "SELECT estado, error FROM app.trabajos WHERE documento_id = %s", documento_id
    )
    assert trabajo["estado"] == "error"
    assert trabajo["error"] == "ErrorGestor: leer_documento: fallo de conexión (ConnectError)"
    hilo = await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", documento_id)
    assert hilo["estado"] == "error"
    auditoria = await _fila(
        pool,
        "SELECT paso, actor, detalle FROM app.auditoria WHERE documento_id = %s ORDER BY id DESC LIMIT 1",
        documento_id,
    )
    assert auditoria == {"paso": "error", "actor": "agente", "detalle": {"error": "ErrorGestor"}}
    for secreto in (NIF, FRAGMENTO, TEXTO):
        assert secreto not in caplog.text
    # El fallo de un documento no para la cola.
    assert await procesar_siguiente(pool, grafo) is False


async def test_pool_del_checkpointer_aplica_el_esquema():
    # Con `prepare_threshold=0` las sentencias se preparan, y un fichero con varias no se puede.
    pool = await crear_pool_checkpointer(URL_TEST)
    try:
        await aplicar_esquema(pool)
        await aplicar_esquema(pool)
    finally:
        await pool.close()


async def test_bucle_procesa_la_cola_y_para_al_pedirlo(pool, grafo_con):
    documento_id = await _encolar(pool)
    parada = asyncio.Event()
    tarea = asyncio.create_task(bucle_de_trabajo(pool, grafo_con(), parada))

    async def estado_trabajo() -> str:
        fila = await _fila(pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", documento_id)
        return fila["estado"]

    for _ in range(100):
        if await estado_trabajo() == "hecho":
            break
        await asyncio.sleep(0.02)
    parada.set()
    await asyncio.wait_for(tarea, timeout=2)

    assert await estado_trabajo() == "hecho"


async def test_al_arrancar_recupera_los_trabajos_en_curso(pool, grafo_con):
    # Un worker se cayó a mitad del grafo: el trabajo quedó en curso y el hilo con un checkpoint a medias.
    interrumpido = await _encolar(pool)
    roto = grafo_con(proponedor=ProponedorFalso(RuntimeError("caída a mitad")))
    with pytest.raises(RuntimeError):
        await roto.ainvoke({"documento_id": interrumpido}, {"configurable": {"thread_id": interrumpido}})
    hecho = await _encolar(pool)
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.trabajos SET estado = 'en_curso' WHERE documento_id = %s", (interrumpido,)
        )
        await conexion.execute("UPDATE app.trabajos SET estado = 'hecho' WHERE documento_id = %s", (hecho,))

    assert await recuperar_trabajos_en_curso(pool) == 1

    estado = await _fila(pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", interrumpido)
    assert estado == {"estado": "pendiente"}
    estado = await _fila(pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", hecho)
    assert estado == {"estado": "hecho"}
    # Al volver a tomarlo, el grafo sigue desde el último paso guardado y llega a la revisión.
    grafo = grafo_con()
    assert await procesar_siguiente(pool, grafo) is True
    hilo = await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", interrumpido)
    assert hilo == {"estado": "pendiente_revision"}
    estado = await grafo.aget_state({"configurable": {"thread_id": interrumpido}})
    assert estado.next == ("revision_humana",)


async def test_trabajo_relanzado_sigue_desde_el_ultimo_paso_sin_repetir(pool, grafo_con):
    # El primer intento se cortó en `proponer`, con el documento leído y los candidatos buscados.
    documento_id = await _encolar(pool)
    roto = grafo_con(proponedor=ProponedorFalso(RuntimeError("caída a mitad")))
    with pytest.raises(RuntimeError):
        await roto.ainvoke({"documento_id": documento_id}, {"configurable": {"thread_id": documento_id}})
    gestor = GestorFalso()
    proponedor = ProponedorFalso(PROPUESTA_BUENA)

    assert await procesar_siguiente(pool, grafo_con(gestor, proponedor)) is True

    # Ni se vuelven a buscar candidatos ni se repiten la llamada al modelo o las auditorías.
    assert "buscar_expedientes" not in [herramienta for herramienta, _ in gestor.llamadas]
    assert len(proponedor.textos) == 1
    assert await _pasos_auditados(pool, documento_id) == [
        "leido",
        "candidatos_buscados",
        "propuesta",
        "validado",
        "esperando_revision",
    ]
    hilo = await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", documento_id)
    assert hilo == {"estado": "pendiente_revision"}
    trabajo = await _fila(pool, "SELECT estado FROM app.trabajos WHERE documento_id = %s", documento_id)
    assert trabajo == {"estado": "hecho"}


async def test_trabajo_relanzado_en_la_pausa_no_repite_nada(pool, grafo_con):
    documento_id = await _encolar(pool)
    await procesar_siguiente(pool, grafo_con())
    pasos = await _pasos_auditados(pool, documento_id)
    await _devolver_a_la_cola(pool, documento_id)
    gestor = GestorFalso()
    proponedor = ProponedorFalso(PROPUESTA_BUENA)
    grafo = grafo_con(gestor, proponedor)

    assert await procesar_siguiente(pool, grafo) is True

    assert gestor.llamadas == []
    assert proponedor.textos == []
    assert await _pasos_auditados(pool, documento_id) == pasos
    estado = await grafo.aget_state({"configurable": {"thread_id": documento_id}})
    assert estado.next == ("revision_humana",)


async def test_trabajo_relanzado_de_un_grafo_terminado_no_lo_reabre(pool, grafo_con):
    documento_id = await _encolar(pool)
    grafo = grafo_con()
    await procesar_siguiente(pool, grafo)
    decision = {
        "accion": "aprobar",
        "expediente_id": None,
        "tipo_documento": None,
        "comentario": None,
        "decidido_por": "oid-ana",
    }
    await reanudar(grafo, documento_id, decision, "tok-obo")
    pasos = await _pasos_auditados(pool, documento_id)
    await _devolver_a_la_cola(pool, documento_id)
    gestor = GestorFalso()
    proponedor = ProponedorFalso(PROPUESTA_BUENA)

    assert await procesar_siguiente(pool, grafo_con(gestor, proponedor)) is True

    assert gestor.llamadas == []
    assert proponedor.textos == []
    assert await _pasos_auditados(pool, documento_id) == pasos
    hilo = await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", documento_id)
    assert hilo == {"estado": "archivado"}


async def _relanzar_sin_tocar_la_decision(pool, grafo_con, documento_id: str, nodo: str) -> None:
    """Relanza el trabajo de un hilo parado en `nodo` y comprueba que el worker no lo toca."""
    config = {"configurable": {"thread_id": documento_id}}
    pasos = await _pasos_auditados(pool, documento_id)
    await _devolver_a_la_cola(pool, documento_id)
    gestor = GestorFalso()
    proponedor = ProponedorFalso(PROPUESTA_BUENA)
    grafo = grafo_con(gestor, proponedor)

    assert await procesar_siguiente(pool, grafo) is True

    # La parte del agente ya había terminado: lo que falta lo hace `reanudar` desde la API.
    assert gestor.llamadas == []
    assert proponedor.textos == []
    assert await _pasos_auditados(pool, documento_id) == pasos
    assert (await grafo.aget_state(config)).next == (nodo,)
    hilo = await _fila(pool, "SELECT estado FROM app.hilos WHERE documento_id = %s", documento_id)
    assert hilo == {"estado": "pendiente_revision"}
    trabajo = await _fila(
        pool, "SELECT estado, error FROM app.trabajos WHERE documento_id = %s", documento_id
    )
    assert trabajo == {"estado": "hecho", "error": None}


async def test_trabajo_relanzado_tras_un_archivo_denegado_no_lo_completa(pool, grafo_con):
    documento_id = await _encolar(pool)
    grafo = grafo_con(GestorFalso(denegar=frozenset({"EXP-001"})))
    await procesar_siguiente(pool, grafo)
    decision = {
        "accion": "aprobar",
        "expediente_id": None,
        "tipo_documento": None,
        "comentario": None,
        "decidido_por": "oid-ana",
    }
    # El gestor deniega el archivo: el hilo se queda en `archivar_con_obo` y la API lo deja pendiente.
    with pytest.raises(PermisoDenegado):
        await reanudar(grafo, documento_id, decision, "tok-obo")

    await _relanzar_sin_tocar_la_decision(pool, grafo_con, documento_id, "archivar_con_obo")


async def test_trabajo_relanzado_tras_un_rechazo_fallido_no_lo_completa(pool, grafo_con):
    documento_id = await _encolar(pool)
    grafo = grafo_con()
    await procesar_siguiente(pool, grafo)
    # Un rechazo que se recibió pero no llegó a cerrarse deja el hilo en `cerrar_rechazado`.
    rechazo = Decision(accion="rechazar", comentario="No es nuestro", decidido_por="oid-ana")
    await grafo.aupdate_state(
        {"configurable": {"thread_id": documento_id}}, {"decision": rechazo}, as_node="revision_humana"
    )

    await _relanzar_sin_tocar_la_decision(pool, grafo_con, documento_id, "cerrar_rechazado")

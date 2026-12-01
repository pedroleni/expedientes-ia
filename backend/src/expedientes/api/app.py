"""API de expedientes: subir documentos, ver su estado, bandeja de revisión y decisiones.

Todas las rutas (salvo `/salud`) exigen un token de Entra con el ámbito `Expedientes.Usar`, y
las de escritura, además, el rol `Abogado`. Al gestor documental se llega siempre con un
token On-Behalf-Of de quien llama, así que es el gestor quien decide qué documentos y
expedientes puede ver o tocar cada persona. El token del usuario solo se cambia por el OBO:
nunca se registra en logs, nunca se guarda y nunca entra en el estado del grafo.

Se arranca con `uvicorn expedientes.api.app:app`. Crear la app no abre conexiones: el pool,
el checkpointer y el grafo se crean en el lifespan (los tests los inyectan con `recursos`).
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from pathlib import PurePosixPath
from typing import Annotated, Any, Protocol

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from langgraph.graph.state import CompiledStateGraph
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from expedientes.agente.grafo import construir_grafo, reanudar
from expedientes.agente.modelos import Propuesta, Validacion
from expedientes.agente.puertos import ClienteGestor, ErrorGestor, PermisoDenegado
from expedientes.api.esquemas import (
    CandidatoVista,
    CuerpoDecision,
    DocumentoVista,
    Evento,
    Pendiente,
    Subida,
    Yo,
)
from expedientes.arranque import construir_servicios, preparar_persistencia
from expedientes.config import Ajustes, obtener_ajustes
from expedientes.db import crear_pool_checkpointer
from expedientes.identidad import (
    ErrorToken,
    Identidad,
    ProveedorTokens,
    ValidadorEntra,
    dependencia_identidad,
    esquema_bearer,
)

logger = logging.getLogger(__name__)

ROL_ABOGADO = "Abogado"
TAMANO_MAXIMO = 10 * 1024 * 1024
# Lo que el multipart añade al archivo (cabeceras y separadores), con holgura.
MARGEN_MULTIPART = 64 * 1024
NOMBRE_POR_DEFECTO = "documento.pdf"
LONGITUD_MAXIMA_NOMBRE = 255
LONGITUD_MAXIMA_MOTIVO_GESTOR = 200
TIEMPO_GESTOR_SEGUNDOS = 60.0
TIEMPO_SALUD_SEGUNDOS = 2.0
RUTA_BANDEJA = "/bandeja"

ESTADO_PROCESANDO = "procesando"
ESTADO_PENDIENTE = "pendiente_revision"
# Estado interno mientras una petición reanuda el grafo. Hacia fuera sigue siendo «pendiente».
ESTADO_DECIDIENDO = "decidiendo"
# Una reserva más antigua se da por abandonada (la API murió o se canceló a mitad de decidir).
PLAZO_RESERVA = "5 minutes"
# Hilos que se pueden decidir: pendientes, o reservados por una petición que no volvió.
# Solo lleva constantes del módulo, nunca datos de la petición.
_DECIDIBLE = (
    f"(estado = '{ESTADO_PENDIENTE}' OR "
    f"(estado = '{ESTADO_DECIDIENDO}' AND actualizado < now() - interval '{PLAZO_RESERVA}'))"
)

MENSAJE_SIN_ROL = "Hace falta el rol Abogado"
MENSAJE_SIN_EQUIPO = "Tu usuario no pertenece a ningún equipo"
MENSAJE_FALTA_TOKEN = "Falta el token de acceso"
MENSAJE_NO_ENCONTRADO = "Documento no encontrado"
MENSAJE_NO_PENDIENTE = "El documento ya no está pendiente"
MENSAJE_SIN_PROPUESTA = "No hay expediente propuesto: usa Corregir"
MENSAJE_FALTA_EXPEDIENTE = "Falta el expediente para corregir"
MENSAJE_FALTA_COMENTARIO = "El comentario es obligatorio para rechazar"
MENSAJE_FUERA_DE_CANDIDATOS = "El expediente no está entre los candidatos"
MENSAJE_EXPEDIENTE_AJENO = "El expediente no es de tus grupos"
MENSAJE_DOCUMENTO_AJENO = "El documento no es de tus grupos"
MENSAJE_SIN_OBO = "No se ha podido obtener el permiso para el gestor documental"
MENSAJE_GESTOR_CAIDO = "El gestor documental no está disponible"
MENSAJE_GESTOR_DENIEGA_ARCHIVO = "El gestor documental ha denegado el archivo"
MENSAJE_GESTOR_DENIEGA_SUBIDA = "El gestor documental ha rechazado la subida"
MENSAJE_ARCHIVO_NO_VALIDO = "El archivo no es válido"
MENSAJE_DEMASIADO_GRANDE = "El archivo supera el máximo de 10 MB"
MENSAJE_FALTA_ARCHIVO = "Falta el archivo"
MENSAJE_SIN_LONGITUD = "Falta la longitud de la petición"
MENSAJE_PETICION_NO_VALIDA = "La petición no es válida"
MENSAJE_NO_SE_PUDO_DECIDIR = "No se ha podido completar la decisión"
MENSAJE_BASE_CAIDA = "La base de datos no responde"
MENSAJE_ERROR_INTERNO = "Error interno del servidor"
# Para los errores que genera el propio framework con la frase estándar en inglés.
MENSAJES_HTTP = {
    status.HTTP_400_BAD_REQUEST: MENSAJE_PETICION_NO_VALIDA,
    status.HTTP_401_UNAUTHORIZED: "No autenticado",
    status.HTTP_403_FORBIDDEN: "Acceso denegado",
    status.HTTP_404_NOT_FOUND: "No encontrado",
    status.HTTP_405_METHOD_NOT_ALLOWED: "Método no permitido",
}
# Partes de la ubicación de un error de validación que no son nombres de campo.
_UBICACIONES = {"body", "path", "query", "header", "cookie"}


class ProveedorObo(Protocol):
    """Cambia el token del usuario por uno OBO para el gestor. Es bloqueante (MSAL)."""

    def token_obo(self, token_usuario: str) -> str: ...


@dataclass
class Recursos:
    """Lo que necesitan las rutas; se crea en el lifespan o lo inyectan los tests."""

    pool: AsyncConnectionPool
    grafo: CompiledStateGraph
    gestor: ClienteGestor
    tokens: ProveedorObo
    http: httpx.AsyncClient
    url_bandeja: str


# --- Dependencias -----------------------------------------------------------------------


def identidad_actual(
    request: Request,
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> Identidad:
    """Identidad de quien llama, con el ámbito `Expedientes.Usar` comprobado (401 o 403 si no).

    Síncrona a propósito: validar puede consultar el JWKS de Entra por red, y FastAPI la
    ejecuta en un hilo aparte. Los tests la sustituyen con `dependency_overrides`.
    """
    return request.app.state.validar_identidad(credenciales)


async def abogado(identidad: Annotated[Identidad, Depends(identidad_actual)]) -> Identidad:
    """Como `identidad_actual`, pero exige además el rol `Abogado`."""
    if ROL_ABOGADO not in identidad.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_SIN_ROL)
    return identidad


async def token_usuario(
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> str:
    """Token en bruto de quien llama, solo para pedir el OBO. Nunca se registra ni se guarda."""
    if credenciales is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, MENSAJE_FALTA_TOKEN, headers={"WWW-Authenticate": "Bearer"}
        )
    return credenciales.credentials


async def recursos_actuales(request: Request) -> Recursos:
    return request.app.state.recursos


Lector = Annotated[Identidad, Depends(identidad_actual)]
Abogado = Annotated[Identidad, Depends(abogado)]
TokenUsuario = Annotated[str, Depends(token_usuario)]
Servicio = Annotated[Recursos, Depends(recursos_actuales)]


# --- Rutas ------------------------------------------------------------------------------


def _registrar_rutas(app: FastAPI) -> None:
    @app.get("/salud")
    async def salud(recursos: Servicio) -> dict[str, str]:
        try:
            async with recursos.pool.connection(timeout=TIEMPO_SALUD_SEGUNDOS) as conexion:
                await conexion.execute("SELECT 1")
        except Exception as exc:
            logger.warning("Salud: la base de datos no responde (%s)", type(exc).__name__)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, MENSAJE_BASE_CAIDA) from None
        return {"estado": "ok"}

    @app.get("/yo")
    async def yo(identidad: Lector) -> Yo:
        return Yo(
            oid=identidad.oid,
            nombre=identidad.nombre,
            roles=sorted(identidad.roles),
            grupos=sorted(identidad.grupos),
            scopes=sorted(identidad.scopes),
            aud=identidad.audiencia or "",
            exp=identidad.expira or 0,
        )

    @app.post("/documentos", status_code=status.HTTP_201_CREATED)
    async def subir_documento(
        request: Request, identidad: Abogado, token: TokenUsuario, recursos: Servicio
    ) -> Subida:
        """Reenvía el PDF al gestor con el OBO de quien sube, crea el hilo y encola el trabajo.

        La identidad se comprueba antes de leer el cuerpo.
        """
        if not identidad.grupos:
            # Sin grupos, el gestor guardaría un documento que nadie podría ver.
            raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_SIN_EQUIPO)
        nombre, pdf = await _leer_archivo(request)
        obo = await _pedir_obo(recursos, token)
        documento_id = await _enviar_a_bandeja(recursos, obo, nombre, pdf)
        await _crear_hilo(recursos.pool, documento_id, nombre, len(pdf), identidad)
        logger.info("Documento %s subido (%d bytes)", documento_id, len(pdf))
        return Subida(documento_id=documento_id)

    @app.get("/pendientes")
    async def pendientes(identidad: Lector, recursos: Servicio) -> list[Pendiente]:
        async with recursos.pool.connection() as conexion:
            cursor = await conexion.execute(
                "SELECT documento_id::text AS documento_id, COALESCE(nombre_archivo, %s) AS nombre_archivo, "
                "%s AS estado, expediente_propuesto, actualizado FROM app.hilos "
                f"WHERE {_DECIDIBLE} AND grupos_decision && %s::text[] ORDER BY actualizado, documento_id",
                (NOMBRE_POR_DEFECTO, ESTADO_PENDIENTE, sorted(identidad.grupos)),
            )
            return [Pendiente(**fila) for fila in await cursor.fetchall()]

    @app.get("/documentos/{documento_id}")
    async def ver_documento(
        documento_id: str, identidad: Lector, token: TokenUsuario, recursos: Servicio
    ) -> DocumentoVista:
        """Estado, línea de tiempo y propuesta del documento; texto y candidatos, del gestor.

        El gestor decide con el OBO de quien mira: si deniega la lectura, 404, para no revelar
        que el documento existe. Si no responde, se enseña sin texto a quien comparte grupo.
        """
        hilo = await _leer_hilo(recursos.pool, documento_id)
        try:
            obo = await asyncio.to_thread(recursos.tokens.token_obo, token)
            texto, candidatos = await _contenido_del_gestor(recursos, hilo, obo)
        except PermisoDenegado:
            raise HTTPException(status.HTTP_404_NOT_FOUND, MENSAJE_NO_ENCONTRADO) from None
        except (ErrorToken, ErrorGestor) as exc:
            logger.warning("Documento %s sin el gestor (%s)", hilo["documento_id"], type(exc).__name__)
            if not _comparte_grupo(identidad, hilo):
                raise HTTPException(status.HTTP_404_NOT_FOUND, MENSAJE_NO_ENCONTRADO) from None
            texto, candidatos = None, []
        return await _vista(recursos, identidad, hilo, texto, candidatos)

    @app.post("/hilos/{documento_id}/decision")
    async def decidir(
        documento_id: str,
        cuerpo: CuerpoDecision,
        identidad: Abogado,
        token: TokenUsuario,
        recursos: Servicio,
    ) -> DocumentoVista:
        """Reanuda el grafo con la decisión y el OBO de quien decide.

        Se comprueba en este orden, sin tocar el hilo hasta el último paso:

        1. Si el documento no existe, 404.
        2. Si quien decide no comparte grupo con el hilo, 404, igual que al verlo: no se
           revela que existe.
        3. Si el hilo no se puede decidir (procesando, con error, ya cerrado o reservado), 409.
        4. Si no hay propuesta que aprobar, 422; si el expediente de destino no está entre los
           candidatos o no es de sus grupos, 403.
        5. Se reserva el hilo con un `UPDATE … WHERE estado = 'pendiente_revision'` atómico y
           corto: solo una petición lo consigue (las demás reciben 409).

        Los permisos se repiten sobre la fila reservada, por si el hilo cambió entre la lectura
        y la reserva. No se reanuda dentro de una transacción, porque los nodos del grafo
        escriben en `app.hilos` con otras conexiones. Si algo falla, el hilo vuelve a
        `pendiente_revision`. Si la petición muere sin liberarlo, la reserva caduca a los cinco
        minutos y otra puede tomar el relevo.
        """
        _comprobar_cuerpo(cuerpo)
        hilo = await _leer_hilo(recursos.pool, documento_id)
        identificador = hilo["documento_id"]
        if not _comparte_grupo(identidad, hilo):
            raise HTTPException(status.HTTP_404_NOT_FOUND, MENSAJE_NO_ENCONTRADO)
        if not hilo["decidible"]:
            raise HTTPException(status.HTTP_409_CONFLICT, MENSAJE_NO_PENDIENTE)
        _decision_permitida(cuerpo, hilo, identidad)
        reservado = await _reservar(recursos.pool, identificador)
        if reservado is None:
            raise HTTPException(status.HTTP_409_CONFLICT, MENSAJE_NO_PENDIENTE)
        try:
            decision = _decision_permitida(cuerpo, reservado, identidad)
            obo = await _pedir_obo(recursos, token)
            await _reanudar(recursos, identificador, decision, obo)
        finally:
            # No hace nada si el grafo ya cerró el hilo o si otra petición tomó el relevo.
            await _liberar(recursos.pool, identificador, reservado["actualizado"])
        hilo = await _leer_hilo(recursos.pool, identificador)
        try:
            texto, candidatos = await _contenido_del_gestor(recursos, hilo, obo)
        except (PermisoDenegado, ErrorGestor) as exc:
            logger.warning("Documento %s decidido, sin el gestor (%s)", identificador, type(exc).__name__)
            texto, candidatos = None, []
        return await _vista(recursos, identidad, hilo, texto, candidatos)


# --- Subida ---------------------------------------------------------------------------------


async def _leer_archivo(request: Request) -> tuple[str, bytes]:
    """Lee el campo `archivo` del multipart sin pasar de 10 MB."""
    longitud = request.headers.get("content-length")
    if longitud is None or not longitud.isdigit():
        raise HTTPException(status.HTTP_411_LENGTH_REQUIRED, MENSAJE_SIN_LONGITUD)
    # Se corta antes de leer el cuerpo: nada de guardar en disco un archivo enorme.
    if int(longitud) > TAMANO_MAXIMO + MARGEN_MULTIPART:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_DEMASIADO_GRANDE)
    try:
        formulario = await request.form(max_files=1, max_fields=10)
    except StarletteHTTPException:
        # Multipart mal formado: Starlette lo rechaza con un 400 y un mensaje en inglés.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_PETICION_NO_VALIDA) from None
    try:
        archivo = formulario.get("archivo")
        if not isinstance(archivo, UploadFile):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_FALTA_ARCHIVO)
        pdf = await archivo.read(TAMANO_MAXIMO + 1)
        nombre = _nombre_seguro(archivo.filename)
    finally:
        await formulario.close()
    if len(pdf) > TAMANO_MAXIMO:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_DEMASIADO_GRANDE)
    return nombre, pdf


def _nombre_seguro(nombre: str | None) -> str:
    """Solo el nombre del archivo, sin rutas ni caracteres de control."""
    base = PurePosixPath((nombre or "").replace("\\", "/")).name
    base = "".join(caracter for caracter in base if caracter.isprintable()).strip()
    return base[:LONGITUD_MAXIMA_NOMBRE] or NOMBRE_POR_DEFECTO


async def _enviar_a_bandeja(recursos: Recursos, obo: str, nombre: str, pdf: bytes) -> str:
    """`POST /bandeja` del gestor con el OBO. Devuelve el id que asigna el gestor."""
    try:
        respuesta = await recursos.http.post(
            recursos.url_bandeja,
            files={"archivo": (nombre, pdf, "application/pdf")},
            headers={"Authorization": f"Bearer {obo}"},
            timeout=TIEMPO_GESTOR_SEGUNDOS,
        )
    except httpx.HTTPError as exc:
        logger.warning("No se ha podido subir el documento al gestor (%s)", type(exc).__name__)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, MENSAJE_GESTOR_CAIDO) from None

    if respuesta.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _motivo_del_gestor(respuesta))
    if respuesta.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN):
        logger.warning("El gestor ha rechazado la subida (%d)", respuesta.status_code)
        raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_GESTOR_DENIEGA_SUBIDA)
    if not respuesta.is_success:
        logger.warning("Respuesta inesperada del gestor al subir (%d)", respuesta.status_code)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, MENSAJE_GESTOR_CAIDO)
    try:
        return str(uuid.UUID(respuesta.json()["documento_id"]))
    except (ValueError, KeyError, TypeError):
        logger.warning("El gestor no ha devuelto un id de documento válido")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, MENSAJE_GESTOR_CAIDO) from None


def _motivo_del_gestor(respuesta: httpx.Response) -> str:
    """El motivo del 422 del gestor (sus mensajes ya están en español), o uno genérico."""
    try:
        detalle = respuesta.json().get("detail")
    except (ValueError, AttributeError):
        detalle = None
    if isinstance(detalle, str) and detalle.strip():
        return detalle.strip()[:LONGITUD_MAXIMA_MOTIVO_GESTOR]
    return MENSAJE_ARCHIVO_NO_VALIDO


async def _crear_hilo(
    pool: AsyncConnectionPool, documento_id: str, nombre: str, tamano: int, identidad: Identidad
) -> None:
    """Hilo, auditoría y trabajo en una sola transacción: el worker no ve un hilo a medias.

    `grupos_decision` empieza con los grupos de quien sube: si el agente no encuentra
    candidatos, el grafo no lo sobrescribe y el documento sigue en la bandeja de su equipo.
    """
    async with pool.connection() as conexion, conexion.transaction():
        await conexion.execute(
            "INSERT INTO app.hilos (documento_id, nombre_archivo, subido_por, estado, grupos_decision) "
            "VALUES (%s, %s, %s, %s, %s)",
            (documento_id, nombre, identidad.oid, ESTADO_PROCESANDO, sorted(identidad.grupos)),
        )
        await conexion.execute(
            "INSERT INTO app.auditoria (documento_id, paso, actor, detalle) VALUES (%s, 'subido', %s, %s)",
            (documento_id, identidad.oid, Jsonb({"nombre_archivo": nombre, "bytes": tamano})),
        )
        await conexion.execute("INSERT INTO app.trabajos (documento_id) VALUES (%s)", (documento_id,))


# --- Lectura ----------------------------------------------------------------------------------


def _uuid_o_404(documento_id: str) -> str:
    try:
        return str(uuid.UUID(documento_id))
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MENSAJE_NO_ENCONTRADO) from None


_COLUMNAS_HILO = (
    "documento_id::text AS documento_id, nombre_archivo, subido_por, estado, "
    f"expediente_propuesto, candidatos, grupos_decision, actualizado, {_DECIDIBLE} AS decidible"
)


async def _leer_hilo(pool: AsyncConnectionPool, documento_id: str) -> dict[str, Any]:
    identificador = _uuid_o_404(documento_id)
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            f"SELECT {_COLUMNAS_HILO} FROM app.hilos WHERE documento_id = %s", (identificador,)
        )
        hilo = await cursor.fetchone()
    if hilo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MENSAJE_NO_ENCONTRADO)
    return hilo


async def _contenido_del_gestor(
    recursos: Recursos, hilo: dict[str, Any], obo: str
) -> tuple[str, list[CandidatoVista]]:
    """Texto y candidatos descritos con los permisos de quien mira (sin NIF).

    Lanza `PermisoDenegado` si el gestor no deja leer el documento y `ErrorGestor` si falla.
    """
    documento = await recursos.gestor.leer_documento(hilo["documento_id"], obo)
    refs = hilo["candidatos"] or []
    if not refs:
        return documento["texto"], []
    # El gestor solo describe a una persona los expedientes de sus grupos.
    descritos = {c.id: c for c in await recursos.gestor.describir_expedientes([r["id"] for r in refs], obo)}
    candidatos = [
        CandidatoVista(
            id=c.id,
            numero_procedimiento=c.numero_procedimiento,
            titulo=c.titulo,
            grupo=c.grupo,
            puntuacion=r["puntuacion"],
        )
        for r in refs
        if (c := descritos.get(r["id"])) is not None
    ]
    return documento["texto"], candidatos


async def _vista(
    recursos: Recursos,
    identidad: Identidad,
    hilo: dict[str, Any],
    texto: str | None,
    candidatos: list[CandidatoVista],
) -> DocumentoVista:
    documento_id = hilo["documento_id"]
    estado = hilo["estado"]
    async with recursos.pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT paso, actor, cuando, detalle FROM app.auditoria WHERE documento_id = %s ORDER BY id",
            (documento_id,),
        )
        linea_tiempo = [Evento(**fila) for fila in await cursor.fetchall()]
    propuesta = validacion = None
    if estado != ESTADO_PROCESANDO:
        valores = (await recursos.grafo.aget_state({"configurable": {"thread_id": documento_id}})).values
        propuesta = _como(Propuesta, valores.get("propuesta"))
        validacion = _como(Validacion, valores.get("validacion"))
    return DocumentoVista(
        documento_id=documento_id,
        nombre_archivo=hilo["nombre_archivo"] or NOMBRE_POR_DEFECTO,
        estado=ESTADO_PENDIENTE if estado == ESTADO_DECIDIENDO else estado,
        linea_tiempo=linea_tiempo,
        propuesta=propuesta,
        validacion=validacion,
        texto=texto,
        candidatos=candidatos,
        puede_decidir=hilo["decidible"]
        and ROL_ABOGADO in identidad.roles
        and _comparte_grupo(identidad, hilo),
    )


def _como(modelo: type[Propuesta] | type[Validacion], valor: Any) -> Any:
    return None if valor is None else modelo.model_validate(valor)


def _grupos_del_hilo(hilo: dict[str, Any]) -> set[str]:
    """Grupos que pueden decidir: los de decisión del hilo y los de sus candidatos."""
    return set(hilo["grupos_decision"] or []) | {c["grupo"] for c in hilo["candidatos"] or []}


def _comparte_grupo(identidad: Identidad, hilo: dict[str, Any]) -> bool:
    return bool(identidad.grupos & _grupos_del_hilo(hilo))


# --- Decisión ---------------------------------------------------------------------------------


def _comprobar_cuerpo(cuerpo: CuerpoDecision) -> None:
    if cuerpo.accion == "corregir" and not cuerpo.expediente_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_FALTA_EXPEDIENTE)
    if cuerpo.accion == "rechazar" and not (cuerpo.comentario or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_FALTA_COMENTARIO)


async def _reservar(pool: AsyncConnectionPool, documento_id: str) -> dict[str, Any] | None:
    """Pasa el hilo a `decidiendo` si se puede decidir. Su `actualizado` identifica la reserva."""
    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "UPDATE app.hilos SET estado = %s, actualizado = now() "
            f"WHERE documento_id = %s AND {_DECIDIBLE} RETURNING {_COLUMNAS_HILO}",
            (ESTADO_DECIDIENDO, documento_id),
        )
        return await cursor.fetchone()


async def _liberar(pool: AsyncConnectionPool, documento_id: str, reservado_en: datetime) -> None:
    """Devuelve el hilo a pendiente, pero solo si sigue con esta reserva y no con la de otra."""
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE app.hilos SET estado = %s, actualizado = now() "
            "WHERE documento_id = %s AND estado = %s AND actualizado = %s",
            (ESTADO_PENDIENTE, documento_id, ESTADO_DECIDIENDO, reservado_en),
        )


def _decision_permitida(cuerpo: CuerpoDecision, hilo: dict[str, Any], identidad: Identidad) -> dict[str, Any]:
    """Comprueba los permisos y devuelve la decisión para el grafo, con quién la toma."""
    expediente_id = None
    if cuerpo.accion == "rechazar":
        if not _comparte_grupo(identidad, hilo):
            raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_DOCUMENTO_AJENO)
    else:
        destino = hilo["expediente_propuesto"] if cuerpo.accion == "aprobar" else cuerpo.expediente_id
        if destino is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJE_SIN_PROPUESTA)
        candidato = next((c for c in hilo["candidatos"] or [] if c["id"] == destino), None)
        if candidato is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_FUERA_DE_CANDIDATOS)
        if candidato["grupo"] not in identidad.grupos:
            raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_EXPEDIENTE_AJENO)
        if cuerpo.accion == "corregir":
            expediente_id = destino
    comentario = cuerpo.comentario.strip() if cuerpo.comentario else None
    return {
        "accion": cuerpo.accion,
        "expediente_id": expediente_id,
        "tipo_documento": cuerpo.tipo_documento,
        "comentario": comentario or None,
        "decidido_por": identidad.oid,
    }


async def _pedir_obo(recursos: Recursos, token: str) -> str:
    """OBO para el gestor. MSAL es bloqueante: fuera del bucle de eventos."""
    try:
        return await asyncio.to_thread(recursos.tokens.token_obo, token)
    except ErrorToken as exc:
        # Solo el motivo interno: el mensaje puede traer la descripción del error de Entra.
        logger.warning("No se ha podido obtener el OBO (%s)", exc.motivo)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, MENSAJE_SIN_OBO) from None


async def _reanudar(recursos: Recursos, documento_id: str, decision: dict[str, Any], obo: str) -> None:
    """Reanuda el grafo; el OBO viaja solo en el contexto, nunca en `configurable`."""
    try:
        await reanudar(recursos.grafo, documento_id, decision, obo)
    except PermisoDenegado:
        logger.warning("El gestor ha denegado el archivo del documento %s", documento_id)
        raise HTTPException(status.HTTP_403_FORBIDDEN, MENSAJE_GESTOR_DENIEGA_ARCHIVO) from None
    except ErrorGestor:
        logger.warning("El gestor no responde al reanudar el documento %s", documento_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, MENSAJE_GESTOR_CAIDO) from None
    except Exception as exc:
        if isinstance(exc, RuntimeError) and str(exc) == "hilo_no_pendiente":
            raise HTTPException(status.HTTP_409_CONFLICT, MENSAJE_NO_PENDIENTE) from None
        logger.error("No se ha podido reanudar el documento %s (%s)", documento_id, type(exc).__name__)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, MENSAJE_NO_SE_PUDO_DECIDIR) from None


# --- Errores en español -------------------------------------------------------------------------


async def _error_de_validacion(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 con `detail` en texto (la interfaz lo muestra tal cual), sin repetir lo recibido."""
    campos = sorted(
        {
            str(error["loc"][-1])
            for error in exc.errors()
            if error.get("loc") and isinstance(error["loc"][-1], str) and error["loc"][-1] not in _UBICACIONES
        }
    )
    detalle = MENSAJE_PETICION_NO_VALIDA + (f" ({', '.join(campos)})" if campos else "")
    return JSONResponse({"detail": detalle}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


async def _error_http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detalle = exc.detail
    if not isinstance(detalle, str) or detalle == HTTPStatus(exc.status_code).phrase:
        detalle = MENSAJES_HTTP.get(exc.status_code, MENSAJE_PETICION_NO_VALIDA)
    return JSONResponse({"detail": detalle}, status_code=exc.status_code, headers=exc.headers)


async def _error_interno(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Error no controlado en %s %s (%s)", request.method, request.url.path, type(exc).__name__)
    return JSONResponse({"detail": MENSAJE_ERROR_INTERNO}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


# --- Aplicación ---------------------------------------------------------------------------------


@asynccontextmanager
async def abrir_recursos(ajustes: Ajustes) -> AsyncIterator[Recursos]:
    """Pool, checkpointer, grafo y cliente HTTP reales, cerrados al salir."""
    pool = await crear_pool_checkpointer(ajustes.database_url)
    try:
        checkpointer = await preparar_persistencia(pool)
        tokens = ProveedorTokens()
        servicios = construir_servicios(ajustes, pool, tokens)
        async with httpx.AsyncClient(timeout=TIEMPO_GESTOR_SEGUNDOS) as http:
            yield Recursos(
                pool=pool,
                grafo=construir_grafo(servicios, checkpointer),
                gestor=servicios.gestor,
                tokens=tokens,
                http=http,
                url_bandeja=ajustes.gestor_url.rstrip("/") + RUTA_BANDEJA,
            )
    finally:
        await pool.close()


def crear_app(
    *,
    ajustes: Ajustes | None = None,
    recursos: Recursos | None = None,
    validador: ValidadorEntra | None = None,
) -> FastAPI:
    """Crea la API. Si no se pasan `recursos`, los abre y cierra su lifespan."""
    ajustes = ajustes or obtener_ajustes()
    validador = validador or ValidadorEntra(ajustes.entra_tenant_id, ajustes.api_client_id)

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        if recursos is not None:
            yield
            return
        async with abrir_recursos(ajustes) as propios:
            app.state.recursos = propios
            yield

    app = FastAPI(title="API de expedientes", lifespan=ciclo_de_vida)
    app.state.recursos = recursos
    app.state.validar_identidad = dependencia_identidad(validador)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ajustes.lista_cors,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_exception_handler(RequestValidationError, _error_de_validacion)
    app.add_exception_handler(StarletteHTTPException, _error_http)
    app.add_exception_handler(Exception, _error_interno)
    _registrar_rutas(app)
    return app


app = crear_app()

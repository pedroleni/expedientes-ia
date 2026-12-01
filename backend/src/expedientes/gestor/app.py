"""App del gestor documental: la bandeja REST y el servidor MCP en una misma FastAPI.

- `POST /bandeja`: la API sube aquí el PDF con el token OBO de quien lo sube. Los
  grupos que podrán ver el documento salen de ese token ya validado.
- `GET /salud`.
- `/mcp`: el servidor MCP (streamable HTTP), montado en `/`.

Se arranca con `uvicorn expedientes.gestor.app:app`. Crear la app no abre
conexiones: el pool y el gestor de sesiones de MCP arrancan en el lifespan, que además
aplica el esquema con el cerrojo de arranque (la API y el worker arrancan a la vez).
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import PurePosixPath
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, status
from mcp.server.transport_security import TransportSecuritySettings
from psycopg_pool import AsyncConnectionPool
from starlette.datastructures import UploadFile

from expedientes import embeddings
from expedientes.config import Ajustes, obtener_ajustes
from expedientes.db import nuevo_pool, preparar_esquema
from expedientes.gestor import repositorio
from expedientes.gestor.servidor_mcp import AMBITO_GESTIONAR, Embebedor, crear_servidor
from expedientes.gestor.texto import CABECERA_PDF, extraer_texto
from expedientes.ia_azure import comprobar_config_azure
from expedientes.identidad.tokens_entra import Identidad, ValidadorEntra, dependencia_identidad

logger = logging.getLogger(__name__)

TAMANO_MAXIMO = 10 * 1024 * 1024
# Lo que el multipart añade al archivo (cabeceras y separadores), con holgura.
MARGEN_MULTIPART = 64 * 1024
NOMBRE_POR_DEFECTO = "documento.pdf"
LONGITUD_MAXIMA_NOMBRE = 255

MENSAJES_422 = {
    "no_es_pdf": "El archivo no es un PDF",
    "sin_texto": "El PDF no tiene texto",
    "demasiado_grande": "El archivo supera el máximo de 10 MB",
    "sin_archivo": "Falta el archivo",
}


async def embeber_consulta_ollama(texto: str) -> list[float]:
    """Embedding de una consulta de búsqueda con Ollama."""
    return await embeddings.embeber(texto, "search_query: ")


def _rechazo(motivo: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENSAJES_422[motivo])


def _nombre_seguro(nombre: str | None) -> str:
    """Solo el nombre del archivo, sin rutas ni caracteres de control."""
    base = PurePosixPath((nombre or "").replace("\\", "/")).name
    base = "".join(caracter for caracter in base if caracter.isprintable()).strip()
    return base[:LONGITUD_MAXIMA_NOMBRE] or NOMBRE_POR_DEFECTO


async def _leer_pdf(request: Request) -> tuple[str, bytes]:
    """Lee el campo `archivo` del multipart sin pasar de 10 MB."""
    longitud = request.headers.get("content-length")
    if longitud is None or not longitud.isdigit():
        raise HTTPException(status.HTTP_411_LENGTH_REQUIRED, "Falta la longitud de la petición")
    # Se corta antes de leer el cuerpo: nada de guardar en disco un archivo enorme.
    if int(longitud) > TAMANO_MAXIMO + MARGEN_MULTIPART:
        raise _rechazo("demasiado_grande")
    async with request.form(max_files=1, max_fields=10) as formulario:
        archivo = formulario.get("archivo")
        if not isinstance(archivo, UploadFile):
            raise _rechazo("sin_archivo")
        pdf = await archivo.read(TAMANO_MAXIMO + 1)
        nombre = _nombre_seguro(archivo.filename)
    if len(pdf) > TAMANO_MAXIMO:
        raise _rechazo("demasiado_grande")
    if not pdf.startswith(CABECERA_PDF):
        raise _rechazo("no_es_pdf")
    return nombre, pdf


def crear_app(
    *,
    ajustes: Ajustes | None = None,
    pool: AsyncConnectionPool | None = None,
    validador: ValidadorEntra | None = None,
    embeber_consulta: Embebedor | None = None,
) -> FastAPI:
    """Crea la app del gestor. Los tests inyectan el pool, el validador y el embebedor.

    Si no se pasa `pool`, la app crea el suyo y lo abre y cierra en su lifespan.
    """
    ajustes = ajustes or obtener_ajustes()
    pool_propio = pool is None
    if pool is None:
        pool = nuevo_pool(ajustes.database_url)
    if validador is None:
        validador = ValidadorEntra(ajustes.entra_tenant_id, ajustes.gestor_client_id)
    servidor = crear_servidor(
        pool, embeber_consulta or embeber_consulta_ollama, validador=validador, ajustes=ajustes
    )
    app_mcp = servidor.streamable_http_app(
        transport_security=TransportSecuritySettings(allowed_hosts=ajustes.lista_hosts_gestor),
    )

    @asynccontextmanager
    async def ciclo_de_vida(_app: FastAPI):
        if ajustes.proveedor_ia == "azure":
            # Las búsquedas embeben la consulta con Azure OpenAI: mejor fallar al arrancar.
            comprobar_config_azure(ajustes)
        if pool_propio:
            await pool.open()
        try:
            if pool_propio:
                # El gestor arranca a la vez que la API y el worker: el esquema, con el cerrojo.
                await preparar_esquema(pool)
            # Al montar la app de MCP dentro de FastAPI, su lifespan no se ejecuta solo.
            async with servidor.session_manager.run():
                yield
        finally:
            if pool_propio:
                await pool.close()

    app = FastAPI(title="Gestor documental", lifespan=ciclo_de_vida)
    identidad_gestor = dependencia_identidad(validador, ambito=AMBITO_GESTIONAR)

    @app.get("/salud")
    async def salud() -> dict[str, str]:
        return {"estado": "ok"}

    @app.post("/bandeja", status_code=status.HTTP_201_CREATED)
    async def subir_a_bandeja(
        request: Request,
        identidad: Annotated[Identidad, Depends(identidad_gestor)],
    ) -> dict[str, str]:
        """Recibe un PDF (multipart, campo `archivo`) en nombre de la persona del token.

        El token se valida antes de leer el cuerpo. Los grupos que podrán ver el
        documento son los del token de quien lo sube, nunca un dato de la petición.
        """
        nombre, pdf = await _leer_pdf(request)
        try:
            # pypdf es CPU y puede tardar con un PDF grande: fuera del bucle de eventos.
            texto = await asyncio.to_thread(extraer_texto, pdf)
        except ValueError as exc:
            motivo = str(exc) if str(exc) in MENSAJES_422 else "no_es_pdf"
            raise _rechazo(motivo) from None
        documento_id = await repositorio.guardar_documento(
            pool,
            nombre_archivo=nombre,
            pdf=pdf,
            texto=texto,
            grupos_permitidos=identidad.grupos,
            subido_por=identidad.oid,
        )
        logger.info("Documento %s recibido en la bandeja (%d bytes)", documento_id, len(pdf))
        return {"documento_id": documento_id}

    # Al final: el montaje en «/» recoge todo lo que no coincide con las rutas anteriores.
    app.mount("/", app_mcp)
    return app


app = crear_app()

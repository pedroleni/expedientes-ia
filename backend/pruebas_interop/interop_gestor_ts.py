"""Prueba de interoperabilidad: el cliente MCP real de Python contra el gestor en TypeScript.

El gestor en TypeScript vive en otro repositorio, `expedientes-gestor-ts`, en la carpeta hermana de
`expedientes-ia` (otra ruta con `GESTOR_TS_DIR`). Esta prueba es de este repositorio porque usa su
cliente; el servidor de pruebas es del otro.

Arranca su `src/servidor-pruebas.ts` con `tsx` en un puerto libre, con un JWKS falso y la base de test, carga
tres expedientes y una demanda con el repositorio de Python y llama a las cuatro herramientas con
`ClienteGestorMCP` de `src/expedientes/agente/cliente_gestor.py`, sin tocarlo. Al final sube
un PDF a `POST /bandeja` con httpx, como `_enviar_a_bandeja` de `src/expedientes/api/app.py`.
Los tokens se firman con la clave de prueba de `tests/identidad/claves_prueba.py`, cuya
parte pública es la del JWKS del servidor.

No entra en la puerta. Se ejecuta con `make tests-ts`, o con el entorno de `backend/` y `npm ci` hecho en
el repositorio del gestor:

    cd backend && DATABASE_URL_TEST=postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts \
        uv run python pruebas_interop/interop_gestor_ts.py

Sale con 0 si todas las comprobaciones cuadran y con 1 si falla alguna.
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from jwt.algorithms import RSAAlgorithm

BACKEND = Path(__file__).resolve().parents[1]
# El repositorio del gestor en TypeScript: por defecto, la carpeta hermana de este repositorio.
GESTOR_TS = Path(os.environ.get("GESTOR_TS_DIR", BACKEND.parents[1] / "expedientes-gestor-ts"))
# Para importar las claves y los datos de prueba de `backend/tests`, como hace pytest.
sys.path.insert(0, str(BACKEND))

from expedientes.agente.cliente_gestor import ClienteGestorMCP, ErrorGestor, PermisoDenegado  # noqa: E402
from expedientes.db import crear_pool  # noqa: E402
from expedientes.gestor import repositorio  # noqa: E402
from tests.gestor.apoyo import (  # noqa: E402
    EXP_CONCURSO,
    EXP_LABORAL,
    EXP_NORDELIA,
    OID_LUIS,
    TEXTO_DEMANDA,
    pdf_con_texto,
    token_agente,
    token_persona,
    vector,
)
from tests.identidad.claves_prueba import (  # noqa: E402
    CLIENTE_API,
    CLIENTE_GESTOR,
    GRUPO_LABORAL,
    GRUPO_MERCANTIL,
    OID_ANA,
    TENANT,
    ClaveDePrueba,
)

URL_TEST = os.environ.get(
    "DATABASE_URL_TEST", "postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts"
)
# Solo se vacían tablas de una base de test: su nombre tiene que contener esto.
MARCA_BASE_DE_TEST = "test"
PLAZO_ARRANQUE_S = 60
PAUSA_ARRANQUE_S = 0.2
PLAZO_PARADA_S = 10
PLAZO_BANDEJA_S = 30


@dataclass(frozen=True)
class Contexto:
    url: str
    cliente: ClienteGestorMCP
    documento_id: str
    agente: str
    ana: str
    luis: str


Comprobacion = Callable[[Contexto], Awaitable[None]]


def puerto_libre() -> int:
    with socket.socket() as conexion:
        conexion.bind(("127.0.0.1", 0))
        return conexion.getsockname()[1]


def escribir_jwks(clave: ClaveDePrueba, carpeta: Path) -> Path:
    """JWKS con la parte pública de la clave que firma los tokens de la prueba."""
    jwk = RSAAlgorithm.to_jwk(clave.privada.public_key(), as_dict=True)
    jwk.update({"kid": clave.kid, "use": "sig", "alg": "RS256"})
    ruta = carpeta / "jwks.json"
    ruta.write_text(json.dumps({"keys": [jwk]}), encoding="utf-8")
    return ruta


def arrancar_gestor_ts(puerto: int, jwks: Path, log: Path) -> subprocess.Popen[bytes]:
    tsx = GESTOR_TS / "node_modules" / ".bin" / "tsx"
    if not tsx.exists():
        raise SystemExit(f"Falta tsx: ejecuta `npm ci` en {GESTOR_TS}")
    host = f"127.0.0.1:{puerto}"
    entorno = {
        **os.environ,
        "DATABASE_URL": URL_TEST,
        "PUERTO": str(puerto),
        "JWKS_PRUEBAS": str(jwks),
        "ENTRA_TENANT_ID": TENANT,
        "GESTOR_CLIENT_ID": CLIENTE_GESTOR,
        "API_CLIENT_ID": CLIENTE_API,
        "GESTOR_HOSTS_PERMITIDOS": host,
        "GESTOR_URL_RECURSO": f"http://{host}/mcp",
        "PROVEEDOR_IA": "ollama",
        "NODE_ENV": "test",
    }
    with log.open("wb") as salida:
        return subprocess.Popen(
            [str(tsx), "src/servidor-pruebas.ts"],
            cwd=GESTOR_TS,
            env=entorno,
            stdout=salida,
            stderr=subprocess.STDOUT,
        )


def parar(proceso: subprocess.Popen[bytes]) -> None:
    proceso.terminate()
    try:
        proceso.wait(timeout=PLAZO_PARADA_S)
    except subprocess.TimeoutExpired:
        proceso.kill()
        proceso.wait()


def esperar_salud(proceso: subprocess.Popen[bytes], url: str) -> None:
    limite = time.monotonic() + PLAZO_ARRANQUE_S
    while time.monotonic() < limite:
        if proceso.poll() is not None:
            raise RuntimeError("El gestor TS se ha parado al arrancar")
        try:
            if httpx.get(f"{url}/salud", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass  # Todavía no escucha.
        time.sleep(PAUSA_ARRANQUE_S)
    raise RuntimeError("El gestor TS no ha respondido en /salud a tiempo")


async def cargar_datos() -> str:
    """Base limpia con tres expedientes y una demanda de Nordelia del grupo mercantil."""
    pool = await crear_pool(URL_TEST)
    try:
        async with pool.connection() as conexion:
            await conexion.execute("TRUNCATE gestor.documentos, gestor.expedientes CASCADE")
        await repositorio.insertar_expediente(pool, EXP_NORDELIA, vector(0))
        await repositorio.insertar_expediente(pool, EXP_CONCURSO, vector(1))
        await repositorio.insertar_expediente(pool, EXP_LABORAL, vector(1, 2))
        return await repositorio.guardar_documento(
            pool,
            nombre_archivo="demanda-nordelia.pdf",
            pdf=b"%PDF-1.4 ficticio",
            texto=TEXTO_DEMANDA,
            grupos_permitidos=[GRUPO_MERCANTIL],
            subido_por=OID_ANA,
        )
    finally:
        await pool.close()


async def documento_guardado(documento_id: str) -> dict[str, Any]:
    pool = await crear_pool(URL_TEST)
    try:
        fila = await repositorio.obtener_documento(pool, documento_id)
    finally:
        await pool.close()
    assert fila is not None, "el documento ya no está en la base"
    return fila


async def falla_con(llamada: Awaitable[object], error: type[Exception]) -> None:
    try:
        await llamada
    except error:
        return
    except Exception as exc:
        raise AssertionError(f"se esperaba {error.__name__} y ha llegado {type(exc).__name__}") from None
    raise AssertionError(f"se esperaba {error.__name__} y la llamada ha ido bien")


# Comprobaciones. Los mensajes nunca llevan tokens ni el texto del documento.


async def leer_como_agente(ctx: Contexto) -> None:
    datos = await ctx.cliente.leer_documento(ctx.documento_id, ctx.agente)
    assert datos["documento_id"] == ctx.documento_id, "documento_id distinto"
    assert datos["texto"] == TEXTO_DEMANDA, "el texto no coincide con el guardado"
    assert datos["numeros_procedimiento"] == ["214/2026"], f"números: {datos['numeros_procedimiento']}"
    assert datos["nifs"] == ["B12345674"], f"NIF: {datos['nifs']}"


async def leer_como_persona_del_grupo(ctx: Contexto) -> None:
    datos = await ctx.cliente.leer_documento(ctx.documento_id, ctx.ana)
    assert datos["documento_id"] == ctx.documento_id, "documento_id distinto"


async def leer_como_persona_de_otro_grupo(ctx: Contexto) -> None:
    await falla_con(ctx.cliente.leer_documento(ctx.documento_id, ctx.luis), PermisoDenegado)


async def buscar_con_coincidencia_exacta(ctx: Contexto) -> None:
    candidatos = await ctx.cliente.buscar_expedientes(
        ctx.documento_id, "214/2026", ["B12345674"], "reclamación de cantidad", ctx.agente
    )
    # El laboral (EXP-005) se parece a la consulta, pero no es de los grupos del documento.
    assert [c.id for c in candidatos] == ["EXP-001", "EXP-002"], f"candidatos: {[c.id for c in candidatos]}"
    assert candidatos[0].puntuacion == 1.0, f"puntuación de EXP-001: {candidatos[0].puntuacion}"
    assert candidatos[0].nifs == ["B12345674", "A7654321C"], f"NIF de EXP-001: {candidatos[0].nifs}"
    assert {c.grupo for c in candidatos} == {GRUPO_MERCANTIL}, "grupos de los candidatos"


async def buscar_por_similitud(ctx: Contexto) -> None:
    # El embebedor del servidor de pruebas pone la consulta en el eje 1: el del concurso.
    candidatos = await ctx.cliente.buscar_expedientes(ctx.documento_id, None, [], "concurso", ctx.agente)
    assert [c.id for c in candidatos] == ["EXP-002", "EXP-001"], f"candidatos: {[c.id for c in candidatos]}"
    assert abs(candidatos[0].puntuacion - 1.0) < 1e-6, f"similitud de EXP-002: {candidatos[0].puntuacion}"


async def describir_como_agente(ctx: Contexto) -> None:
    expedientes = await ctx.cliente.describir_expedientes(["EXP-001", "EXP-005"], ctx.agente)
    assert sorted(e.id for e in expedientes) == ["EXP-001", "EXP-005"], "el agente tiene que ver los dos"
    laboral = next(e for e in expedientes if e.id == "EXP-005")
    assert laboral.grupo == GRUPO_LABORAL, "grupo de EXP-005"


async def describir_como_persona(ctx: Contexto) -> None:
    expedientes = await ctx.cliente.describir_expedientes(["EXP-001", "EXP-005"], ctx.ana)
    assert [e.id for e in expedientes] == ["EXP-001"], f"Ana solo ve los suyos: {[e.id for e in expedientes]}"


async def archivar_como_agente(ctx: Contexto) -> None:
    await falla_con(
        ctx.cliente.archivar_documento(ctx.documento_id, "EXP-001", "demanda", ctx.agente), PermisoDenegado
    )


async def archivar_como_persona(ctx: Contexto) -> None:
    resultado = await ctx.cliente.archivar_documento(ctx.documento_id, "EXP-001", "demanda", ctx.ana)
    assert resultado == {"archivado": True, "ya_estaba": False}, f"resultado: {resultado}"
    fila = await documento_guardado(ctx.documento_id)
    assert fila["expediente_id"] == "EXP-001", "expediente en la base"
    assert fila["tipo_documento"] == "demanda", "tipo en la base"
    assert str(fila["archivado_por"]) == OID_ANA, "archivado_por en la base"


async def archivar_otra_vez(ctx: Contexto) -> None:
    resultado = await ctx.cliente.archivar_documento(ctx.documento_id, "EXP-001", "demanda", ctx.ana)
    assert resultado == {"archivado": True, "ya_estaba": True}, f"resultado: {resultado}"


async def archivar_en_otro_expediente(ctx: Contexto) -> None:
    # `ya_archivado_en_otro_expediente` es un error de herramienta, pero no un permiso denegado.
    await falla_con(
        ctx.cliente.archivar_documento(ctx.documento_id, "EXP-002", "demanda", ctx.ana), ErrorGestor
    )


async def token_no_valido(ctx: Contexto) -> None:
    await falla_con(ctx.cliente.leer_documento(ctx.documento_id, "token-no-valido"), ErrorGestor)


async def subir_a_la_bandeja(ctx: Contexto) -> None:
    # La misma petición que `_enviar_a_bandeja` de la API: multipart con el campo `archivo` y el OBO.
    async with httpx.AsyncClient() as http:
        respuesta = await http.post(
            f"{ctx.url}/bandeja",
            files={"archivo": ("demanda-subida.pdf", pdf_con_texto(TEXTO_DEMANDA), "application/pdf")},
            headers={"Authorization": f"Bearer {ctx.ana}"},
            timeout=PLAZO_BANDEJA_S,
        )
    assert respuesta.status_code == 201, f"código HTTP: {respuesta.status_code}"
    documento_id = str(uuid.UUID(respuesta.json()["documento_id"]))
    fila = await documento_guardado(documento_id)
    assert fila["estado"] == "bandeja", f"estado: {fila['estado']}"
    assert fila["nombre_archivo"] == "demanda-subida.pdf", "nombre del archivo en la base"
    assert fila["grupos_permitidos"] == [GRUPO_MERCANTIL], "los grupos salen del token de Ana"
    assert str(fila["subido_por"]) == OID_ANA, "subido_por en la base"
    assert fila["numeros_procedimiento"] == ["214/2026"], f"números: {fila['numeros_procedimiento']}"


# En orden: el archivo del agente se intenta antes que el de Ana, con el documento aún en la bandeja.
COMPROBACIONES: list[tuple[str, Comprobacion]] = [
    ("leer_documento como agente", leer_como_agente),
    ("leer_documento como persona del grupo", leer_como_persona_del_grupo),
    ("leer_documento como persona de otro grupo: PermisoDenegado", leer_como_persona_de_otro_grupo),
    ("buscar_expedientes con coincidencia exacta y filtro de grupos", buscar_con_coincidencia_exacta),
    ("buscar_expedientes por similitud", buscar_por_similitud),
    ("describir_expedientes como agente", describir_como_agente),
    ("describir_expedientes como persona", describir_como_persona),
    ("archivar_documento como agente: PermisoDenegado", archivar_como_agente),
    ("archivar_documento como persona con OBO", archivar_como_persona),
    ("archivar_documento otra vez: ya_estaba", archivar_otra_vez),
    ("archivar_documento en otro expediente: ErrorGestor", archivar_en_otro_expediente),
    ("token no válido: ErrorGestor", token_no_valido),
    ("POST /bandeja con httpx como la API: 201 y un uuid", subir_a_la_bandeja),
]


async def comprobar(url: str, clave: ClaveDePrueba) -> list[str]:
    """Ejecuta las comprobaciones y devuelve el nombre de las que fallan."""
    contexto = Contexto(
        url=url,
        cliente=ClienteGestorMCP(f"{url}/mcp"),
        documento_id=await cargar_datos(),
        agente=token_agente(clave),
        ana=token_persona(clave, OID_ANA, [GRUPO_MERCANTIL]),
        luis=token_persona(clave, OID_LUIS, [GRUPO_LABORAL]),
    )
    fallos = []
    for nombre, comprobacion in COMPROBACIONES:
        try:
            await comprobacion(contexto)
        except (AssertionError, ErrorGestor, PermisoDenegado, httpx.HTTPError, ValueError, KeyError) as exc:
            print(f"FALLA  {nombre}: {type(exc).__name__} {exc}")
            fallos.append(nombre)
        else:
            print(f"OK     {nombre}")
    return fallos


def main() -> int:
    if MARCA_BASE_DE_TEST not in urlparse(URL_TEST).path.lstrip("/"):
        raise SystemExit(
            "La prueba vacía las tablas: solo se ejecuta contra una base con «test» en el nombre"
        )
    clave = ClaveDePrueba()
    puerto = puerto_libre()
    url = f"http://127.0.0.1:{puerto}"
    with tempfile.TemporaryDirectory() as carpeta:
        log = Path(carpeta) / "gestor-ts.log"
        proceso = arrancar_gestor_ts(puerto, escribir_jwks(clave, Path(carpeta)), log)
        try:
            esperar_salud(proceso, url)
            fallos = asyncio.run(comprobar(url, clave))
        except Exception as exc:
            # De los errores ajenos solo el tipo: el de psycopg, por ejemplo, puede llevar la URL de la base.
            detalle = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            print(f"FALLA  preparación de la prueba: {detalle}")
            fallos = ["preparación"]
        finally:
            parar(proceso)
        if fallos:
            # El log del gestor no lleva tokens ni texto de documentos.
            print("\n--- log del gestor TS ---\n" + log.read_text(encoding="utf-8", errors="replace"))
    if fallos:
        print(f"\nInteroperabilidad en rojo: falla {', '.join(fallos)}.")
        return 1
    print(f"\nInteroperabilidad en verde: {len(COMPROBACIONES)} comprobaciones con el cliente Python real.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

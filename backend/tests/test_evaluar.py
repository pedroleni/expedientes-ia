"""Pruebas de la evaluación del agente: proponedor falso, sin red y con la base de test."""

import json

import pytest

import evaluar
from expedientes.agente.modelos import PropuestaLLM
from expedientes.gestor.repositorio import guardar_documento, insertar_expediente

GRUPO = "grupo-eval"
VECTOR = [1.0] + [0.0] * 767
NIF_1 = "B12345674"
NIF_2 = "A58818501"

EXPEDIENTES = [
    ("EXP-001", "214/2026", "Alfa S.L. contra Beta S.A.", NIF_1),
    ("EXP-002", "215/2026", "Gamma S.L. contra Delta S.A.", NIF_2),
]

TEXTO_1 = f"Procedimiento ordinario 214/2026\nAlfa S.L., con CIF {NIF_1}, presenta demanda por impago.\n"
TEXTO_2 = f"Procedimiento ordinario 215/2026\nGamma S.L., con CIF {NIF_2}, presenta demanda por impago.\n"
TEXTO_SIN_NUMERO = "Escrito de trámite sin referencia alguna a un procedimiento.\n"


async def _embeber(_texto: str) -> list[float]:
    return VECTOR


async def _preparar(pool, documentos: list[tuple[str, str]]) -> None:
    for id_, numero, titulo, nif in EXPEDIENTES:
        await insertar_expediente(
            pool,
            {
                "id": id_,
                "numero_procedimiento": numero,
                "titulo": titulo,
                "partes": [{"nombre": titulo, "nif": nif}],
                "grupo": GRUPO,
                "resumen": titulo,
            },
            VECTOR,
        )
    for archivo, texto in documentos:
        await guardar_documento(pool, archivo, b"%PDF-", texto, [GRUPO], "sistema")


class ProponedorPorArchivo:
    """Responde según el contenido del texto, como haría un modelo real."""

    def __init__(self, respuestas: dict[str, PropuestaLLM]):
        self._respuestas = respuestas

    async def proponer(self, texto, candidatos):
        for fragmento, propuesta in self._respuestas.items():
            if fragmento in texto:
                return propuesta
        return PropuestaLLM(expediente_id=None, tipo_documento="escrito", confianza=0.1, motivo="n", citas=[])


def _propuesta(expediente: str | None, tipo: str, cita: str, confianza: float = 0.95) -> PropuestaLLM:
    return PropuestaLLM(
        expediente_id=expediente, tipo_documento=tipo, confianza=confianza, motivo="m", citas=[cita]
    )


def _linea(archivo, esperado, tipo, revision) -> dict:
    return {
        "archivo": archivo,
        "expediente_esperado": esperado,
        "tipo_esperado": tipo,
        "debe_ir_a_revision": revision,
    }


async def test_metricas_con_proponedor_falso(pool):
    await _preparar(pool, [("a.pdf", TEXTO_1), ("b.pdf", TEXTO_2), ("c.pdf", TEXTO_SIN_NUMERO)])
    lineas = [
        _linea("a.pdf", "EXP-001", "demanda", False),
        _linea("b.pdf", "EXP-002", "sentencia", False),  # el tipo propuesto será demanda: fallo de tipo
        _linea("c.pdf", None, "escrito", True),
    ]
    proponedor = ProponedorPorArchivo(
        {
            "214/2026": _propuesta("EXP-001", "demanda", "Procedimiento ordinario 214/2026"),
            "215/2026": _propuesta("EXP-002", "demanda", "Procedimiento ordinario 215/2026"),
        }
    )

    resultado = await evaluar.evaluar(pool, lineas, proponedor, _embeber, umbral=0.9)

    metricas = resultado["metricas"]
    assert metricas["documentos"] == 3
    assert metricas["acierto_expediente"] == pytest.approx(1.0)
    assert metricas["acierto_tipo"] == pytest.approx(2 / 3, abs=1e-4)
    assert metricas["a_revision"] == pytest.approx(1 / 3, abs=1e-4)
    assert metricas["revision_correcta"] == pytest.approx(1.0)
    assert metricas["validados_erroneos"] == 0
    assert evaluar.codigo_salida(resultado) == 0
    por_archivo = {d["archivo"]: d for d in resultado["detalle"]}
    assert por_archivo["a.pdf"]["propuesto"] == "EXP-001"
    assert por_archivo["a.pdf"]["confianza"] == pytest.approx(0.95)
    assert por_archivo["a.pdf"]["validado"] is True
    assert "procedimiento_ausente" in por_archivo["c.pdf"]["motivos"]


async def test_validado_erroneo_hace_fallar(pool):
    # El texto lleva el número y el NIF de EXP-002, pero la etiqueta dice que es de EXP-001:
    # la validación lo da por bueno y es un error que no se puede tolerar.
    await _preparar(pool, [("a.pdf", TEXTO_2)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False)]
    proponedor = ProponedorPorArchivo({"215/2026": _propuesta("EXP-002", "demanda", "215/2026")})

    resultado = await evaluar.evaluar(pool, lineas, proponedor, _embeber, umbral=0.9)

    assert resultado["metricas"]["validados_erroneos"] == 1
    assert resultado["detalle"][0]["validado_erroneo"] is True
    assert evaluar.codigo_salida(resultado) == 1


async def test_escribe_resultado_con_fecha_modelo_y_proveedor(pool, tmp_path):
    await _preparar(pool, [("a.pdf", TEXTO_1)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False)]
    proponedor = ProponedorPorArchivo({"214/2026": _propuesta("EXP-001", "demanda", "214/2026")})

    resultado = await evaluar.evaluar(
        pool, lineas, proponedor, _embeber, umbral=0.9, proveedor="ollama", modelo="qwen2.5:7b"
    )
    destino = tmp_path / "resultado.json"
    evaluar.guardar(resultado, destino)

    guardado = json.loads(destino.read_text(encoding="utf-8"))
    assert guardado["proveedor"] == "ollama"
    assert guardado["modelo"] == "qwen2.5:7b"
    assert guardado["fecha"]
    assert guardado["detalle"][0]["archivo"] == "a.pdf"

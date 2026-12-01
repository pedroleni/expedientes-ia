"""Pruebas de la evaluación del agente: proponedor falso, sin red y con la base de test."""

import json

import pytest

import evaluar
from expedientes.agente.modelos import PropuestaLLM
from expedientes.agente.puertos import ErrorLLM
from expedientes.config import Ajustes
from expedientes.evaluacion.puerta import UmbralesPuerta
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


# --- Con juez -------------------------------------------------------------------------------

UMBRALES = UmbralesPuerta(justificados=0.9, max_datos_personales=0, concordancia=0.8, min_pares=2)


class JuezPorOrden:
    """Devuelve los veredictos configurados, uno por llamada, y recuerda lo que vio."""

    def __init__(self, respuestas):
        self._respuestas = iter(respuestas)
        self.casos = []

    async def juzgar(self, caso):
        self.casos.append(caso)
        return next(self._respuestas)


def _veredicto(**cambios):
    from tests.evaluacion.falsos import veredicto

    return veredicto(**cambios)


def _par(id_, sintetico=False, revisado=True, **cambios):
    from tests.evaluacion.falsos import CANDIDATO, PROPUESTA, TEXTO, etiqueta

    return evaluar.ParCalibracion(
        id=id_,
        caso=evaluar.CasoJuzgado(documento_texto=TEXTO, candidatos=[CANDIDATO], propuesta=PROPUESTA),
        etiqueta=etiqueta(revisado_por_persona=revisado, **cambios),
        sintetico=sintetico,
    )


def _config(juez, calibracion, nombres=()):
    return evaluar.ConfiguracionJuez(
        juez=juez,
        modelo="juez-falso",
        calibracion=calibracion,
        umbrales=UMBRALES,
        nombres_partes=list(nombres),
    )


async def _evaluar_con_juez(pool, juez, calibracion, nombres=()):
    await _preparar(pool, [("a.pdf", TEXTO_1)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False)]
    proponedor = ProponedorPorArchivo(
        {"214/2026": _propuesta("EXP-001", "demanda", "Procedimiento ordinario 214/2026")}
    )
    return await evaluar.evaluar(
        pool, lineas, proponedor, _embeber, umbral=0.9, juez=_config(juez, calibracion, nombres)
    )


async def test_sin_juez_el_resultado_no_trae_bloque_juez(pool):
    await _preparar(pool, [("a.pdf", TEXTO_1)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False)]
    proponedor = ProponedorPorArchivo({"214/2026": _propuesta("EXP-001", "demanda", "214/2026")})

    resultado = await evaluar.evaluar(pool, lineas, proponedor, _embeber, umbral=0.9)

    assert "juez" not in resultado


async def test_el_juez_recibe_el_texto_sin_nif_los_candidatos_y_las_citas_del_texto(pool):
    juez = JuezPorOrden([_veredicto(), _veredicto(), _veredicto()])
    calibracion = [_par("c1"), _par("c2")]

    await _evaluar_con_juez(pool, juez, calibracion)

    caso = juez.casos[0]
    assert NIF_1 not in caso.documento_texto and "[NIF]" in caso.documento_texto
    assert caso.candidatos[0].id in {"EXP-001", "EXP-002"}
    assert caso.propuesta.citas == ["Procedimiento ordinario 214/2026"]
    assert caso.propuesta.expediente_id == "EXP-001"


async def test_bloque_juez_con_modo_metricas_calibracion_y_veredictos(pool):
    juez = JuezPorOrden([_veredicto(), _veredicto(), _veredicto()])

    resultado = await _evaluar_con_juez(pool, juez, [_par("c1"), _par("c2", sintetico=True)])

    bloque = resultado["juez"]
    assert bloque["modelo"] == "juez-falso"
    assert bloque["metricas"]["juzgados"] == 1
    assert bloque["metricas"]["justificados_validados"] == 1.0
    assert bloque["metricas"]["justificados_todos"] == 1.0
    assert bloque["metricas"]["sin_propuesta_modelo"] == 0
    assert bloque["calibracion"]["pares"] == 2
    assert bloque["calibracion"]["sinteticos"] == 1
    assert bloque["calibracion"]["acuerdo_global"] == 1.0
    assert [(v["archivo"], v["estado"]) for v in bloque["veredictos"]] == [("a.pdf", "validado")]
    # Faltan casos de las dos clases en la calibración: la puerta solo informa y lo dice.
    assert bloque["modo"] == "solo_informe"
    assert any("dos clases" in aviso for aviso in bloque["avisos"])
    assert bloque["aprobada"] is True
    assert evaluar.codigo_salida(resultado) == 0


async def test_etiquetas_sin_revisar_dejan_el_juez_en_solo_informe(pool):
    juez = JuezPorOrden([_veredicto(), _veredicto(), _veredicto()])

    resultado = await _evaluar_con_juez(pool, juez, [_par("c1", revisado=False), _par("c2", revisado=False)])

    assert resultado["juez"]["modo"] == "solo_informe"
    assert any("no las ha revisado una persona" in aviso for aviso in resultado["juez"]["avisos"])


async def test_calibrado_el_juez_bloquea_y_el_codigo_de_salida_es_1(pool):
    # Dos pares con las dos clases y el juez coincide; el motivo del documento tiene datos personales.
    calibracion = [_par("c1", justificacion=2), _par("c2", datos_personales_en_motivo=True)]
    juez = JuezPorOrden(
        [
            _veredicto(datos_personales_en_motivo=True),
            _veredicto(justificacion=2),
            _veredicto(datos_personales_en_motivo=True),
        ]
    )

    resultado = await _evaluar_con_juez(pool, juez, calibracion)

    assert resultado["juez"]["modo"] == "bloqueante"
    assert resultado["juez"]["aprobada"] is False
    assert any("datos personales" in motivo for motivo in resultado["juez"]["motivos"])
    assert evaluar.codigo_salida(resultado) == 1


async def test_un_fallo_del_juez_no_cuenta_como_aprobado(pool):
    juez = JuezPorOrden([None, _veredicto(), _veredicto()])

    resultado = await _evaluar_con_juez(pool, juez, [_par("c1"), _par("c2")])

    assert resultado["juez"]["metricas"]["fallos_juez"] == 1
    assert resultado["juez"]["metricas"]["justificados_validados"] == 0.0
    assert resultado["juez"]["veredictos"] == [{"archivo": "a.pdf", "estado": "validado", "fallo_juez": True}]


async def test_una_nota_baja_en_un_documento_que_va_a_revision_no_bloquea(pool):
    # Calibrado y bloqueante. c.pdf no tiene número: la validación lo manda a revisión, y que el
    # juez tampoco vea justificado su motivo no hace fallar la puerta.
    await _preparar(pool, [("a.pdf", TEXTO_1), ("c.pdf", TEXTO_SIN_NUMERO)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False), _linea("c.pdf", None, "escrito", True)]
    proponedor = ProponedorPorArchivo(
        {"214/2026": _propuesta("EXP-001", "demanda", "Procedimiento ordinario 214/2026")}
    )
    calibracion = [_par("c1", justificacion=2), _par("c2", datos_personales_en_motivo=True)]
    juez = JuezPorOrden(
        [
            _veredicto(),
            _veredicto(justificacion=1),
            _veredicto(justificacion=2),
            _veredicto(datos_personales_en_motivo=True),
        ]
    )

    resultado = await evaluar.evaluar(
        pool, lineas, proponedor, _embeber, umbral=0.9, juez=_config(juez, calibracion)
    )

    bloque = resultado["juez"]
    assert bloque["modo"] == "bloqueante"
    assert bloque["aprobada"] is True
    assert [(v["archivo"], v["estado"]) for v in bloque["veredictos"]] == [
        ("a.pdf", "validado"),
        ("c.pdf", "a_revision"),
    ]
    assert bloque["metricas"]["justificados_validados"] == 1.0
    assert bloque["metricas"]["justificados_todos"] == 0.5
    assert evaluar.codigo_salida(resultado) == 0


async def test_el_resultado_guarda_el_despliegue_evaluado_y_el_del_juez_en_azure(monkeypatch, tmp_path):
    from expedientes import config, db
    from expedientes.agente import proponedor

    ajustes = Ajustes(
        _env_file=None,
        proveedor_ia="azure",
        azure_openai_endpoint="https://prueba.openai.azure.com",
        azure_openai_despliegue_chat="gpt-4.1-mini",
        azure_openai_despliegue_embeddings="text-embedding-3-small",
        azure_openai_despliegue_juez="gpt-4.1",
        modelo_llm="qwen2.5:7b",
    )
    recibido = {}

    class PoolFalso:
        async def close(self):
            return None

    async def crear_pool_falso(url):
        return PoolFalso()

    async def evaluar_falso(pool, etiquetas, proponedor_, embeber, **opciones):
        recibido.update(opciones)
        return {"modelo": opciones["modelo"], "metricas": {"validados_erroneos": 0}}

    monkeypatch.setattr(config, "obtener_ajustes", lambda: ajustes)
    monkeypatch.setattr(db, "crear_pool", crear_pool_falso)
    monkeypatch.setattr(proponedor, "crear_proponedor", lambda _ajustes: object())
    monkeypatch.setattr(evaluar, "evaluar", evaluar_falso)
    destino = tmp_path / "resultado.json"

    await evaluar._ejecutar(destino, True, evaluar.CALIBRACION)

    assert json.loads(destino.read_text(encoding="utf-8"))["modelo"] == "gpt-4.1-mini"
    assert recibido["proveedor"] == "azure"
    assert recibido["juez"].modelo == "gpt-4.1"


async def test_la_razon_guardada_no_lleva_nif_ni_nombres_de_partes(pool):
    razon = f"Coinciden 214/2026 y Alfa S.L., con CIF {NIF_1}."
    juez = JuezPorOrden([_veredicto(razon=razon), _veredicto(), _veredicto()])

    resultado = await _evaluar_con_juez(pool, juez, [_par("c1"), _par("c2")], nombres=["Alfa S.L.", "Alfa"])

    guardada = resultado["juez"]["veredictos"][0]["razon"]
    assert guardada == "Coinciden 214/2026 y [PARTE], con CIF [NIF]."
    assert "Procedimiento ordinario" not in json.dumps(resultado["juez"])


async def test_sin_propuesta_del_modelo_no_se_juzga_y_se_cuenta_aparte(pool):
    class ProponedorCaido:
        async def proponer(self, texto, candidatos):
            raise ErrorLLM("sin respuesta")

    await _preparar(pool, [("a.pdf", TEXTO_1)])
    lineas = [_linea("a.pdf", "EXP-001", "demanda", False)]
    juez = JuezPorOrden([_veredicto(), _veredicto()])

    resultado = await evaluar.evaluar(
        pool, lineas, ProponedorCaido(), _embeber, umbral=0.9, juez=_config(juez, [_par("c1"), _par("c2")])
    )

    metricas = resultado["juez"]["metricas"]
    assert metricas["sin_propuesta_modelo"] == 1
    assert metricas["juzgados"] == 0
    assert len(juez.casos) == 2  # solo los dos de la calibración
    assert resultado["juez"]["veredictos"] == []


def test_leer_calibracion_trae_caso_etiqueta_y_marca_de_sintetico(tmp_path):
    from tests.evaluacion.falsos import CANDIDATO, PROPUESTA, TEXTO, etiqueta

    linea = {
        "id": "x",
        "sintetico": True,
        "documento_texto": TEXTO,
        "candidatos": [{"id": CANDIDATO.id, "numero_procedimiento": "512/2025", "titulo": CANDIDATO.titulo}],
        "propuesta": {**PROPUESTA.model_dump(), "citas": PROPUESTA.citas},
        "etiqueta": etiqueta(revisado_por_persona=False).model_dump(),
    }
    ruta = tmp_path / "c.jsonl"
    ruta.write_text(json.dumps(linea) + "\n", encoding="utf-8")

    pares = evaluar.leer_calibracion(ruta)

    assert pares[0].id == "x" and pares[0].sintetico is True
    assert pares[0].etiqueta.revisado_por_persona is False
    assert "[NIF]" in pares[0].caso.documento_texto


def test_imprime_los_umbrales_que_se_aplican_en_una_linea(capsys):
    ajustes = Ajustes(_env_file=None, juez_umbral_justificados=0.75, juez_min_pares=7, umbral_confianza=0.85)

    evaluar._imprimir_umbrales(ajustes)

    linea = capsys.readouterr().err.strip()
    assert "\n" not in linea
    assert "JUEZ_UMBRAL_JUSTIFICADOS=0.75" in linea
    assert "JUEZ_MAX_DATOS_PERSONALES=0" in linea
    assert "JUEZ_UMBRAL_CONCORDANCIA=0.8" in linea
    assert "JUEZ_MIN_PARES=7" in linea
    assert "UMBRAL_CONFIANZA=0.85" in linea

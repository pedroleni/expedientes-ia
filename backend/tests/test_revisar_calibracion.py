"""Revisión de las etiquetas de calibración y estado del fichero versionado."""

import json

import pytest

import evaluar
import revisar_calibracion
from expedientes.evaluacion.concordancia import concordancia
from expedientes.evaluacion.puerta import UmbralesPuerta, evaluar_puerta


def _par(id_: str, **etiqueta) -> dict:
    return {
        "id": id_,
        "documento_texto": "Procedimiento 1/2026",
        "candidatos": [{"id": "EXP-1", "numero_procedimiento": "1/2026", "titulo": "A contra B"}],
        "propuesta": {
            "expediente_id": "EXP-1",
            "tipo_documento": "demanda",
            "confianza": 0.9,
            "motivo": "m",
            "citas": ["c"],
        },
        "etiqueta": {
            "razon": "r",
            "justificacion": 4,
            "citas_relevantes": 4,
            "tipo_coherente": True,
            "datos_personales_en_motivo": False,
            "revisado_por_persona": False,
            **etiqueta,
        },
    }


def _entrada(respuestas: list[str]):
    cola = iter(respuestas)
    return lambda _pregunta: next(cola)


def _revisar(pares, respuestas):
    guardados = []
    resultado = revisar_calibracion.revisar(pares, guardados.append, _entrada(respuestas), lambda _t: None)
    return resultado, guardados


def test_aceptar_marca_el_par_como_revisado_y_guarda():
    pares = [_par("a")]

    (revisados, completa), guardados = _revisar(pares, ["s"])

    assert (revisados, completa) == (1, True)
    assert pares[0]["etiqueta"]["revisado_por_persona"] is True
    assert pares[0]["etiqueta"]["justificacion"] == 4
    assert len(guardados) == 1


def test_corregir_cambia_los_campos_y_conserva_con_intro():
    pares = [_par("a")]

    # n; justificación 2; citas Intro; tipo n; datos s; razón nueva
    _revisar(pares, ["n", "2", "", "n", "s", "otra razón"])

    etiqueta = pares[0]["etiqueta"]
    assert (etiqueta["justificacion"], etiqueta["citas_relevantes"]) == (2, 4)
    assert (etiqueta["tipo_coherente"], etiqueta["datos_personales_en_motivo"]) == (False, True)
    assert etiqueta["razon"] == "otra razón"
    assert etiqueta["revisado_por_persona"] is True


def test_un_valor_invalido_se_vuelve_a_pedir():
    pares = [_par("a")]

    _revisar(pares, ["x", "n", "9", "3", "", "", "", ""])

    assert pares[0]["etiqueta"]["justificacion"] == 3


def test_salir_deja_el_resto_sin_revisar_y_los_revisados_no_se_vuelven_a_pedir():
    pares = [_par("a"), _par("b"), _par("c", revisado_por_persona=True)]

    (revisados, completa), _ = _revisar(pares, ["s", "q"])

    assert (revisados, completa) == (1, False)
    assert [p["etiqueta"]["revisado_por_persona"] for p in pares] == [True, False, True]


def test_main_escribe_el_fichero(tmp_path, monkeypatch):
    ruta = tmp_path / "c.jsonl"
    ruta.write_text(json.dumps(_par("a")) + "\n", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _p: "s")

    assert revisar_calibracion.main(["--ruta", str(ruta)]) == 0

    assert json.loads(ruta.read_text(encoding="utf-8"))["etiqueta"]["revisado_por_persona"] is True


# --- El fichero versionado -------------------------------------------------------------------


@pytest.fixture(scope="module")
def pares():
    return evaluar.leer_calibracion()


def test_la_calibracion_cubre_los_doce_documentos_y_los_sinteticos(pares):
    reales = [p.id for p in pares if not p.sintetico]
    etiquetados = [
        json.loads(linea)["archivo"].removesuffix(".pdf")
        for linea in evaluar.ETIQUETAS.read_text().splitlines()
    ]

    assert reales == etiquetados
    assert 6 <= sum(p.sintetico for p in pares) <= 8


def test_las_etiquetas_propuestas_no_estan_revisadas(pares):
    assert not any(p.etiqueta.revisado_por_persona for p in pares)


def test_la_calibracion_tiene_las_dos_clases_en_los_criterios_que_bloquean(pares):
    justificaciones = {p.etiqueta.justificacion >= 4 for p in pares}
    datos = {p.etiqueta.datos_personales_en_motivo for p in pares}

    assert justificaciones == {True, False}
    assert datos == {True, False}


def test_con_las_etiquetas_sin_revisar_la_puerta_solo_informa_y_lo_dice(pares):
    veredictos = [p.etiqueta for p in pares]
    acuerdo = concordancia(veredictos, [p.etiqueta for p in pares])
    umbrales = UmbralesPuerta(justificados=0.9, max_datos_personales=0, concordancia=0.8, min_pares=10)

    puerta = evaluar_puerta({"validados_erroneos": 0}, [], acuerdo, umbrales)

    assert puerta.modo == "solo_informe"
    assert "no las ha revisado una persona" in puerta.avisos[0]


def test_la_calibracion_no_trae_los_nif_de_los_expedientes():
    nifs = [
        parte["nif"]
        for e in json.loads(evaluar.EXPEDIENTES.read_text(encoding="utf-8"))
        for parte in e["partes"]
    ]
    texto = evaluar.CALIBRACION.read_text(encoding="utf-8")

    assert nifs
    assert not [nif for nif in nifs if nif in texto]

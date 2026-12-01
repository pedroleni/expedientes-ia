"""Lo que se oculta de la razón del juez antes de guardarla."""

import json

from expedientes.evaluacion.ocultar import MARCA_PARTE, nombres_de_partes, ocultar_datos

EXPEDIENTES = [
    {
        "id": "EXP-1",
        "partes": [
            {"nombre": "Nordelia S.L.", "nif": "B48172530"},
            {"nombre": "Marta Quintanilla Soler", "nif": "12345678Z"},
        ],
    }
]


def _nombres(tmp_path):
    ruta = tmp_path / "expedientes.json"
    ruta.write_text(json.dumps(EXPEDIENTES), encoding="utf-8")
    return nombres_de_partes(ruta)


def test_los_nombres_van_con_y_sin_forma_juridica_y_los_largos_primero(tmp_path):
    nombres = _nombres(tmp_path)

    assert {"Nordelia S.L.", "Nordelia", "Marta Quintanilla Soler", "Quintanilla", "Soler"} <= set(nombres)
    assert nombres.index("Nordelia S.L.") < nombres.index("Nordelia")


def test_sustituye_las_partes_sin_distinguir_mayusculas(tmp_path):
    texto = "Coinciden NORDELIA S.L. y la letrada de Quintanilla."

    esperado = f"Coinciden {MARCA_PARTE} y la letrada de {MARCA_PARTE}."
    assert ocultar_datos(texto, _nombres(tmp_path)) == esperado


def test_solo_sustituye_palabras_enteras(tmp_path):
    texto = "Una martalena y un resoler, no Soler."
    assert ocultar_datos(texto, _nombres(tmp_path)) == f"Una martalena y un resoler, no {MARCA_PARTE}."


def test_enmascara_los_nif(tmp_path):
    assert ocultar_datos("El CIF B12345674 coincide", _nombres(tmp_path)) == "El CIF [NIF] coincide"


def test_no_toca_lo_que_no_es_una_parte(tmp_path):
    texto = "Coincide el número 214/2026 de EXP-001."

    assert ocultar_datos(texto, _nombres(tmp_path)) == texto


def test_con_los_datos_reales_no_queda_ningun_nombre_de_parte():
    import evaluar

    nombres = nombres_de_partes(evaluar.EXPEDIENTES)
    razon = ocultar_datos("Tecnoplaya Instalaciones S.L. demanda a Marítima Ribeira", nombres)

    assert "Tecnoplaya" not in razon and "Ribeira" not in razon


def test_quita_los_caracteres_de_control_y_conserva_tabuladores_y_saltos_de_linea(tmp_path):
    texto = "no da el n\x18amero\x13 de\x00 procedimiento\x7f:\tuno\ny dos\x0b\x1f."

    assert ocultar_datos(texto, _nombres(tmp_path)) == "no da el namero de procedimiento:\tuno\ny dos."

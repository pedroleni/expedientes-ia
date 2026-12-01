"""Puerta de la evaluación: lo determinista siempre bloquea; el juez, solo si está calibrado."""

import pytest

from expedientes.config import Ajustes
from expedientes.evaluacion.concordancia import concordancia
from expedientes.evaluacion.juez import Juez
from expedientes.evaluacion.puerta import UmbralesPuerta, evaluar_puerta

from .falsos import JuezFalso, caso, etiqueta, veredicto

UMBRALES = UmbralesPuerta(justificados=0.9, max_datos_personales=0, concordancia=0.8)
SIN_ERRORES = {"documentos": 10, "validados_erroneos": 0}
CON_ERRORES = {"documentos": 10, "validados_erroneos": 1}
# Diez veredictos buenos: el 100 % justificados y ninguno con datos personales.
BUENOS = [veredicto()] * 10
CALIBRADO = concordancia([veredicto()] * 5, [etiqueta()] * 5)
# El juez dice «datos personales» donde la persona no los ve en dos de cinco casos: acuerdo 0,6.
DESCALIBRADO = concordancia(
    [veredicto(datos_personales_en_motivo=True)] * 2 + [veredicto()] * 3, [etiqueta()] * 5
)
SIN_REVISAR = concordancia([veredicto()] * 5, [etiqueta(revisado_por_persona=False)] * 5)


def test_aprobada_con_el_juez_calibrado_y_todo_en_verde():
    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, CALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "bloqueante"
    assert resultado.motivos == []
    assert resultado.metricas_juez.justificados == 1.0


@pytest.mark.parametrize("calibracion", [CALIBRADO, DESCALIBRADO], ids=["bloqueante", "solo_informe"])
def test_falla_por_validados_erroneos_en_cualquier_modo(calibracion):
    resultado = evaluar_puerta(CON_ERRORES, BUENOS, calibracion, UMBRALES)

    assert not resultado.aprobada
    assert any("validados erróneos" in motivo for motivo in resultado.motivos)


def test_falla_si_los_justificados_bajan_del_umbral():
    # 8 de 10 con nota de 4 o más: 80 % frente a un umbral del 90 %.
    veredictos = [veredicto(justificacion=4)] * 8 + [veredicto(justificacion=3)] * 2

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.justificados == 0.8
    assert any("justificados" in motivo for motivo in resultado.motivos)


def test_justo_en_el_umbral_de_justificados_aprueba():
    veredictos = [veredicto()] * 9 + [veredicto(justificacion=2)]

    assert evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES).aprobada


def test_falla_por_un_solo_motivo_con_datos_personales():
    veredictos = [veredicto()] * 9 + [veredicto(datos_personales_en_motivo=True)]

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.con_datos_personales == 1
    assert any("datos personales" in motivo for motivo in resultado.motivos)


async def test_un_juez_falso_que_devuelve_none_cuenta_como_fallo_y_no_aprueba():
    juez: Juez = JuezFalso([veredicto()] * 9 + [None])
    veredictos = [await juez.juzgar(caso()) for _ in range(10)]

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.fallos_juez == 1
    # El fallo tampoco cuenta como justificado: 9 de 10.
    assert resultado.metricas_juez.justificados == 0.9
    assert any("fallo del juez" in motivo for motivo in resultado.motivos)


def test_sin_veredictos_el_juez_no_aprueba():
    resultado = evaluar_puerta(SIN_ERRORES, [], CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.justificados is None


def test_con_concordancia_baja_pasa_a_solo_informe_y_no_bloquea_por_el_juez():
    veredictos = [veredicto(justificacion=1, datos_personales_en_motivo=True), None] * 5

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, DESCALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "solo_informe"
    assert resultado.motivos == []
    assert any("datos_personales_en_motivo" in aviso and "0.6" in aviso for aviso in resultado.avisos)
    # Lo que habría bloqueado queda en los avisos, sin bloquear.
    assert any("justificados" in aviso for aviso in resultado.avisos)
    assert any("datos personales" in aviso for aviso in resultado.avisos)
    assert any("fallo del juez" in aviso for aviso in resultado.avisos)


def test_con_concordancia_baja_lo_determinista_sigue_bloqueando():
    resultado = evaluar_puerta(CON_ERRORES, BUENOS, DESCALIBRADO, UMBRALES)

    assert resultado.modo == "solo_informe"
    assert not resultado.aprobada
    assert len(resultado.motivos) == 1


def test_con_etiquetas_sin_revisar_pasa_a_solo_informe_y_lo_dice():
    veredictos = [veredicto(datos_personales_en_motivo=True)] * 10

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, SIN_REVISAR, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "solo_informe"
    assert any("revisado una persona" in aviso for aviso in resultado.avisos)


def test_sin_calibracion_pasa_a_solo_informe():
    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, concordancia([], []), UMBRALES)

    assert resultado.modo == "solo_informe"


def test_los_umbrales_salen_de_los_ajustes(monkeypatch):
    monkeypatch.setenv("JUEZ_UMBRAL_JUSTIFICADOS", "1.01")
    monkeypatch.setenv("JUEZ_MAX_DATOS_PERSONALES", "2")
    monkeypatch.setenv("JUEZ_UMBRAL_CONCORDANCIA", "0.95")

    umbrales = UmbralesPuerta.desde_ajustes(Ajustes(_env_file=None))

    assert umbrales == UmbralesPuerta(justificados=1.01, max_datos_personales=2, concordancia=0.95)
    # Con un umbral imposible la puerta no aprueba nunca: así se prueba que para el despliegue.
    assert not evaluar_puerta(SIN_ERRORES, BUENOS, CALIBRADO, umbrales).aprobada


def test_los_umbrales_por_defecto():
    assert UmbralesPuerta.desde_ajustes(Ajustes(_env_file=None)) == UMBRALES

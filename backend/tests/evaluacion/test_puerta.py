"""Puerta de la evaluación: lo determinista siempre bloquea; el juez, solo si está calibrado."""

import pytest
from pydantic import ValidationError

from expedientes.config import Ajustes
from expedientes.evaluacion.concordancia import concordancia
from expedientes.evaluacion.juez import Juez
from expedientes.evaluacion.puerta import DocumentoJuzgado, UmbralesPuerta, evaluar_puerta
from expedientes.evaluacion.rubrica import Veredicto

from .falsos import JuezFalso, caso, etiqueta, veredicto


def validados(veredictos: list[Veredicto | None]) -> list[DocumentoJuzgado]:
    """Veredictos de documentos que la validación determinista dio por buenos."""
    return [DocumentoJuzgado(estado="validado", veredicto=v) for v in veredictos]


def a_revision(veredictos: list[Veredicto | None]) -> list[DocumentoJuzgado]:
    """Veredictos de documentos que la validación mandó a revisión humana."""
    return [DocumentoJuzgado(estado="a_revision", veredicto=v) for v in veredictos]


UMBRALES = UmbralesPuerta(justificados=0.9, max_datos_personales=0, concordancia=0.8, min_pares=10)
SIN_ERRORES = {"documentos": 10, "validados_erroneos": 0}
CON_ERRORES = {"documentos": 10, "validados_erroneos": 1}
# Diez veredictos buenos: el 100 % justificados y ninguno con datos personales.
BUENOS = validados([veredicto()] * 10)
# Diez pares con las dos clases en los criterios que bloquean: un motivo sin justificar y otro con
# datos personales. Las citas y el tipo no varían, y no hace falta: esos criterios no bloquean.
CASOS = [{}] * 8 + [{"justificacion": 2}, {"datos_personales_en_motivo": True}]
CALIBRADO = concordancia([veredicto(**c) for c in CASOS], [etiqueta(**c) for c in CASOS])
# El juez ve datos personales donde la persona no en tres casos: acuerdo 0,7.
DESCALIBRADO = concordancia(
    [veredicto(**c) for c in [{}] * 5 + [{"datos_personales_en_motivo": True}] * 3 + CASOS[8:]],
    [etiqueta(**c) for c in CASOS],
)
SIN_REVISAR = concordancia(
    [veredicto(**c) for c in CASOS], [etiqueta(revisado_por_persona=False, **c) for c in CASOS]
)


def test_aprobada_con_el_juez_calibrado_y_todo_en_verde():
    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, CALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "bloqueante"
    assert resultado.motivos == []
    assert resultado.avisos == []
    assert resultado.metricas_juez.justificados_validados == 1.0


@pytest.mark.parametrize("calibracion", [CALIBRADO, DESCALIBRADO], ids=["bloqueante", "solo_informe"])
def test_falla_por_validados_erroneos_en_cualquier_modo(calibracion):
    resultado = evaluar_puerta(CON_ERRORES, BUENOS, calibracion, UMBRALES)

    assert not resultado.aprobada
    assert any("validados erróneos" in motivo for motivo in resultado.motivos)


def test_falla_si_los_justificados_entre_los_validados_bajan_del_umbral():
    # 8 de 10 validados con nota de 4 o más: 80 % frente a un umbral del 90 %.
    veredictos = validados([veredicto(justificacion=4)] * 8 + [veredicto(justificacion=3)] * 2)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.justificados_validados == 0.8
    assert any("validadas" in motivo and "80.0%" in motivo for motivo in resultado.motivos)


def test_una_nota_baja_en_un_documento_validado_hace_fallar():
    # Los que van a revisión están todos bien; entre los validados, 4 de 5 (80 %).
    veredictos = validados([veredicto()] * 4 + [veredicto(justificacion=2)]) + a_revision([veredicto()] * 5)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.justificados_validados == 0.8
    assert resultado.metricas_juez.justificados_todos == 0.9


def test_una_nota_baja_en_un_documento_que_va_a_revision_no_hace_fallar():
    # La validación ya frenó esos documentos: que el juez tampoco vea el motivo justificado es
    # coincidir con el código, no un fallo del agente.
    veredictos = BUENOS + a_revision([veredicto(justificacion=2)] * 4)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "bloqueante"
    assert resultado.metricas_juez.justificados_validados == 1.0
    # Sobre todos se sigue informando, pero no decide: 10 de 14.
    assert resultado.metricas_juez.justificados_todos == 0.7143
    assert resultado.metricas_juez.validados_juzgados == 10


def test_justo_en_el_umbral_de_justificados_aprueba():
    veredictos = validados([veredicto()] * 9 + [veredicto(justificacion=2)])

    assert evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES).aprobada


def test_los_justificados_se_comparan_sin_redondear():
    # 2 de 3 es 0,66666…: se informa 0,6667, pero no llega a un umbral de 0,66667.
    veredictos = validados([veredicto(), veredicto(), veredicto(justificacion=1)])
    umbrales = UMBRALES.model_copy(update={"justificados": 0.66667})

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, umbrales)

    assert resultado.metricas_juez.justificados_validados == 0.6667
    assert not resultado.aprobada


def test_sin_propuestas_validadas_los_justificados_no_aplican_y_se_avisa():
    veredictos = a_revision([veredicto(justificacion=1)] * 3)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "bloqueante"
    assert resultado.metricas_juez.justificados_validados is None
    assert resultado.metricas_juez.justificados_todos == 0.0
    assert any("no aplica" in aviso for aviso in resultado.avisos)


def test_falla_por_un_solo_motivo_con_datos_personales():
    veredictos = validados([veredicto()] * 9 + [veredicto(datos_personales_en_motivo=True)])

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.con_datos_personales == 1
    assert any("datos personales" in motivo for motivo in resultado.motivos)


def test_los_datos_personales_cuentan_tambien_en_un_documento_que_va_a_revision():
    # El motivo se guarda y se enseña a la persona sea cual sea su estado.
    veredictos = BUENOS + a_revision([veredicto(datos_personales_en_motivo=True)])

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.con_datos_personales == 1
    assert any("datos personales" in motivo for motivo in resultado.motivos)


def test_un_fallo_del_juez_en_un_documento_que_va_a_revision_tambien_bloquea():
    resultado = evaluar_puerta(SIN_ERRORES, BUENOS + a_revision([None]), CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.fallos_juez == 1
    assert resultado.metricas_juez.justificados_validados == 1.0


async def test_un_juez_falso_que_devuelve_none_cuenta_como_fallo_y_no_aprueba():
    juez: Juez = JuezFalso([veredicto()] * 9 + [None])
    veredictos = validados([await juez.juzgar(caso()) for _ in range(10)])

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.fallos_juez == 1
    # El fallo tampoco cuenta como justificado: 9 de 10.
    assert resultado.metricas_juez.justificados_validados == 0.9
    assert any("fallo del juez" in motivo for motivo in resultado.motivos)


def test_sin_veredictos_el_juez_no_aprueba():
    resultado = evaluar_puerta(SIN_ERRORES, [], CALIBRADO, UMBRALES)

    assert not resultado.aprobada
    assert resultado.metricas_juez.justificados_validados is None
    assert resultado.metricas_juez.justificados_todos is None


def test_con_concordancia_baja_pasa_a_solo_informe_y_no_bloquea_por_el_juez():
    veredictos = validados([veredicto(justificacion=1, datos_personales_en_motivo=True), None] * 5)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, DESCALIBRADO, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "solo_informe"
    assert resultado.motivos == []
    assert any("datos_personales_en_motivo" in aviso and "0.7" in aviso for aviso in resultado.avisos)
    # Lo que habría bloqueado queda en los avisos, sin bloquear.
    assert any("justificados" in aviso for aviso in resultado.avisos)
    assert any("datos personales" in aviso for aviso in resultado.avisos)
    assert any("fallo del juez" in aviso for aviso in resultado.avisos)


def test_la_concordancia_se_compara_sin_redondear():
    # El tipo coincide en 2 de 3 (0,66666…): se informa 0,6667, pero no llega a 0,66667.
    casos = [{}, {"justificacion": 2}, {"datos_personales_en_motivo": True}]
    veredictos = [veredicto(tipo_coherente=False)] + [veredicto(**c) for c in casos[1:]]
    calibracion = concordancia(veredictos, [etiqueta(**c) for c in casos])
    umbrales = UMBRALES.model_copy(update={"concordancia": 0.66667, "min_pares": 3})

    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, calibracion, umbrales)

    assert calibracion["criterios"]["tipo_coherente"]["acuerdo"] == 0.6667
    assert resultado.modo == "solo_informe"


def test_con_concordancia_baja_lo_determinista_sigue_bloqueando():
    resultado = evaluar_puerta(CON_ERRORES, BUENOS, DESCALIBRADO, UMBRALES)

    assert resultado.modo == "solo_informe"
    assert not resultado.aprobada
    assert len(resultado.motivos) == 1


def test_con_etiquetas_sin_revisar_pasa_a_solo_informe_y_lo_dice():
    veredictos = validados([veredicto(datos_personales_en_motivo=True)] * 10)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, SIN_REVISAR, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "solo_informe"
    assert any("revisado una persona" in aviso for aviso in resultado.avisos)


def test_con_menos_pares_revisados_que_el_minimo_pasa_a_solo_informe():
    casos = CASOS[1:]
    calibracion = concordancia([veredicto(**c) for c in casos], [etiqueta(**c) for c in casos])
    veredictos = validados([veredicto(datos_personales_en_motivo=True)] * 10)

    resultado = evaluar_puerta(SIN_ERRORES, veredictos, calibracion, UMBRALES)

    assert resultado.aprobada
    assert resultado.modo == "solo_informe"
    assert any("9 pares" in aviso and "al menos 10" in aviso for aviso in resultado.avisos)


@pytest.mark.parametrize(
    ("criterio", "casos"),
    [
        ("datos_personales_en_motivo", [{}] * 9 + [{"justificacion": 2}]),
        ("justificacion", [{}] * 9 + [{"datos_personales_en_motivo": True}]),
    ],
)
def test_sin_las_dos_clases_en_un_criterio_que_bloquea_pasa_a_solo_informe(criterio, casos):
    # Juez y persona coinciden en todo, pero la calibración no tiene ningún caso positivo (o
    # negativo) en ese criterio: no se sabe si el juez lo detecta. La kappa sale None.
    calibracion = concordancia([veredicto(**c) for c in casos], [etiqueta(**c) for c in casos])

    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, calibracion, UMBRALES)

    assert calibracion["criterios"][criterio]["kappa"] is None
    assert resultado.modo == "solo_informe"
    assert any(f"no tiene casos de las dos clases en {criterio}" in aviso for aviso in resultado.avisos)


def test_sin_las_dos_clases_en_las_etiquetas_pasa_a_solo_informe_aunque_haya_kappa():
    # La persona nunca marca datos personales y el juez una vez sí: hay kappa (0), no dos clases.
    casos = [{}] * 9 + [{"justificacion": 2}]
    veredictos = [veredicto(**c) for c in casos[:8]] + [veredicto(datos_personales_en_motivo=True)]
    veredictos.append(veredicto(justificacion=2))
    calibracion = concordancia(veredictos, [etiqueta(**c) for c in casos])
    umbrales = UMBRALES.model_copy(update={"concordancia": 0.5})

    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, calibracion, umbrales)

    assert calibracion["criterios"]["datos_personales_en_motivo"]["kappa"] == 0.0
    assert resultado.modo == "solo_informe"


def test_sin_calibracion_pasa_a_solo_informe():
    resultado = evaluar_puerta(SIN_ERRORES, BUENOS, concordancia([], []), UMBRALES)

    assert resultado.modo == "solo_informe"


def test_los_umbrales_salen_de_los_ajustes(monkeypatch):
    monkeypatch.setenv("JUEZ_UMBRAL_JUSTIFICADOS", "1.01")
    monkeypatch.setenv("JUEZ_MAX_DATOS_PERSONALES", "2")
    monkeypatch.setenv("JUEZ_UMBRAL_CONCORDANCIA", "0.95")
    monkeypatch.setenv("JUEZ_MIN_PARES", "12")

    umbrales = UmbralesPuerta.desde_ajustes(Ajustes(_env_file=None))

    assert umbrales == UmbralesPuerta(
        justificados=1.01, max_datos_personales=2, concordancia=0.95, min_pares=12
    )
    # Con un umbral imposible la puerta no aprueba nunca: así se prueba que para el despliegue.
    umbral_imposible = umbrales.model_copy(update={"concordancia": 0.8, "min_pares": 10})
    assert not evaluar_puerta(SIN_ERRORES, BUENOS, CALIBRADO, umbral_imposible).aprobada


def test_los_umbrales_por_defecto():
    assert UmbralesPuerta.desde_ajustes(Ajustes(_env_file=None)) == UMBRALES


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("JUEZ_UMBRAL_JUSTIFICADOS", "-0.1"),
        ("JUEZ_MAX_DATOS_PERSONALES", "-1"),
        ("JUEZ_UMBRAL_CONCORDANCIA", "-0.1"),
        ("JUEZ_UMBRAL_CONCORDANCIA", "1.1"),
        ("JUEZ_MIN_PARES", "0"),
    ],
)
def test_un_umbral_fuera_de_rango_es_un_error_de_configuracion(monkeypatch, variable, valor):
    monkeypatch.setenv(variable, valor)

    with pytest.raises(ValidationError):
        Ajustes(_env_file=None)

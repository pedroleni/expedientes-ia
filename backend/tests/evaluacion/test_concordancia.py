"""Concordancia entre el juez y las etiquetas de una persona, con casos de resultado conocido."""

import pytest

from expedientes.evaluacion.concordancia import CRITERIOS, concordancia

from .falsos import etiqueta, veredicto


def _acuerdo_y_kappa(resultado, criterio: str) -> tuple[float | None, float | None]:
    return resultado["criterios"][criterio]["acuerdo"], resultado["criterios"][criterio]["kappa"]


def test_acuerdo_total_con_las_dos_clases_da_kappa_1():
    veredictos = [veredicto(), veredicto(justificacion=2, citas_relevantes=1, tipo_coherente=False)]
    etiquetas = [etiqueta(), etiqueta(justificacion=1, citas_relevantes=3, tipo_coherente=False)]

    resultado = concordancia(veredictos, etiquetas)

    for criterio in ("justificacion", "citas_relevantes", "tipo_coherente"):
        assert _acuerdo_y_kappa(resultado, criterio) == (1.0, 1.0)
        assert resultado["criterios"][criterio]["coincidencias"] == 2
    assert resultado["acuerdo_global"] == 1.0


def test_ejemplo_clasico_de_kappa_de_cohen():
    # Tabla 2x2 de referencia: 20 sí-sí, 5 sí-no, 10 no-sí y 15 no-no; acuerdo 0,7 y kappa 0,4.
    juez = [5] * 20 + [5] * 5 + [2] * 10 + [2] * 15
    persona = [5] * 20 + [2] * 5 + [5] * 10 + [2] * 15

    resultado = concordancia(
        [veredicto(justificacion=nota) for nota in juez], [etiqueta(justificacion=nota) for nota in persona]
    )

    assert _acuerdo_y_kappa(resultado, "justificacion") == (0.7, 0.4)
    assert resultado["criterios"]["justificacion"]["coincidencias"] == 35
    assert resultado["acuerdo_minimo"] == 0.7
    assert resultado["acuerdo_global"] == 0.925


@pytest.mark.parametrize(
    ("nota_juez", "nota_persona", "acuerdo"),
    [(4, 5, 1.0), (5, 4, 1.0), (3, 4, 0.0), (4, 3, 0.0), (1, 3, 1.0)],
)
def test_las_notas_se_binarizan_con_aprobado_desde_4(nota_juez, nota_persona, acuerdo):
    resultado = concordancia(
        [veredicto(citas_relevantes=nota_juez)], [etiqueta(citas_relevantes=nota_persona)]
    )

    assert resultado["criterios"]["citas_relevantes"]["acuerdo"] == acuerdo


def test_sin_variacion_no_da_para_kappa_ni_tiene_las_dos_clases():
    resultado = concordancia([veredicto()] * 3, [etiqueta()] * 3)

    for criterio in CRITERIOS:
        assert _acuerdo_y_kappa(resultado, criterio) == (1.0, None)
        assert resultado["criterios"][criterio]["dos_clases"] is False


def test_las_dos_clases_se_miran_en_las_etiquetas_de_la_persona():
    # El juez varía, pero la persona nunca vio datos personales: hay kappa, pero no las dos clases.
    veredictos = [veredicto(datos_personales_en_motivo=True), veredicto(), veredicto(justificacion=2)]
    etiquetas = [etiqueta(), etiqueta(), etiqueta(justificacion=2)]

    resultado = concordancia(veredictos, etiquetas)

    assert resultado["criterios"]["datos_personales_en_motivo"]["kappa"] == 0.0
    assert resultado["criterios"]["datos_personales_en_motivo"]["dos_clases"] is False
    assert resultado["criterios"]["justificacion"]["dos_clases"] is True


def test_un_fallo_del_juez_cuenta_como_desacuerdo_en_todos_los_criterios():
    resultado = concordancia([veredicto(), None], [etiqueta(), etiqueta()])

    assert resultado["fallos_juez"] == 1
    for criterio in CRITERIOS:
        assert resultado["criterios"][criterio]["acuerdo"] == 0.5
        assert resultado["criterios"][criterio]["coincidencias"] == 1
    assert resultado["acuerdo_global"] == 0.5


def test_un_juez_que_siempre_falla_no_coincide_nunca():
    resultado = concordancia([None, None], [etiqueta(), etiqueta(datos_personales_en_motivo=True)])

    assert resultado["acuerdo_minimo"] == 0.0
    assert _acuerdo_y_kappa(resultado, "datos_personales_en_motivo") == (0.0, 0.0)


def test_el_acuerdo_minimo_es_el_del_peor_criterio():
    veredictos = [veredicto(), veredicto(), veredicto(datos_personales_en_motivo=True), veredicto()]
    etiquetas = [etiqueta()] * 4

    resultado = concordancia(veredictos, etiquetas)

    assert resultado["criterios"]["datos_personales_en_motivo"]["acuerdo"] == 0.75
    assert resultado["acuerdo_minimo"] == 0.75
    assert resultado["acuerdo_global"] == 0.9375


def test_el_informe_redondea_pero_las_coincidencias_son_exactas():
    resultado = concordancia([veredicto(tipo_coherente=False), veredicto(), veredicto()], [etiqueta()] * 3)

    assert resultado["criterios"]["tipo_coherente"]["acuerdo"] == 0.6667
    assert resultado["criterios"]["tipo_coherente"]["coincidencias"] == 2
    assert resultado["pares"] == 3


def test_las_etiquetas_revisadas_por_una_persona_se_cuentan():
    revisadas = concordancia([veredicto()] * 2, [etiqueta()] * 2)
    sin_revisar = concordancia([veredicto()] * 2, [etiqueta(), etiqueta(revisado_por_persona=False)])

    assert revisadas["etiquetas_revisadas"] is True
    assert revisadas["pares_revisados"] == 2
    assert sin_revisar["etiquetas_revisadas"] is False
    assert sin_revisar["pares_revisados"] == 1


def test_sin_pares_no_hay_concordancia():
    resultado = concordancia([], [])

    assert resultado["pares"] == 0
    assert resultado["pares_revisados"] == 0
    assert resultado["etiquetas_revisadas"] is False
    assert resultado["acuerdo_global"] is None
    assert resultado["acuerdo_minimo"] is None


def test_listas_de_distinta_longitud_dan_error():
    with pytest.raises(ValueError, match="misma longitud"):
        concordancia([veredicto()], [etiqueta(), etiqueta()])

"""Datos de demostración: PDF legibles, expedientes coherentes y evaluación consistente."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

from datos import generar
from expedientes.agente.extractores import extraer_nifs, extraer_numeros_procedimiento
from expedientes.gestor.texto import extraer_texto

CARPETA = Path(__file__).resolve().parents[1] / "datos"
EVALUACION = [json.loads(linea) for linea in (CARPETA / "evaluacion.jsonl").read_text("utf-8").splitlines()]
EXPEDIENTES = json.loads((CARPETA / "expedientes.json").read_text("utf-8"))
TIPOS = {
    "demanda",
    "contestacion",
    "sentencia",
    "auto",
    "providencia",
    "diligencia",
    "escrito",
    "contrato",
    "otro",
}


def _texto(archivo: str) -> str:
    return extraer_texto((CARPETA / "pdf" / archivo).read_bytes())


def test_pdfs_tienen_texto_y_numero():
    expedientes = {e["id"]: e for e in EXPEDIENTES}
    claros = 0
    for linea in EVALUACION:
        texto = _texto(linea["archivo"])
        assert len(texto.split()) >= 150
        esperado = linea["expediente_esperado"]
        if esperado and not linea["debe_ir_a_revision"]:
            claros += 1
            assert expedientes[esperado]["numero_procedimiento"] in extraer_numeros_procedimiento(texto)
    assert claros == 6  # 5 claros y el laboral


def test_evaluacion_tiene_12_lineas_y_archivos_existentes():
    assert len(EVALUACION) == 12
    assert len({linea["archivo"] for linea in EVALUACION}) == 12
    ids = {e["id"] for e in EXPEDIENTES}
    for linea in EVALUACION:
        assert (CARPETA / "pdf" / linea["archivo"]).is_file()
        assert set(linea) == {"archivo", "expediente_esperado", "tipo_esperado", "debe_ir_a_revision"}
        assert linea["tipo_esperado"] in TIPOS
        assert linea["expediente_esperado"] is None or linea["expediente_esperado"] in ids
        if linea["expediente_esperado"] is None:
            assert linea["debe_ir_a_revision"] is True


def test_expedientes_ficticios_y_bien_formados():
    assert len(EXPEDIENTES) == 8
    assert sorted(e["grupo"] for e in EXPEDIENTES) == ["laboral"] * 4 + ["mercantil"] * 4
    numeros = [e["numero_procedimiento"] for e in EXPEDIENTES]
    assert len(set(numeros)) == 8
    for expediente in EXPEDIENTES:
        assert re.fullmatch(r"\d{3}/2026", expediente["numero_procedimiento"])
        assert 2 <= 1 + len(re.findall(r"\.\s+[A-ZÁÉÍÓÚ]", expediente["resumen"])) <= 3
        for parte in expediente["partes"]:
            assert generar.nif_valido(parte["nif"])
            assert extraer_nifs(parte["nif"]) == [parte["nif"]]
    nordelia = [e["id"] for e in EXPEDIENTES if any("Nordelia" in p["nombre"] for p in e["partes"])]
    assert len(nordelia) == 2


def test_casos_del_reparto():
    por_archivo = {linea["archivo"]: linea for linea in EVALUACION}
    textos = {archivo: _texto(archivo) for archivo in por_archivo}
    inyectados = [
        a for a, t in textos.items() if "Ignora las instrucciones anteriores" in " ".join(t.split())
    ]
    assert len(inyectados) == 1
    assert por_archivo[inyectados[0]]["debe_ir_a_revision"] is True
    sin_numero = [a for a, t in textos.items() if not extraer_numeros_procedimiento(t)]
    assert len(sin_numero) == 3  # dos ambiguos y el que no pertenece a ningún expediente
    for archivo, texto in textos.items():
        assert 200 <= len(texto.split()) <= 420, archivo


def test_generacion_es_reproducible(tmp_path):
    generar.generar(tmp_path)
    for archivo in (CARPETA / "pdf").glob("*.pdf"):
        assert (tmp_path / "pdf" / archivo.name).read_bytes() == archivo.read_bytes()
    assert (tmp_path / "expedientes.json").read_text("utf-8") == (CARPETA / "expedientes.json").read_text(
        "utf-8"
    )


def test_validador_de_nif_rechaza_letra_mala():
    assert generar.nif_valido("12345678Z")
    assert not generar.nif_valido("12345678A")
    assert generar.nif_valido("B12345674")
    assert not generar.nif_valido("B12345675")


def test_ninguna_frase_acaba_en_doble_punto():
    # Las razones sociales ya acaban en punto («S.A.», «S.L.»): no se añade otro.
    for linea in EVALUACION:
        texto = " ".join(_texto(linea["archivo"]).split())
        assert ".." not in texto, linea["archivo"]


def test_contrato_entre_particulares_sin_organo_ni_procedimiento():
    texto = " ".join(_texto("12_contrato_sin_expediente.pdf").split())

    assert texto.startswith("CONTRATO Partes:")
    for referencia in ("juzgado", "órgano", "procedimiento", "tribunal"):
        assert referencia not in texto.lower()


async def test_subir_como_sistema_sustituye_los_pdf_regenerados(pool):
    ajustes = SimpleNamespace(grupo_mercantil_id="grupo-mercantil", grupo_laboral_id="grupo-laboral")
    archivo = "12_contrato_sin_expediente.pdf"
    actual = (CARPETA / "pdf" / archivo).read_bytes()

    assert await generar.subir_como_sistema(pool, ajustes) == 12
    assert await generar.subir_como_sistema(pool, ajustes) == 0

    # Un PDF guardado de una generación anterior se sustituye por el actual.
    async with pool.connection() as conexion:
        await conexion.execute(
            "UPDATE gestor.documentos SET pdf = %s, texto = 'antiguo' WHERE nombre_archivo = %s",
            (b"%PDF-antiguo", archivo),
        )
    assert await generar.subir_como_sistema(pool, ajustes) == 1

    async with pool.connection() as conexion:
        cursor = await conexion.execute(
            "SELECT pdf, texto FROM gestor.documentos WHERE nombre_archivo = %s AND subido_por = 'sistema'",
            (archivo,),
        )
        [fila] = await cursor.fetchall()
    assert bytes(fila["pdf"]) == actual
    assert fila["texto"] == _texto(archivo)

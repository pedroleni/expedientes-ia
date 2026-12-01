"""Genera `paridad-pdf.json`: lo que Python extrae de los PDF de demo, para comprobar la paridad del gestor en TypeScript.

Se ejecuta con el entorno del backend:
    cd backend && uv run python ../gestor-ts/pruebas/generar_paridad.py
"""

import json
from pathlib import Path

from expedientes.agente.extractores import extraer_nifs, extraer_numeros_procedimiento
from expedientes.gestor.texto import extraer_texto

RAIZ = Path(__file__).resolve().parents[2]
CARPETA_PDF = RAIZ / "backend" / "datos" / "pdf"
SALIDA = Path(__file__).resolve().parent / "paridad-pdf.json"


def main() -> None:
    paridad = {}
    for pdf in sorted(CARPETA_PDF.glob("*.pdf")):
        texto = extraer_texto(pdf.read_bytes())
        paridad[pdf.name] = {
            "numeros_procedimiento": extraer_numeros_procedimiento(texto),
            "nifs": extraer_nifs(texto),
            "texto": texto,
        }
    SALIDA.write_text(json.dumps(paridad, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(paridad)} PDF -> {SALIDA}")


if __name__ == "__main__":
    main()

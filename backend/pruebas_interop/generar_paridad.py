"""Genera `paridad-pdf.json`: lo que Python extrae de los PDF de demo.

Sirve para comprobar la paridad del gestor en TypeScript.

El JSON se versiona en el repositorio del gestor, `expedientes-gestor-ts` (carpeta hermana de este), en
`pruebas/paridad-pdf.json`, junto a una copia de los PDF. Se ejecuta con el entorno del backend:
    cd backend && uv run python pruebas_interop/generar_paridad.py [salida]
"""

import json
import sys
from pathlib import Path

from expedientes.agente.extractores import extraer_nifs, extraer_numeros_procedimiento
from expedientes.gestor.texto import extraer_texto

BACKEND = Path(__file__).resolve().parents[1]
CARPETA_PDF = BACKEND / "datos" / "pdf"
SALIDA_POR_DEFECTO = BACKEND.parents[1] / "expedientes-gestor-ts" / "pruebas" / "paridad-pdf.json"


def main() -> None:
    salida = Path(sys.argv[1]) if len(sys.argv) > 1 else SALIDA_POR_DEFECTO
    paridad = {}
    for pdf in sorted(CARPETA_PDF.glob("*.pdf")):
        texto = extraer_texto(pdf.read_bytes())
        paridad[pdf.name] = {
            "numeros_procedimiento": extraer_numeros_procedimiento(texto),
            "nifs": extraer_nifs(texto),
            "texto": texto,
        }
    salida.write_text(json.dumps(paridad, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(paridad)} PDF -> {salida}")


if __name__ == "__main__":
    main()

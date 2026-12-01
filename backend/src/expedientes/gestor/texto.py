"""Extracción del texto de los PDF que llegan a la bandeja del gestor."""

import io
import logging

from pypdf import PdfReader

logger = logging.getLogger(__name__)

CABECERA_PDF = b"%PDF-"


def extraer_texto(pdf: bytes) -> str:
    """Texto de todas las páginas, separadas por un salto de línea.

    Lanza `ValueError("no_es_pdf")` si los bytes no son un PDF legible y
    `ValueError("sin_texto")` si el PDF no tiene capa de texto (por ejemplo, un escaneo).
    """
    if not pdf.startswith(CABECERA_PDF):
        raise ValueError("no_es_pdf")
    try:
        lector = PdfReader(io.BytesIO(pdf))
        paginas = [pagina.extract_text() or "" for pagina in lector.pages]
    except Exception as exc:  # el PDF viene de fuera: cualquier fallo al leerlo es «no es un PDF»
        logger.info("No se ha podido leer un PDF (%s)", type(exc).__name__)
        raise ValueError("no_es_pdf") from None
    # Postgres no admite el carácter nulo en columnas de texto.
    texto = "\n".join(paginas).replace("\x00", "").strip()
    if not texto:
        raise ValueError("sin_texto")
    return texto

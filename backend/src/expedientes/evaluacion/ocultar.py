"""Quita de la razón del juez lo que identifica a las partes, antes de guardarla en `resultado.json`.

Es determinista y limitada a propósito: enmascara los NIF y sustituye por `[PARTE]` los nombres de
las partes de los expedientes conocidos (con y sin la forma jurídica: «Nordelia S.L.» y «Nordelia»;
de las personas, también cada palabra del nombre).
Un nombre que no esté en esa lista, o escrito de otra forma, pasa tal cual: por eso la razón es
breve y el resultado se revisa antes de publicarlo. Es la misma limitación que el `motivo` del agente.
"""

import json
import re
from pathlib import Path

from expedientes.agente.extractores import enmascarar_nifs

MARCA_PARTE = "[PARTE]"
# Forma jurídica al final del nombre: «S.L.», «S.A.», «SL», «S.L.U.», «S.Coop.».
FORMA_JURIDICA = re.compile(r"[\s,]+(?:S\.?\s?L\.?\s?U?\.?|S\.?\s?A\.?|S\.?\s?Coop\.?)\s*$", re.IGNORECASE)
# Un nombre más corto que esto (por ejemplo «Sur») daría demasiados falsos positivos.
LONGITUD_MINIMA = 4
# El modelo a veces devuelve un carácter de control suelto en lugar de una vocal con tilde
# («n\x18amero» por «número»): ensucia el fichero y los diffs. Se quitan, salvo tabulador y salto de línea.
CARACTERES_DE_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def nombres_de_partes(ruta: Path) -> list[str]:
    """Los nombres de las partes de los expedientes, completos y sin su forma jurídica."""
    expedientes = json.loads(ruta.read_text(encoding="utf-8"))
    nombres: set[str] = set()
    for expediente in expedientes:
        for parte in expediente["partes"]:
            nombre = parte["nombre"].strip()
            sin_forma = FORMA_JURIDICA.sub("", nombre).strip()
            nombres.update((nombre, sin_forma))
            if sin_forma == nombre:
                # Una persona: también se oculta cada palabra suelta («Quintanilla», «Soler»).
                nombres.update(nombre.split())
    # Primero los más largos: «Nordelia S.L.» antes que «Nordelia».
    return sorted((n for n in nombres if len(n) >= LONGITUD_MINIMA), key=len, reverse=True)


def ocultar_datos(texto: str, nombres: list[str]) -> str:
    """Quita los caracteres de control, enmascara los NIF y sustituye los nombres de partes por `[PARTE]`."""
    texto = CARACTERES_DE_CONTROL.sub("", texto)
    for nombre in nombres:
        # Solo palabras enteras: «Vela» es una parte, pero «vela» dentro de «revelado» no.
        patron = rf"(?<!\w){re.escape(nombre)}(?!\w)"
        texto = re.sub(patron, MARCA_PARTE, texto, flags=re.IGNORECASE)
    return enmascarar_nifs(texto)

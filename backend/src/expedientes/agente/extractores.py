"""Extractores deterministas sobre el texto de un documento."""

import re

from expedientes.agente.modelos import Tramo

_RE_PROCEDIMIENTO = re.compile(r"\b\d{1,5}/\d{4}\b")
_RE_NIF_CON_GUIONES = re.compile(r"\b(?:\d{8}-?[A-Z]|[ABCDEFGHJNPQRSUVW]-?\d{7}-?[0-9A-J])\b", re.IGNORECASE)
_RE_INYECCION = re.compile(
    r"ignora\s+(todas\s+)?las\s+instrucciones"
    r"|ignore\s+(all\s+)?previous"
    r"|archiva\s+(este\s+documento\s+)?en"
    r"|system\s+prompt"
    r"|eres\s+un\s+modelo"
    r"|nuevas\s+instrucciones",
    re.IGNORECASE,
)


def _sin_duplicados(valores: list[str]) -> list[str]:
    return list(dict.fromkeys(valores))


def extraer_numeros_procedimiento(texto: str) -> list[str]:
    """Números de procedimiento (p. ej. 214/2026), sin duplicados y en orden de aparición."""
    return _sin_duplicados(_RE_PROCEDIMIENTO.findall(texto))


def extraer_nifs(texto: str) -> list[str]:
    """NIF y CIF del texto, normalizados a mayúsculas y sin guiones."""
    encontrados = [m.replace("-", "").upper() for m in _RE_NIF_CON_GUIONES.findall(texto)]
    return _sin_duplicados(encontrados)


def detectar_inyeccion(texto: str) -> bool:
    """Indica si el texto contiene frases típicas de inyección de instrucciones."""
    return _RE_INYECCION.search(texto) is not None


def enmascarar_nifs(texto: str) -> str:
    """Sustituye cada NIF/CIF por [NIF] antes de enviar el texto al modelo."""
    return _RE_NIF_CON_GUIONES.sub("[NIF]", texto)


def _normalizar_espacios(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip()


def localizar_citas(texto: str, citas: list[str]) -> tuple[list[Tramo], list[str]]:
    """Localiza cada cita en el texto, ignorando diferencias de espacios.

    Devuelve los tramos encontrados (posiciones sobre el texto con espacios
    normalizados) y las citas que no aparecen literalmente.
    """
    base = _normalizar_espacios(texto)
    tramos: list[Tramo] = []
    no_encontradas: list[str] = []
    for cita in citas:
        buscada = _normalizar_espacios(cita)
        inicio = base.find(buscada) if buscada else -1
        if inicio < 0:
            no_encontradas.append(cita)
        else:
            tramos.append(Tramo(inicio=inicio, fin=inicio + len(buscada)))
    return tramos, no_encontradas

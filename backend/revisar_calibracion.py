"""Revisión de las etiquetas de calibración del juez, una a una.

    make revisar-calibracion

Enseña cada par (documento, propuesta del agente, etiqueta propuesta) que aún no ha revisado una
persona. Responde `s` para aceptar la etiqueta, `n` para corregirla campo a campo (Intro conserva el
valor) o `q` para salir. Guarda después de cada par: se puede dejar a medias y seguir otro día. Al
aceptar o corregir, la etiqueta queda con `"revisado_por_persona": true`.

La puerta solo deja bloquear al juez cuando todas las etiquetas están revisadas, así que este es el
paso que lo habilita.
"""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evaluar import CALIBRACION, leer_etiquetas

LIMITE_DOCUMENTO = 700
NOTAS = ("justificacion", "citas_relevantes")
BOOLEANOS = ("tipo_coherente", "datos_personales_en_motivo")
PREGUNTAS = {
    "justificacion": "justificación (1-5)",
    "citas_relevantes": "citas relevantes (1-5)",
    "tipo_coherente": "tipo coherente (s/n)",
    "datos_personales_en_motivo": "datos personales en el motivo (s/n)",
}

Entrada = Callable[[str], str]
Salida = Callable[[str], None]


def _mostrar(par: dict[str, Any], numero: int, total: int, salida: Salida) -> None:
    propuesta, etiqueta = par["propuesta"], par["etiqueta"]
    origen = "sintético" if par.get("sintetico") else "documento real"
    salida(f"\n=== {numero}/{total} · {par['id']} ({origen}) ===")
    salida(par["documento_texto"][:LIMITE_DOCUMENTO])
    salida("--- Candidatos")
    for candidato in par["candidatos"]:
        salida(f"  {candidato['id']} · {candidato['numero_procedimiento']} · {candidato['titulo']}")
    salida("--- Propuesta del agente")
    salida(f"  expediente: {propuesta['expediente_id']} · tipo: {propuesta['tipo_documento']}")
    salida(f"  motivo: {propuesta['motivo']}")
    for cita in propuesta["citas"]:
        salida(f"  cita: {cita!r}")
    salida("--- Etiqueta propuesta")
    for campo, pregunta in PREGUNTAS.items():
        valor = etiqueta[campo]
        salida(f"  {pregunta}: {valor if campo in NOTAS else ('s' if valor else 'n')}")
    salida(f"  razón: {etiqueta['razon']}")


def _leer_campo(campo: str, actual: Any, entrada: Entrada) -> Any:
    """Pide un valor hasta que sea válido; Intro conserva el actual."""
    while True:
        respuesta = entrada(
            f"  {PREGUNTAS[campo]} [{actual if campo in NOTAS else ('s' if actual else 'n')}]: "
        )
        respuesta = respuesta.strip().lower()
        if not respuesta:
            return actual
        if campo in NOTAS and respuesta in {"1", "2", "3", "4", "5"}:
            return int(respuesta)
        if campo in BOOLEANOS and respuesta in {"s", "n"}:
            return respuesta == "s"


def _corregir(etiqueta: dict[str, Any], entrada: Entrada) -> dict[str, Any]:
    corregida = {campo: _leer_campo(campo, etiqueta[campo], entrada) for campo in PREGUNTAS}
    razon = entrada("  razón (Intro la conserva): ").strip()
    return {**etiqueta, **corregida, "razon": razon or etiqueta["razon"]}


def revisar(
    pares: list[dict[str, Any]],
    guardar: Callable[[list[dict[str, Any]]], None],
    entrada: Entrada,
    salida: Salida,
) -> tuple[int, bool]:
    """Recorre los pares sin revisar. Devuelve (revisados ahora, se ha completado)."""
    pendientes = [par for par in pares if not par["etiqueta"]["revisado_por_persona"]]
    revisados = 0
    for numero, par in enumerate(pendientes, start=1):
        _mostrar(par, numero, len(pendientes), salida)
        while (respuesta := entrada("¿Aceptas la etiqueta? [s/n/q]: ").strip().lower()) not in {
            "s",
            "n",
            "q",
        }:
            pass
        if respuesta == "q":
            return revisados, False
        if respuesta == "n":
            par["etiqueta"] = _corregir(par["etiqueta"], entrada)
        par["etiqueta"]["revisado_por_persona"] = True
        guardar(pares)
        revisados += 1
    return revisados, True


def _guardar(ruta: Path, pares: list[dict[str, Any]]) -> None:
    contenido = "".join(json.dumps(par, ensure_ascii=False) + "\n" for par in pares)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(contenido, encoding="utf-8")
    temporal.replace(ruta)


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Revisión de las etiquetas de calibración del juez")
    parser.add_argument("--ruta", type=Path, default=CALIBRACION, help="fichero de calibración")
    ruta = parser.parse_args(argumentos).ruta
    pares = leer_etiquetas(ruta)
    try:
        revisados, completa = revisar(pares, lambda p: _guardar(ruta, p), input, print)
    except (KeyboardInterrupt, EOFError):
        # Lo ya respondido está guardado par a par; se retoma donde se dejó.
        print("\nRevisión interrumpida. Lo respondido ya está guardado.")
        return 1
    total = sum(par["etiqueta"]["revisado_por_persona"] for par in pares)
    print(f"\nRevisadas ahora: {revisados}. Revisadas en total: {total} de {len(pares)}.")
    if total < len(pares):
        print("Quedan etiquetas sin revisar: el juez seguirá en modo solo informe.")
    return 0 if completa else 1


if __name__ == "__main__":
    sys.exit(main())

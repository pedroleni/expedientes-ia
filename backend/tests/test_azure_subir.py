"""La puerta de `scripts/azure-subir.sh`: sin la evaluación con el juez aprobada, no hay fase 2.

El script se ejecuta de verdad, pero con `az` y `uv` falsos delante en el PATH: apuntan lo que se
les pide y responden lo mínimo. No hay red, ni Azure, ni Postgres, ni modelo.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
SCRIPT = RAIZ / "scripts" / "azure-subir.sh"
PLAZO_SEGUNDOS = 60

pytestmark = pytest.mark.skipif(
    any(shutil.which(orden) is None for orden in ("bash", "jq", "git", "openssl")),
    reason="el script necesita bash, jq, git y openssl",
)

SALIDAS_OPENAI = {
    "endpoint": "https://oai-prueba.openai.azure.com/",
    "versionApi": "2024-10-21",
    "despliegueChat": "gpt-4.1-mini",
    "despliegueEmbeddings": "text-embedding-3-small",
    "despliegueJuez": "gpt-4.1",
}

# Responde como Azure a lo que pregunta el script antes de la imagen; el resto solo lo apunta.
AZ_FALSO = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$REGISTRO_AZ"
case "$*" in
  "account show -o json")
    printf '{"name": "Azure subscription 1", "tenantId": "tenant-prueba", "id": "suscripcion-prueba"}' ;;
  "account show --query user.name -o tsv") echo persona@example.com ;;
  "ad signed-in-user show --query id -o tsv") echo id-persona ;;
  "provider show "*) echo Registered ;;
  "group exists "*) echo true ;;
  "group show "*) echo swedencentral ;;
  "rest "*) exit 1 ;;
  "deployment group show "*"--name openai "*) cat "$SALIDAS_OPENAI" ;;
  "deployment group show "*) echo '{}' ;;
  "acr build "*) echo "fallo simulado de la imagen" >&2; exit 1 ;;
esac
exit 0
"""

# Apunta cada orden y el entorno de evaluar.py; PASO_QUE_FALLA elige qué paso de la puerta falla.
UV_FALSO = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$REGISTRO_UV"
case "$*" in
  *" -") paso=base; cat >/dev/null ;;
  *"datos.generar"*) paso=datos ;;
  *"evaluar.py"*)
    paso=evaluar; env | sort >"$ENTORNO_EVALUACION"
    # Como evaluar.py: escribe el resultado con el modo del juez en --salida.
    todo="$*"; salida="${todo#*--salida }"; salida="${salida%% *}"
    printf '{"juez": {"modo": "%s"}}\n' "${MODO_JUEZ:-bloqueante}" >"$salida" ;;
  *) paso=otro ;;
esac
[ "$paso" = "${PASO_QUE_FALLA:-}" ] && exit 1
exit 0
"""

# Órdenes que solo hacen falta después de la puerta: si se llaman antes, el test lo verá.
ORDEN_QUE_NO_DEBE_LLAMARSE = r"""#!/usr/bin/env bash
printf '%s %s\n' "$0" "$*" >>"$REGISTRO_AZ"
exit 1
"""

# Lo único que el ensayo (SOLO_EVALUAR=1) puede pedirle a az: sesión, existencia del grupo y las
# salidas del despliegue de Azure OpenAI.
SUBCOMANDOS_AZ_DEL_ENSAYO = {"account show -o", "group exists --name", "deployment group show"}

ENV_PRUEBA = """ENTRA_TENANT_ID=tenant-prueba
API_CLIENT_ID=api-prueba
API_CLIENT_SECRET=secreto-de-prueba
GESTOR_CLIENT_ID=gestor-prueba
WEB_CLIENT_ID=web-prueba
GRUPO_MERCANTIL_ID=grupo-mercantil-prueba
GRUPO_LABORAL_ID=grupo-laboral-prueba
"""


def _ejecutable(ruta: Path, contenido: str) -> None:
    ruta.write_text(contenido, encoding="utf-8")
    ruta.chmod(0o755)


@pytest.fixture
def entorno(tmp_path: Path) -> dict[str, str]:
    """Carpeta con los falsos y el entorno mínimo del script, sin heredar el de quien ejecuta."""
    falsos = tmp_path / "falsos"
    falsos.mkdir()
    _ejecutable(falsos / "az", AZ_FALSO)
    _ejecutable(falsos / "uv", UV_FALSO)
    for orden in ("curl", "npm", "npx", "docker"):
        _ejecutable(falsos / orden, ORDEN_QUE_NO_DEBE_LLAMARSE)
    (tmp_path / ".env").write_text(ENV_PRUEBA, encoding="utf-8")
    (tmp_path / "salidas-openai.json").write_text(
        json.dumps({clave: {"type": "String", "value": valor} for clave, valor in SALIDAS_OPENAI.items()}),
        encoding="utf-8",
    )
    return {
        "PATH": f"{falsos}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "ORIGEN_ENV": str(tmp_path / ".env"),
        "REGISTRO_AZ": str(tmp_path / "az.log"),
        "REGISTRO_UV": str(tmp_path / "uv.log"),
        "ENTORNO_EVALUACION": str(tmp_path / "entorno-evaluacion"),
        "SALIDAS_OPENAI": str(tmp_path / "salidas-openai.json"),
        "FICHERO_URLS": str(tmp_path / "urls-despliegue.env"),
        "RESULTADO_EVALUACION": str(tmp_path / "resultado-azure.json"),
    }


def _subir(entorno: dict[str, str], **variables: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT)],
        env={**entorno, **variables},
        capture_output=True,
        text=True,
        timeout=PLAZO_SEGUNDOS,
        check=False,
    )


def _evaluar_y_escribir_urls(entorno: dict[str, str], **variables: str) -> subprocess.CompletedProcess[str]:
    """Carga el script sin ejecutarlo, pasa la puerta y escribe el fichero de URL, en uno temporal."""
    orden = f"""set -euo pipefail
source "{SCRIPT}"
FICHERO_URLS="{entorno["FICHERO_URLS"]}"
AZURE_OPENAI_DESPLIEGUE_CHAT=chat AZURE_OPENAI_DESPLIEGUE_JUEZ=juez
SALIDAS='{{}}' URL_API=https://api URL_WEB=https://web IMAGEN=imagen
evaluar_antes_de_desplegar
escribir_urls
"""
    return subprocess.run(
        ["bash", "-c", orden],
        env={**entorno, **variables},
        capture_output=True,
        text=True,
        timeout=PLAZO_SEGUNDOS,
        check=False,
    )


def _lineas(ruta: str) -> list[str]:
    fichero = Path(ruta)
    return fichero.read_text(encoding="utf-8").splitlines() if fichero.exists() else []


def _entorno_de_evaluar(entorno: dict[str, str]) -> dict[str, str]:
    return dict(linea.split("=", 1) for linea in _lineas(entorno["ENTORNO_EVALUACION"]) if "=" in linea)


def _estado_de_la_evaluacion(entorno: dict[str, str]) -> str:
    """El valor de `EVALUACION=` que el script escribe en el fichero de URL."""
    return next(
        linea.removeprefix("EVALUACION=")
        for linea in Path(entorno["FICHERO_URLS"]).read_text(encoding="utf-8").splitlines()
        if linea.startswith("EVALUACION=")
    )


def _se_ha_desplegado_algo_despues_de_la_puerta(entorno: dict[str, str]) -> bool:
    return any(
        "expedientes-apps" in linea or linea.startswith("acr ") for linea in _lineas(entorno["REGISTRO_AZ"])
    )


@pytest.mark.parametrize("paso", ["base", "datos", "evaluar"])
def test_si_la_evaluacion_falla_el_script_para_antes_de_la_fase_2(entorno, paso):
    resultado = _subir(entorno, PASO_QUE_FALLA=paso)

    assert resultado.returncode != 0
    assert "no se despliega" in resultado.stderr or "Postgres local" in resultado.stderr
    assert any("--name expedientes-base" in linea for linea in _lineas(entorno["REGISTRO_AZ"]))
    assert not _se_ha_desplegado_algo_despues_de_la_puerta(entorno)


def test_la_evaluacion_fallida_explica_por_que_no_despliega(entorno):
    resultado = _subir(entorno, PASO_QUE_FALLA="evaluar")

    assert "la evaluación con el juez no pasa la puerta" in resultado.stderr
    assert "evaluar.py ha salido con 1" in resultado.stderr


def test_si_la_evaluacion_pasa_el_script_sigue_con_la_imagen(entorno):
    resultado = _subir(entorno)

    # El az falso hace fallar la imagen: basta para ver que la puerta ha dejado pasar.
    assert resultado.returncode != 0
    assert "la evaluación pasa la puerta" in resultado.stderr
    assert any(linea.startswith("acr build ") for linea in _lineas(entorno["REGISTRO_AZ"]))


def test_la_evaluacion_usa_azure_el_juez_y_la_base_de_evaluacion_sin_claves(entorno):
    resultado = _subir(
        entorno,
        SOLO_EVALUAR="1",
        AZURE_OPENAI_API_KEY="clave-que-no-debe-llegar",
        JUEZ_UMBRAL_JUSTIFICADOS="1.01",
    )

    assert resultado.returncode == 0, resultado.stderr
    assert any("evaluar.py --juez" in linea for linea in _lineas(entorno["REGISTRO_UV"]))
    variables = _entorno_de_evaluar(entorno)
    assert variables["PROVEEDOR_IA"] == "azure"
    assert variables["AZURE_OPENAI_DESPLIEGUE_CHAT"] == "gpt-4.1-mini"
    assert variables["AZURE_OPENAI_DESPLIEGUE_JUEZ"] == "gpt-4.1"
    assert variables["AZURE_OPENAI_ENDPOINT"] == "https://oai-prueba.openai.azure.com/"
    assert variables["AZURE_CLIENT_ID_IDENTIDAD"] == ""
    assert variables["DATABASE_URL"].endswith("/expedientes_eval_azure")
    assert variables["GRUPO_MERCANTIL_ID"] == "grupo-mercantil-eval"
    assert variables["JUEZ_UMBRAL_JUSTIFICADOS"] == "1.01"
    assert "AZURE_OPENAI_API_KEY" not in variables


def test_solo_evaluar_no_aplica_la_plantilla_ni_despliega_nada(entorno):
    resultado = _subir(entorno, SOLO_EVALUAR="1")

    assert resultado.returncode == 0, resultado.stderr
    assert "No se ha desplegado nada" in resultado.stderr
    assert not _se_ha_desplegado_algo_despues_de_la_puerta(entorno)
    # Lista cerrada de lo que el ensayo puede pedirle a az: cualquier otra orden es un fallo.
    subcomandos = {" ".join(linea.split()[:3]) for linea in _lineas(entorno["REGISTRO_AZ"])}
    assert subcomandos <= SUBCOMANDOS_AZ_DEL_ENSAYO, subcomandos - SUBCOMANDOS_AZ_DEL_ENSAYO


def test_solo_evaluar_con_la_evaluacion_fallida_sale_con_error(entorno):
    resultado = _subir(entorno, SOLO_EVALUAR="1", PASO_QUE_FALLA="evaluar")

    assert resultado.returncode != 0
    assert "no pasa la puerta" in resultado.stderr
    assert not any(linea.startswith("deployment group create") for linea in _lineas(entorno["REGISTRO_AZ"]))


def test_saltar_la_evaluacion_avisa_y_no_llama_a_evaluar(entorno):
    resultado = _subir(entorno, SALTAR_EVALUACION="1")

    assert "SALTAR_EVALUACION=1" in resultado.stderr
    assert "SIN la evaluación con el juez" in resultado.stderr
    # El aviso sale al empezar y otra vez al llegar al paso de la evaluación.
    assert resultado.stderr.count("SIN la evaluación con el juez") == 2
    assert resultado.stderr.index("SIN la evaluación con el juez") < resultado.stderr.index("Comprobando")
    assert _lineas(entorno["REGISTRO_UV"]) == []
    assert any(linea.startswith("acr build ") for linea in _lineas(entorno["REGISTRO_AZ"]))


def test_solo_evaluar_y_saltar_la_evaluacion_a_la_vez_es_un_error(entorno):
    resultado = _subir(entorno, SOLO_EVALUAR="1", SALTAR_EVALUACION="1")

    assert resultado.returncode != 0
    assert "se contradicen" in resultado.stderr
    assert _lineas(entorno["REGISTRO_AZ"]) == []
    assert _lineas(entorno["REGISTRO_UV"]) == []


def test_sin_despliegue_del_juez_no_evalua_y_dice_que_aplique_la_plantilla(entorno):
    sin_juez = {clave: valor for clave, valor in SALIDAS_OPENAI.items() if clave != "despliegueJuez"}
    Path(entorno["SALIDAS_OPENAI"]).write_text(
        json.dumps({clave: {"value": valor} for clave, valor in sin_juez.items()}), encoding="utf-8"
    )

    resultado = _subir(entorno, SOLO_EVALUAR="1")

    assert resultado.returncode != 0
    assert "plantilla sin el juez" in resultado.stderr
    assert _lineas(entorno["REGISTRO_UV"]) == []


@pytest.mark.parametrize("variable", ["SOLO_EVALUAR", "SALTAR_EVALUACION"])
@pytest.mark.parametrize("valor", ["true", "si", "yes"])
def test_un_interruptor_con_un_valor_raro_aborta_sin_llamar_a_azure(entorno, variable, valor):
    resultado = _subir(entorno, **{variable: valor})

    assert resultado.returncode != 0
    assert f"{variable}={valor} no vale" in resultado.stderr
    assert _lineas(entorno["REGISTRO_AZ"]) == []
    assert _lineas(entorno["REGISTRO_UV"]) == []


@pytest.mark.parametrize("variable", ["SOLO_EVALUAR", "SALTAR_EVALUACION"])
@pytest.mark.parametrize("valor", ["", "0"])
def test_un_interruptor_vacio_o_a_cero_no_activa_nada(entorno, variable, valor):
    resultado = _subir(entorno, **{variable: valor})

    # Despliegue normal: la evaluación se hace y el az falso hace fallar la imagen.
    assert "la evaluación pasa la puerta" in resultado.stderr
    assert any(linea.startswith("acr build ") for linea in _lineas(entorno["REGISTRO_AZ"]))


def test_saltar_la_evaluacion_deja_evaluacion_saltada_y_no_evalua(entorno):
    resultado = _evaluar_y_escribir_urls(entorno, SALTAR_EVALUACION="1")

    assert resultado.returncode == 0, resultado.stderr
    assert "SIN la evaluación con el juez" in resultado.stderr
    assert _lineas(entorno["REGISTRO_UV"]) == []
    assert _estado_de_la_evaluacion(entorno) == "saltada"


@pytest.mark.parametrize(
    ("modo", "estado"), [("bloqueante", "aprobada"), ("solo_informe", "aprobada_solo_informe")]
)
def test_el_estado_de_la_evaluacion_recoge_el_modo_del_juez(entorno, modo, estado):
    resultado = _evaluar_y_escribir_urls(entorno, MODO_JUEZ=modo)

    assert resultado.returncode == 0, resultado.stderr
    assert _estado_de_la_evaluacion(entorno) == estado


def test_sin_modo_en_el_resultado_la_puerta_no_deja_pasar(entorno):
    resultado = _evaluar_y_escribir_urls(entorno, MODO_JUEZ="otro")

    assert resultado.returncode != 0
    assert "no puedo leer el modo del juez" in resultado.stderr


def test_el_umbral_heredado_del_entorno_no_gana_al_del_origen_env(entorno):
    Path(entorno["ORIGEN_ENV"]).write_text(ENV_PRUEBA + "UMBRAL_CONFIANZA=0.97\n", encoding="utf-8")

    resultado = _subir(entorno, SOLO_EVALUAR="1", UMBRAL_CONFIANZA="0.5")

    assert resultado.returncode == 0, resultado.stderr
    assert _entorno_de_evaluar(entorno)["UMBRAL_CONFIANZA"] == "0.97"


def test_sin_umbral_en_el_origen_env_la_evaluacion_usa_el_del_despliegue(entorno):
    resultado = _subir(entorno, SOLO_EVALUAR="1", UMBRAL_CONFIANZA="0.5")

    assert resultado.returncode == 0, resultado.stderr
    assert _entorno_de_evaluar(entorno)["UMBRAL_CONFIANZA"] == "0.9"


def test_con_una_ruta_relativa_la_puerta_lee_el_resultado_que_acaba_de_escribirse(entorno, tmp_path):
    # Un resultado antiguo que diría «bloqueante» donde la puerta lee si la ruta fuera relativa.
    (tmp_path / "rancio.json").write_text('{"juez": {"modo": "bloqueante"}}', encoding="utf-8")

    resultado = subprocess.run(
        ["bash", str(SCRIPT)],
        env={
            **entorno,
            "SOLO_EVALUAR": "1",
            "RESULTADO_EVALUACION": "rancio.json",
            "MODO_JUEZ": "solo_informe",
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=PLAZO_SEGUNDOS,
        check=False,
    )

    assert resultado.returncode == 0, resultado.stderr
    assert f"--salida {tmp_path / 'rancio.json'}" in "\n".join(_lineas(entorno["REGISTRO_UV"]))
    assert "pasa la puerta (solo_informe)" in resultado.stdout + resultado.stderr


def test_la_evaluacion_usa_el_umbral_de_confianza_del_origen_env(entorno):
    Path(entorno["ORIGEN_ENV"]).write_text(ENV_PRUEBA + "UMBRAL_CONFIANZA=0.97\n", encoding="utf-8")

    resultado = _subir(entorno, SOLO_EVALUAR="1")

    assert resultado.returncode == 0, resultado.stderr
    assert _entorno_de_evaluar(entorno)["UMBRAL_CONFIANZA"] == "0.97"

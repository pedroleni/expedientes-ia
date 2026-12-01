"""Validación de tokens v2 de Entra ID y dependencia de FastAPI, sin red."""

import base64
import json
import logging
import traceback
from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from expedientes.identidad.tokens_entra import (
    ErrorToken,
    Identidad,
    ValidadorEntra,
    dependencia_identidad,
)

from .claves_prueba import (
    CLIENTE_API,
    CLIENTE_GESTOR,
    CLIENTE_WEB,
    GRUPO_LABORAL,
    GRUPO_MERCANTIL,
    OID_ANA,
    OTRO_TENANT,
    TENANT,
    ClaveDePrueba,
    JWKSFalso,
    claims_entra,
    emisor,
)


@pytest.fixture(scope="module")
def clave() -> ClaveDePrueba:
    return ClaveDePrueba()


@pytest.fixture
def jwks(clave: ClaveDePrueba) -> JWKSFalso:
    return JWKSFalso(clave)


@pytest.fixture
def validador(jwks: JWKSFalso) -> ValidadorEntra:
    return ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_API, jwks=jwks)


def _rechazo(validador: ValidadorEntra, token: str) -> ErrorToken:
    with pytest.raises(ErrorToken) as info:
        validador.validar(token)
    return info.value


def _segmento(datos: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(datos).encode()).rstrip(b"=").decode()


# --- Validador -----------------------------------------------------------------


def test_token_valido_da_identidad(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    claims = claims_entra(roles=["Abogado"], grupos=[GRUPO_MERCANTIL, GRUPO_LABORAL])
    token = clave.firmar(claims)

    identidad = validador.validar(token)

    assert identidad == Identidad(
        oid=OID_ANA,
        nombre="Ana Mercantil",
        tenant=TENANT,
        scopes=frozenset({"Expedientes.Usar"}),
        roles=frozenset({"Abogado"}),
        grupos=frozenset({GRUPO_MERCANTIL, GRUPO_LABORAL}),
        es_aplicacion=False,
        app_id=CLIENTE_WEB,
        audiencia=CLIENTE_API,
        expira=claims["exp"],
    )


def test_varios_ambitos_separados_por_espacios(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(scp="Expedientes.Usar  Otro.Ambito"))

    assert validador.validar(token).scopes == frozenset({"Expedientes.Usar", "Otro.Ambito"})


def test_sin_nombre_ni_grupos_ni_roles(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    identidad = validador.validar(clave.firmar(claims_entra(nombre=None)))

    assert identidad.nombre is None
    assert identidad.roles == frozenset()
    assert identidad.grupos == frozenset()


def test_identidad_es_inmutable(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    identidad = validador.validar(clave.firmar(claims_entra()))

    with pytest.raises(AttributeError):
        identidad.oid = "otro"  # type: ignore[misc]


def test_audiencia_incorrecta_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(audiencia=CLIENTE_GESTOR))

    assert _rechazo(validador, token).motivo == "audiencia"


def test_audiencia_en_lista_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(aud=[CLIENTE_API, CLIENTE_GESTOR]))

    assert _rechazo(validador, token).motivo == "audiencia"


def test_otro_tenant_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(tenant=OTRO_TENANT))

    assert _rechazo(validador, token).motivo == "emisor"


def test_tid_distinto_con_emisor_correcto_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(tid=OTRO_TENANT))

    assert _rechazo(validador, token).motivo == "tenant"


def test_emisor_v1_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(iss=f"https://sts.windows.net/{TENANT}/"))

    assert _rechazo(validador, token).motivo == "emisor"


def test_caducado_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(caduca_en=-600))

    assert _rechazo(validador, token).motivo == "caducado"


def test_aun_no_valido_da_error(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    claims = claims_entra()
    claims["nbf"] = claims["iat"] = claims["exp"] - 60
    token = clave.firmar(claims)

    assert _rechazo(validador, token).motivo == "aun_no_valido"


@pytest.mark.parametrize("claim", ["exp", "iss", "aud", "tid", "oid"])
def test_falta_claim_obligatoria_da_error(
    validador: ValidadorEntra, clave: ClaveDePrueba, claim: str
) -> None:
    claims = claims_entra()
    del claims[claim]

    assert _rechazo(validador, clave.firmar(claims)).motivo == "falta_claim"


def test_firma_de_otra_clave_con_el_mismo_kid_da_error(validador: ValidadorEntra) -> None:
    impostora = ClaveDePrueba(kid="clave-prueba")
    token = impostora.firmar(claims_entra())

    assert _rechazo(validador, token).motivo == "firma"


def test_kid_desconocido_da_error(validador: ValidadorEntra) -> None:
    token = ClaveDePrueba(kid="otra-clave").firmar(claims_entra())

    assert _rechazo(validador, token).motivo == "clave"


def test_sin_kid_da_error_sin_consultar_claves(
    validador: ValidadorEntra, clave: ClaveDePrueba, jwks: JWKSFalso
) -> None:
    token = jwt.encode(claims_entra(), clave.privada, algorithm="RS256")

    assert _rechazo(validador, token).motivo == "clave"
    assert jwks.consultas == 0


def test_hs256_da_error_sin_consultar_claves(validador: ValidadorEntra, jwks: JWKSFalso) -> None:
    token = jwt.encode(
        claims_entra(),
        "secreto-compartido-de-32-bytes-o-mas",
        algorithm="HS256",
        headers={"kid": "clave-prueba"},
    )

    assert _rechazo(validador, token).motivo == "algoritmo"
    assert jwks.consultas == 0


def test_alg_none_da_error_sin_consultar_claves(validador: ValidadorEntra, jwks: JWKSFalso) -> None:
    token = f"{_segmento({'alg': 'none', 'kid': 'clave-prueba'})}.{_segmento(claims_entra())}."

    assert _rechazo(validador, token).motivo == "algoritmo"
    assert jwks.consultas == 0


@pytest.mark.parametrize("token", ["", "   ", "abc", "a.b.c", "eyJ.eyJ.xx"])
def test_token_mal_formado_da_error(validador: ValidadorEntra, token: str) -> None:
    assert _rechazo(validador, token).motivo == "formato"


@pytest.mark.parametrize(
    "extra",
    [
        {"scp": ["Expedientes.Usar"]},
        {"roles": "Abogado"},
        {"groups": GRUPO_MERCANTIL},
        {"groups": [GRUPO_MERCANTIL, 7]},
        {"oid": 123},
        {"name": 123},
        {"azp": ["web"]},
    ],
)
def test_claims_con_tipo_incorrecto_dan_error(
    validador: ValidadorEntra, clave: ClaveDePrueba, extra: dict
) -> None:
    token = clave.firmar(claims_entra(**extra))

    assert _rechazo(validador, token).motivo == "claims"


def test_jwks_inaccesible_da_error(clave: ClaveDePrueba) -> None:
    class JWKSCaido:
        def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
            raise jwt.PyJWKClientConnectionError("sin conexión")

    validador = ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_API, jwks=JWKSCaido())

    assert _rechazo(validador, clave.firmar(claims_entra())).motivo == "jwks"


def test_error_inesperado_tambien_rechaza(clave: ClaveDePrueba) -> None:
    class JWKSRoto:
        def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
            raise RuntimeError("fallo interno")

    validador = ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_API, jwks=JWKSRoto())

    assert _rechazo(validador, clave.firmar(claims_entra())).motivo == "inesperado"


def test_token_de_aplicacion_se_marca(clave: ClaveDePrueba, jwks: JWKSFalso) -> None:
    validador = ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_GESTOR, jwks=jwks)
    claims = claims_entra(
        audiencia=CLIENTE_GESTOR, scp=None, roles=["Documentos.Leer"], nombre=None, azp=CLIENTE_API
    )

    identidad = validador.validar(clave.firmar(claims))

    assert identidad.es_aplicacion is True
    assert identidad.roles == frozenset({"Documentos.Leer"})
    assert identidad.scopes == frozenset()
    assert identidad.app_id == CLIENTE_API


def test_token_delegado_con_roles_no_es_de_aplicacion(
    validador: ValidadorEntra, clave: ClaveDePrueba
) -> None:
    identidad = validador.validar(clave.firmar(claims_entra(roles=["Abogado"])))

    assert identidad.es_aplicacion is False


def test_sin_scp_ni_roles_no_es_de_aplicacion(validador: ValidadorEntra, clave: ClaveDePrueba) -> None:
    identidad = validador.validar(clave.firmar(claims_entra(scp=None)))

    assert identidad.es_aplicacion is False
    assert identidad.scopes == frozenset()


def test_el_error_no_contiene_el_token(
    validador: ValidadorEntra, clave: ClaveDePrueba, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = clave.firmar(claims_entra(caduca_en=-600))

    with pytest.raises(ErrorToken) as info:
        validador.validar(token)

    exc = info.value
    assert token not in str(exc)
    assert token not in repr(exc)
    assert token not in "".join(traceback.format_exception(exc))
    assert token not in caplog.text
    # Ni siquiera fragmentos: la firma y la carga útil tampoco aparecen.
    _, carga, firma = token.split(".")
    assert carga not in caplog.text + str(exc)
    assert firma not in caplog.text + str(exc)


def test_configuracion_vacia_rechaza_sin_consultar_claves(clave: ClaveDePrueba, jwks: JWKSFalso) -> None:
    for tenant, audiencia in [("", CLIENTE_API), (TENANT, ""), ("", "")]:
        validador = ValidadorEntra(tenant_id=tenant, audiencia=audiencia, jwks=jwks)
        token = clave.firmar(claims_entra(tenant=tenant, audiencia=audiencia))

        assert _rechazo(validador, token).motivo == "configuracion"
    assert jwks.consultas == 0


def test_sin_jwks_usa_el_endpoint_de_claves_del_tenant() -> None:
    validador = ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_API)

    assert isinstance(validador._jwks, jwt.PyJWKClient)
    assert validador._jwks.uri == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
    assert validador.emisor == emisor(TENANT) == f"https://login.microsoftonline.com/{TENANT}/v2.0"


# --- Dependencia de FastAPI ----------------------------------------------------


@pytest.fixture
def cliente(validador: ValidadorEntra) -> TestClient:
    app = FastAPI()
    identidad_actual = dependencia_identidad(validador)

    @app.get("/yo")
    def yo(identidad: Annotated[Identidad, Depends(identidad_actual)]) -> dict:
        return {"oid": identidad.oid, "grupos": sorted(identidad.grupos), "roles": sorted(identidad.roles)}

    return TestClient(app)


def test_dependencia_con_token_valido_da_la_identidad(cliente: TestClient, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(roles=["Abogado"], grupos=[GRUPO_MERCANTIL]))

    respuesta = cliente.get("/yo", headers={"Authorization": f"Bearer {token}"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"oid": OID_ANA, "grupos": [GRUPO_MERCANTIL], "roles": ["Abogado"]}


def test_dependencia_acepta_el_esquema_en_minusculas(cliente: TestClient, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra())

    assert cliente.get("/yo", headers={"Authorization": f"bearer {token}"}).status_code == 200


def test_dependencia_sin_cabecera_da_401(cliente: TestClient) -> None:
    respuesta = cliente.get("/yo")

    assert respuesta.status_code == 401
    assert respuesta.headers["WWW-Authenticate"].startswith("Bearer")
    assert respuesta.json() == {"detail": "Falta el token de acceso"}


@pytest.mark.parametrize("cabecera", ["Basic dXN1YXJpbzpjbGF2ZQ==", "Bearer", "Bearer ", "token-suelto"])
def test_dependencia_con_cabecera_no_bearer_da_401(cliente: TestClient, cabecera: str) -> None:
    respuesta = cliente.get("/yo", headers={"Authorization": cabecera})

    assert respuesta.status_code == 401


def test_dependencia_con_token_invalido_da_401_sin_el_token(
    cliente: TestClient, clave: ClaveDePrueba, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = clave.firmar(claims_entra(tenant=OTRO_TENANT))

    respuesta = cliente.get("/yo", headers={"Authorization": f"Bearer {token}"})

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Token de acceso no válido"}
    assert 'error="invalid_token"' in respuesta.headers["WWW-Authenticate"]
    assert token not in respuesta.text
    assert token not in str(respuesta.headers)
    assert token not in caplog.text


def test_dependencia_con_token_caducado_da_401(cliente: TestClient, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(caduca_en=-600))

    assert cliente.get("/yo", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_dependencia_sin_ambito_da_403(cliente: TestClient, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(scp="Otro.Ambito"))

    respuesta = cliente.get("/yo", headers={"Authorization": f"Bearer {token}"})

    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Falta el ámbito Expedientes.Usar"}
    assert 'error="insufficient_scope"' in respuesta.headers["WWW-Authenticate"]


def test_dependencia_con_token_de_aplicacion_da_403(cliente: TestClient, clave: ClaveDePrueba) -> None:
    token = clave.firmar(claims_entra(scp=None, roles=["Expedientes.Usar"], azp=CLIENTE_GESTOR))

    assert cliente.get("/yo", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_dependencia_con_otro_ambito(clave: ClaveDePrueba, jwks: JWKSFalso) -> None:
    validador = ValidadorEntra(tenant_id=TENANT, audiencia=CLIENTE_GESTOR, jwks=jwks)
    app = FastAPI()
    identidad_actual = dependencia_identidad(validador, ambito="Documentos.Gestionar")

    @app.post("/bandeja")
    def bandeja(identidad: Annotated[Identidad, Depends(identidad_actual)]) -> dict:
        return {"oid": identidad.oid}

    cliente = TestClient(app)
    con_ambito = clave.firmar(claims_entra(audiencia=CLIENTE_GESTOR, scp="Documentos.Gestionar"))
    sin_ambito = clave.firmar(claims_entra(audiencia=CLIENTE_GESTOR, scp="Expedientes.Usar"))

    assert cliente.post("/bandeja", headers={"Authorization": f"Bearer {con_ambito}"}).status_code == 200
    respuesta = cliente.post("/bandeja", headers={"Authorization": f"Bearer {sin_ambito}"})
    assert respuesta.status_code == 403
    assert respuesta.json() == {"detail": "Falta el ámbito Documentos.Gestionar"}

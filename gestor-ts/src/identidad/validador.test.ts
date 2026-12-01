import { inspect } from "node:util";
import { createRemoteJWKSet, errors, SignJWT, type JWTVerifyGetKey } from "jose";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import {
  CLIENTE_API,
  CLIENTE_GESTOR,
  CLIENTE_WEB,
  claimsEntra,
  crearClaveDePrueba,
  emisor,
  firmarToken,
  GRUPO_LABORAL,
  GRUPO_MERCANTIL,
  jwksFalso,
  OID_ANA,
  OTRO_TENANT,
  TENANT,
  type ClaveDePrueba,
  type JwksFalso,
} from "../../pruebas/claves.js";
import { ErrorToken, ValidadorEntra, verificarTokenGestor, type Identidad } from "./validador.js";

// Se espía `createRemoteJWKSet` para comprobar la URL y la caché del JWKS de Entra sin red.
vi.mock("jose", async (importOriginal) => {
  const original = await importOriginal<typeof import("jose")>();
  return { ...original, createRemoteJWKSet: vi.fn(original.createRemoteJWKSet) };
});

const CLIENTE_AJENO = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const OID_AGENTE = "88888888-8888-4888-8888-888888888888";

let clave: ClaveDePrueba;
let jwks: JwksFalso;
let validador: ValidadorEntra;

beforeAll(async () => {
  clave = await crearClaveDePrueba();
});

beforeEach(() => {
  jwks = jwksFalso(clave);
  validador = new ValidadorEntra(TENANT, CLIENTE_API, { jwks });
});

async function rechazo(validadorUsado: ValidadorEntra, token: string): Promise<ErrorToken> {
  const resultado: unknown = await validadorUsado.validar(token).then(
    () => "aceptado",
    (error: unknown) => error,
  );
  expect(resultado).toBeInstanceOf(ErrorToken);
  return resultado as ErrorToken;
}

function base64url(texto: string | Uint8Array): string {
  return Buffer.from(texto).toString("base64url");
}

function segmento(datos: object): string {
  return base64url(JSON.stringify(datos));
}

/** Firma RS256 a mano, sin las comprobaciones de jose: para cargas útiles o claves que jose no deja firmar. */
async function firmarEnCrudo(privada: CryptoKey, cabecera: object, cargaJson: string): Promise<string> {
  const entrada = `${segmento(cabecera)}.${base64url(cargaJson)}`;
  const firma = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", privada, new TextEncoder().encode(entrada));
  return `${entrada}.${base64url(new Uint8Array(firma))}`;
}

function ahora(): number {
  return Math.floor(Date.now() / 1000);
}

// --- Validador ---------------------------------------------------------------

describe("ValidadorEntra", () => {
  it("tokenValidoDaIdentidad", async () => {
    const claims = claimsEntra({ roles: ["Abogado"], grupos: [GRUPO_MERCANTIL, GRUPO_LABORAL] });

    const identidad = await validador.validar(await firmarToken(clave, claims));

    expect(identidad).toEqual<Identidad>({
      oid: OID_ANA,
      nombre: "Ana Mercantil",
      tenant: TENANT,
      scopes: new Set(["Expedientes.Usar"]),
      roles: new Set(["Abogado"]),
      grupos: new Set([GRUPO_MERCANTIL, GRUPO_LABORAL]),
      esAplicacion: false,
      appId: CLIENTE_WEB,
      audiencia: CLIENTE_API,
      expira: claims.exp as number,
    });
  });

  it("variosAmbitosSeparadosPorEspacios", async () => {
    const token = await firmarToken(clave, claimsEntra({ scp: "Expedientes.Usar  Otro.Ambito" }));

    expect((await validador.validar(token)).scopes).toEqual(new Set(["Expedientes.Usar", "Otro.Ambito"]));
  });

  it("losAmbitosSeSeparanConLosMismosEspaciosQueEnPython", async () => {
    // `str.split()` de Python no corta por U+FEFF (JS sí lo trata como espacio) y sí por U+001F.
    const token = await firmarToken(clave, claimsEntra({ scp: "A\uFEFFDocumentos.Gestionar B\u001FC" }));

    expect((await validador.validar(token)).scopes).toEqual(new Set(["A\uFEFFDocumentos.Gestionar", "B", "C"]));
  });

  it("sinNombreNiGruposNiRoles", async () => {
    const identidad = await validador.validar(await firmarToken(clave, claimsEntra({ nombre: null })));

    expect(identidad.nombre).toBeUndefined();
    expect(identidad.roles).toEqual(new Set());
    expect(identidad.grupos).toEqual(new Set());
  });

  it("identidadEsInmutable", async () => {
    const identidad = await validador.validar(await firmarToken(clave, claimsEntra()));

    expect(Object.isFrozen(identidad)).toBe(true);
    expect(() => {
      (identidad as { oid: string }).oid = "otro";
    }).toThrow(TypeError);
  });

  it("audienciaIncorrectaDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ audiencia: CLIENTE_GESTOR }));

    expect((await rechazo(validador, token)).motivo).toBe("audiencia");
  });

  it("audienciaEnListaDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ extra: { aud: [CLIENTE_API, CLIENTE_GESTOR] } }));

    expect((await rechazo(validador, token)).motivo).toBe("audiencia");
  });

  it("audienciaEnListaConSoloLaNuestraTambienDaError", async () => {
    // jose aceptaría esta lista; PyJWT con `strict_aud` no.
    const token = await firmarToken(clave, claimsEntra({ extra: { aud: [CLIENTE_API] } }));

    expect((await rechazo(validador, token)).motivo).toBe("audiencia");
  });

  it.each([[""], [[]], [0], [false]])("audienciaVaciaEsClaimQueFalta (%j)", async (aud) => {
    const token = await firmarToken(clave, claimsEntra({ extra: { aud } }));

    expect((await rechazo(validador, token)).motivo).toBe("falta_claim");
  });

  it("otroTenantDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ tenant: OTRO_TENANT }));

    expect((await rechazo(validador, token)).motivo).toBe("emisor");
  });

  it("tidDistintoConEmisorCorrectoDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ extra: { tid: OTRO_TENANT } }));

    expect((await rechazo(validador, token)).motivo).toBe("tenant");
  });

  it("emisorV1DaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ extra: { iss: `https://sts.windows.net/${TENANT}/` } }));

    expect((await rechazo(validador, token)).motivo).toBe("emisor");
  });

  it("caducadoDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ caducaEn: -600 }));

    expect((await rechazo(validador, token)).motivo).toBe("caducado");
  });

  it("caducadoDentroDelMargenDeRelojSeAcepta", async () => {
    const token = await firmarToken(clave, claimsEntra({ caducaEn: -30 }));

    await expect(validador.validar(token)).resolves.toMatchObject({ oid: OID_ANA });
  });

  it("aunNoValidoDaError", async () => {
    const claims = claimsEntra();
    claims.nbf = claims.iat = (claims.exp as number) - 60;

    expect((await rechazo(validador, await firmarToken(clave, claims))).motivo).toBe("aun_no_valido");
  });

  it("nbfEnElFuturoDaError", async () => {
    const token = await firmarToken(clave, claimsEntra({ extra: { nbf: ahora() + 600 } }));

    expect((await rechazo(validador, token)).motivo).toBe("aun_no_valido");
  });

  it("iatEnElFuturoDaError", async () => {
    // jose no mira si `iat` está en el futuro; PyJWT sí.
    const token = await firmarToken(clave, claimsEntra({ extra: { iat: ahora() + 600 } }));

    expect((await rechazo(validador, token)).motivo).toBe("aun_no_valido");
  });

  it("iatYNbfDentroDelMargenDeRelojSeAceptan", async () => {
    const token = await firmarToken(clave, claimsEntra({ extra: { iat: ahora() + 30, nbf: ahora() + 30 } }));

    await expect(validador.validar(token)).resolves.toMatchObject({ oid: OID_ANA });
  });

  it.each(["exp", "iat", "nbf", "iss", "aud", "tid", "oid"])("faltaClaimObligatoriaDaError (%s)", async (claim) => {
    const claims = claimsEntra();
    delete claims[claim];

    expect((await rechazo(validador, await firmarToken(clave, claims))).motivo).toBe("falta_claim");
  });

  it.each(["exp", "iat", "nbf", "iss", "aud", "tid", "oid"])("claimObligatoriaNulaEsClaimQueFalta (%s)", async (claim) => {
    const token = await firmarToken(clave, claimsEntra({ extra: { [claim]: null } }));

    expect((await rechazo(validador, token)).motivo).toBe("falta_claim");
  });

  it.each([
    ["exp", "1e400", "formato"],
    ["nbf", "-1e400", "formato"],
    ["iat", "-1e400", "no_valido"],
  ])("fechaNoFinitaDaError (%s)", async (claim, valor, motivo) => {
    // `1e400` es Infinity en JS: sin esta comprobación, `exp` no caducaría nunca.
    const claims = JSON.stringify({ ...claimsEntra(), [claim]: 0 }).replace(`"${claim}":0`, `"${claim}":${valor}`);
    const token = await firmarEnCrudo(clave.privada, { alg: "RS256", kid: clave.kid }, claims);

    expect((await rechazo(validador, token)).motivo).toBe(motivo);
  });

  it.each([
    ["exp", "formato"],
    ["nbf", "formato"],
    ["iat", "no_valido"],
  ])("fechaQueNoEsNumeroDaError (%s)", async (claim, motivo) => {
    const token = await firmarToken(clave, claimsEntra({ extra: { [claim]: [1] } }));

    expect((await rechazo(validador, token)).motivo).toBe(motivo);
  });

  it.each([
    ["sub", 123],
    ["sub", null],
    ["jti", 7],
  ])("subOJtiQueNoSonCadenaDanError (%s)", async (claim, valor) => {
    const token = await firmarToken(clave, claimsEntra({ extra: { [claim]: valor } }));

    expect((await rechazo(validador, token)).motivo).toBe("no_valido");
  });

  it("firmaDeOtraClaveConElMismoKidDaError", async () => {
    const impostora = await crearClaveDePrueba("clave-prueba");
    const token = await firmarToken(impostora, claimsEntra());

    expect((await rechazo(validador, token)).motivo).toBe("firma");
  });

  it("kidDesconocidoDaError", async () => {
    const token = await firmarToken(await crearClaveDePrueba("otra-clave"), claimsEntra());

    expect((await rechazo(validador, token)).motivo).toBe("clave");
  });

  it("sinKidDaErrorSinConsultarClaves", async () => {
    const token = await firmarToken(clave, claimsEntra(), { kid: undefined });

    expect((await rechazo(validador, token)).motivo).toBe("clave");
    expect(jwks.consultas).toBe(0);
  });

  it("kidQueNoEsCadenaDaErrorSinConsultarClaves", async () => {
    const token = await firmarEnCrudo(clave.privada, { alg: "RS256", kid: 7 }, JSON.stringify(claimsEntra()));

    expect((await rechazo(validador, token)).motivo).toBe("no_valido");
    expect(jwks.consultas).toBe(0);
  });

  it("hs256DaErrorSinConsultarClaves", async () => {
    const token = await new SignJWT(claimsEntra())
      .setProtectedHeader({ alg: "HS256", kid: "clave-prueba" })
      .sign(new TextEncoder().encode("secreto-compartido-de-32-bytes-o-mas"));

    expect((await rechazo(validador, token)).motivo).toBe("algoritmo");
    expect(jwks.consultas).toBe(0);
  });

  it("algNoneDaErrorSinConsultarClaves", async () => {
    const token = `${segmento({ alg: "none", kid: "clave-prueba" })}.${segmento(claimsEntra())}.`;

    expect((await rechazo(validador, token)).motivo).toBe("algoritmo");
    expect(jwks.consultas).toBe(0);
  });

  it("claveRsaDeMenosDe2048BitsDaError", async () => {
    const corta = await crypto.subtle.generateKey(
      {
        name: "RSASSA-PKCS1-v1_5",
        modulusLength: 1024,
        publicExponent: new Uint8Array([1, 0, 1]),
        hash: "SHA-256",
      },
      true,
      ["sign", "verify"],
    );
    const jwksCorto: JWTVerifyGetKey = () => corta.publicKey;
    const validadorCorto = new ValidadorEntra(TENANT, CLIENTE_API, { jwks: jwksCorto });
    const token = await firmarEnCrudo(corta.privateKey, { alg: "RS256", kid: "corta" }, JSON.stringify(claimsEntra()));

    await rechazo(validadorCorto, token);
  });

  it.each(["", "   ", "abc", "a.b.c", "eyJ.eyJ.xx", "a.b.c.d.e"])("tokenMalFormadoDaError (%j)", async (token) => {
    expect((await rechazo(validador, token)).motivo).toBe("formato");
  });

  it.each([
    [{ scp: ["Expedientes.Usar"] }],
    [{ roles: "Abogado" }],
    [{ groups: GRUPO_MERCANTIL }],
    [{ groups: [GRUPO_MERCANTIL, 7] }],
    [{ oid: 123 }],
    [{ oid: "" }],
    [{ name: 123 }],
    [{ azp: ["web"] }],
  ])("claimsConTipoIncorrectoDanError (%j)", async (extra) => {
    const token = await firmarToken(clave, claimsEntra({ extra }));

    expect((await rechazo(validador, token)).motivo).toBe("claims");
  });

  it("jwksInaccesibleDaError", async () => {
    const jwksCaido: JWTVerifyGetKey = () => {
      throw new errors.JWKSTimeout("sin conexión");
    };
    const validadorCaido = new ValidadorEntra(TENANT, CLIENTE_API, { jwks: jwksCaido });

    expect((await rechazo(validadorCaido, await firmarToken(clave, claimsEntra()))).motivo).toBe("jwks");
  });

  it("errorInesperadoTambienRechaza", async () => {
    const jwksRoto: JWTVerifyGetKey = () => {
      throw new Error("fallo interno");
    };
    const validadorRoto = new ValidadorEntra(TENANT, CLIENTE_API, { jwks: jwksRoto });

    expect((await rechazo(validadorRoto, await firmarToken(clave, claimsEntra()))).motivo).toBe("inesperado");
  });

  it("tokenDeAplicacionSeMarca", async () => {
    const validadorGestor = new ValidadorEntra(TENANT, CLIENTE_GESTOR, { jwks });
    const claims = claimsEntra({
      audiencia: CLIENTE_GESTOR,
      scp: null,
      roles: ["Documentos.Leer"],
      nombre: null,
      azp: CLIENTE_API,
    });

    const identidad = await validadorGestor.validar(await firmarToken(clave, claims));

    expect(identidad.esAplicacion).toBe(true);
    expect(identidad.roles).toEqual(new Set(["Documentos.Leer"]));
    expect(identidad.scopes).toEqual(new Set());
    expect(identidad.appId).toBe(CLIENTE_API);
  });

  it("tokenDelegadoConRolesNoEsDeAplicacion", async () => {
    const identidad = await validador.validar(await firmarToken(clave, claimsEntra({ roles: ["Abogado"] })));

    expect(identidad.esAplicacion).toBe(false);
  });

  it("sinScpNiRolesNoEsDeAplicacion", async () => {
    const identidad = await validador.validar(await firmarToken(clave, claimsEntra({ scp: null })));

    expect(identidad.esAplicacion).toBe(false);
    expect(identidad.scopes).toEqual(new Set());
  });

  it("configuracionVaciaRechazaSinConsultarClaves", async () => {
    for (const [tenant, audiencia] of [
      ["", CLIENTE_API],
      [TENANT, ""],
      ["", ""],
    ] as const) {
      const validadorVacio = new ValidadorEntra(tenant, audiencia, { jwks });
      const token = await firmarToken(clave, claimsEntra({ tenant, audiencia }));

      expect((await rechazo(validadorVacio, token)).motivo).toBe("configuracion");
    }
    expect(jwks.consultas).toBe(0);
  });

  it("sinJwksUsaElEndpointDeClavesDelTenantConCacheDeCincoMinutos", () => {
    vi.mocked(createRemoteJWKSet).mockClear();

    const validadorReal = new ValidadorEntra(TENANT, CLIENTE_API);

    expect(createRemoteJWKSet).toHaveBeenCalledOnce();
    expect(createRemoteJWKSet).toHaveBeenCalledWith(
      new URL(`https://login.microsoftonline.com/${TENANT}/discovery/v2.0/keys`),
      { cacheMaxAge: 300_000, timeoutDuration: 10_000 },
    );
    expect(validadorReal.emisor).toBe(emisor(TENANT));
    expect(validadorReal.emisor).toBe(`https://login.microsoftonline.com/${TENANT}/v2.0`);
  });

  it("jwksDeEntraInaccesibleDaErrorDeJwks", async () => {
    vi.mocked(createRemoteJWKSet).mockImplementationOnce(() =>
      Object.assign(
        () => Promise.reject(new TypeError("fetch failed")),
        { coolingDown: false, fresh: false, reloading: false, reload: () => Promise.resolve(), jwks: () => undefined },
      ),
    );
    const validadorReal = new ValidadorEntra(TENANT, CLIENTE_API);

    expect((await rechazo(validadorReal, await firmarToken(clave, claimsEntra()))).motivo).toBe("jwks");
  });

  it("jwksDeEntraSinLaClaveDaErrorDeClave", async () => {
    vi.mocked(createRemoteJWKSet).mockImplementationOnce(() =>
      Object.assign(
        () => Promise.reject(new errors.JWKSNoMatchingKey()),
        { coolingDown: false, fresh: false, reloading: false, reload: () => Promise.resolve(), jwks: () => undefined },
      ),
    );
    const validadorReal = new ValidadorEntra(TENANT, CLIENTE_API);

    expect((await rechazo(validadorReal, await firmarToken(clave, claimsEntra()))).motivo).toBe("clave");
  });
});

// --- El token nunca sale en errores ni en el log ------------------------------

describe("sin el token en errores ni logs", () => {
  const metodos = ["log", "info", "warn", "error", "debug", "trace"] as const;
  let espias: MockInstance[];

  beforeEach(() => {
    espias = metodos.map((metodo) => vi.spyOn(console, metodo).mockImplementation(() => undefined));
  });

  afterEach(() => {
    for (const espia of espias) espia.mockRestore();
  });

  function textoDelLog(): string {
    return espias.flatMap((espia) => espia.mock.calls.flat().map((argumento) => inspect(argumento))).join("\n");
  }

  it("elErrorNoContieneElToken", async () => {
    const token = await firmarToken(clave, claimsEntra({ caducaEn: -600 }));

    const error = await rechazo(validador, token);

    const [, carga = "", firma = ""] = token.split(".");
    const textoDelError = [String(error), error.message, error.stack ?? "", inspect(error), JSON.stringify(error)].join(
      "\n",
    );
    expect(error.cause).toBeUndefined();
    expect(textoDelLog()).toContain("caducado");
    for (const fragmento of [token, carga, firma]) {
      expect(textoDelError).not.toContain(fragmento);
      expect(textoDelLog()).not.toContain(fragmento);
    }
  });

  it("unFalloDelJwksQuedaComoAvisoSinElToken", async () => {
    const jwksCaido: JWTVerifyGetKey = () => {
      throw new errors.JWKSTimeout();
    };
    const validadorCaido = new ValidadorEntra(TENANT, CLIENTE_API, { jwks: jwksCaido });
    const token = await firmarToken(clave, claimsEntra());

    await rechazo(validadorCaido, token);

    expect(vi.mocked(console.warn).mock.calls.flat().join(" ")).toContain("jwks");
    expect(textoDelLog()).not.toContain(token);
  });

  it("losRechazosDelGestorQuedanEnElLogSinElToken", async () => {
    const validadorGestor = new ValidadorEntra(TENANT, CLIENTE_GESTOR, { jwks });
    const ajeno = await firmarToken(clave, claimsDelAgente({ azp: CLIENTE_AJENO }));
    const sinPermisos = await firmarToken(clave, claimsEntra({ audiencia: CLIENTE_GESTOR, scp: null }));

    await verificarTokenGestor(validadorGestor, CLIENTE_API, ajeno);
    await verificarTokenGestor(validadorGestor, CLIENTE_API, sinPermisos);

    expect(textoDelLog()).toContain("no lo ha pedido la API");
    expect(textoDelLog()).toContain("no trae ámbitos ni roles");
    for (const token of [ajeno, sinPermisos]) expect(textoDelLog()).not.toContain(token);
  });
});

// --- Reglas del gestor (VerificadorEntra.verify_token) ------------------------

function claimsDelAgente(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return claimsEntra({
    audiencia: CLIENTE_GESTOR,
    scp: null,
    roles: ["Documentos.Leer"],
    oid: OID_AGENTE,
    nombre: null,
    azp: CLIENTE_API,
    extra,
  });
}

describe("verificarTokenGestor", () => {
  let validadorGestor: ValidadorEntra;

  beforeEach(() => {
    validadorGestor = new ValidadorEntra(TENANT, CLIENTE_GESTOR, { jwks });
  });

  it("tokenDelAgentePedidoPorLaApiPasa", async () => {
    const token = await firmarToken(clave, claimsDelAgente());

    const identidad = await verificarTokenGestor(validadorGestor, CLIENTE_API, token);

    expect(identidad).toMatchObject({ oid: OID_AGENTE, esAplicacion: true, appId: CLIENTE_API });
  });

  it("tokenDeUnaPersonaPorOboPasa", async () => {
    const claims = claimsEntra({
      audiencia: CLIENTE_GESTOR,
      scp: "Documentos.Gestionar",
      grupos: [GRUPO_MERCANTIL],
      azp: CLIENTE_API,
    });

    const identidad = await verificarTokenGestor(validadorGestor, CLIENTE_API, await firmarToken(clave, claims));

    expect(identidad).toMatchObject({ oid: OID_ANA, esAplicacion: false, grupos: new Set([GRUPO_MERCANTIL]) });
  });

  it("tokenSinScpNiRolesDaNull", async () => {
    const token = await firmarToken(clave, claimsEntra({ audiencia: CLIENTE_GESTOR, scp: null }));

    expect(await verificarTokenGestor(validadorGestor, CLIENTE_API, token)).toBeNull();
  });

  it("tokenDeOtraAppDaNull", async () => {
    const token = await firmarToken(clave, claimsDelAgente({ azp: CLIENTE_AJENO }));

    expect(await verificarTokenGestor(validadorGestor, CLIENTE_API, token)).toBeNull();
  });

  it("tokenDeAplicacionSinAzpDaNull", async () => {
    const claims = claimsDelAgente();
    delete claims.azp;

    expect(await verificarTokenGestor(validadorGestor, CLIENTE_API, await firmarToken(clave, claims))).toBeNull();
  });

  it("sinApiClientIdConfiguradoNingunTokenDeAplicacionPasa", async () => {
    const token = await firmarToken(clave, claimsDelAgente({ azp: "" }));

    expect(await verificarTokenGestor(validadorGestor, "", token)).toBeNull();
  });

  it("tokenParaOtraAudienciaDaNull", async () => {
    const token = await firmarToken(clave, claimsDelAgente({ aud: "api://otra-cosa" }));

    expect(await verificarTokenGestor(validadorGestor, CLIENTE_API, token)).toBeNull();
  });

  it("tokenNoValidoDaNull", async () => {
    expect(await verificarTokenGestor(validadorGestor, CLIENTE_API, "abc")).toBeNull();
  });
});

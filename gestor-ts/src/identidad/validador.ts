/**
 * Validación de tokens de acceso v2 de Entra ID, igual que `identidad/tokens_entra.py` y
 * `VerificadorEntra.verify_token` de `gestor/servidor_mcp.py`.
 *
 * jose verifica la firma; las claims se comprueban aquí con las reglas de PyJWT, porque jose es
 * más permisiva por defecto (acepta `aud` en lista y no mira si `iat` está en el futuro).
 *
 * El token nunca aparece en excepciones ni en el log: los errores llevan un mensaje genérico y
 * un `motivo` interno sacado de una lista cerrada.
 */

import {
  createRemoteJWKSet,
  decodeProtectedHeader,
  errors,
  jwtVerify,
  type JWTPayload,
  type JWTVerifyGetKey,
  type ProtectedHeaderParameters,
} from "jose";
import { crearRegistro } from "../registro.js";

const registro = crearRegistro("identidad.validador");

const AUTORIDAD_ENTRA = "https://login.microsoftonline.com";
const ALGORITMOS = ["RS256"];
// Entra siempre las emite; si falta alguna, el token no es de Entra.
const CLAIMS_OBLIGATORIAS = ["exp", "iat", "nbf", "iss", "aud", "tid", "oid"];
// Tolerancia ante relojes algo desincronizados al comprobar exp, nbf e iat.
const MARGEN_RELOJ_SEGUNDOS = 60;
// El JWKS de Entra se guarda cinco minutos, como el `PyJWKClient(lifespan=300, timeout=10)` de Python.
const CACHE_JWKS_MS = 300_000;
const PLAZO_JWKS_MS = 10_000;
export const MENSAJE_TOKEN_NO_VALIDO = "Token no válido";
// Motivos que apuntan a un problema de nuestro lado y no del token.
const MOTIVOS_DEL_SERVIDOR = new Set(["jwks", "inesperado"]);
// Los blancos de `str.split()` de Python, que no son los de `\s` de JS (U+FEFF sí está en `\s`;
// U+001C a U+001F y U+0085, no). Así un `scp` da los mismos ámbitos en los dos gestores.
// eslint-disable-next-line no-control-regex -- U+001C a U+001F son blancos en Python y tienen que estar.
const BLANCOS_DE_PYTHON = /[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]+/;

/**
 * No se ha podido validar un token.
 *
 * El mensaje nunca incluye el token. `motivo` es un código interno (por ejemplo, «caducado» o
 * «audiencia») que sirve para el log y los tests, nunca para el cliente.
 */
export class ErrorToken extends Error {
  readonly motivo: string;

  constructor(mensaje: string = MENSAJE_TOKEN_NO_VALIDO, motivo = "no_valido") {
    super(mensaje);
    this.name = "ErrorToken";
    this.motivo = motivo;
  }
}

/** Quién llama, según las claims de un token ya validado. No guarda el token. */
export interface Identidad {
  readonly oid: string;
  readonly nombre?: string;
  readonly tenant: string;
  readonly scopes: ReadonlySet<string>;
  readonly roles: ReadonlySet<string>;
  readonly grupos: ReadonlySet<string>;
  /** Verdadero si el token no trae `scp` y sí `roles` (flujo client credentials). */
  readonly esAplicacion: boolean;
  /** Claim `azp`: client id de la aplicación que pidió el token. */
  readonly appId?: string;
  /** Claims `aud` y `exp`, para poder mostrarlas sin volver a leer el token. */
  readonly audiencia: string;
  readonly expira: number;
}

export interface OpcionesValidador {
  /** Claves de firma; por defecto, el JWKS de Entra del tenant con caché. */
  jwks?: JWTVerifyGetKey;
  margenSegundos?: number;
}

/** El JWKS de Entra no responde o no se puede leer: es un problema nuestro, no del token. */
class ErrorConexionJwks extends Error {
  constructor(causa: unknown) {
    super("No se ha podido obtener el JWKS de Entra");
    this.name = `ErrorConexionJwks(${causa instanceof Error ? causa.name : typeof causa})`;
  }
}

function rechazo(motivo: string): ErrorToken {
  return new ErrorToken(MENSAJE_TOKEN_NO_VALIDO, motivo);
}

/** Valida tokens de acceso v2 de Entra ID emitidos para una aplicación concreta. */
export class ValidadorEntra {
  readonly emisor: string;
  private readonly jwks: JWTVerifyGetKey;
  private readonly margen: number;

  constructor(
    private readonly tenantId: string,
    private readonly audiencia: string,
    opciones: OpcionesValidador = {},
  ) {
    this.emisor = `${AUTORIDAD_ENTRA}/${tenantId}/v2.0`;
    this.jwks = opciones.jwks ?? jwksDeEntra(tenantId);
    this.margen = opciones.margenSegundos ?? MARGEN_RELOJ_SEGUNDOS;
  }

  /**
   * Comprueba firma, algoritmo, audiencia, emisor, fechas y tenant.
   *
   * Lanza `ErrorToken` con un mensaje genérico si algo falla. Puede consultar el JWKS de Entra
   * por red, con caché de cinco minutos.
   */
  async validar(token: string): Promise<Identidad> {
    let motivo: string;
    try {
      return await this.validarSinRegistrar(token);
    } catch (error) {
      // Cualquier fallo, también uno inesperado, rechaza el token.
      motivo = motivoDelRechazo(error);
    }
    // Se lanza fuera del `catch` para no encadenar el error original.
    registro.info(`Token de Entra rechazado: ${motivo}`);
    throw rechazo(motivo);
  }

  private async validarSinRegistrar(token: string): Promise<Identidad> {
    if (!this.tenantId || !this.audiencia) {
      registro.aviso("Falta configurar el tenant o la audiencia de Entra ID");
      throw rechazo("configuracion");
    }
    if (typeof token !== "string" || token.trim() === "") throw rechazo("formato");
    // Comprobaciones baratas antes de ir a por la clave (y quizá a la red).
    comprobarCabecera(token);

    // jose también comprueba `exp` y `nbf` con el mismo margen; el resto de reglas, abajo.
    const { payload } = await jwtVerify(token, this.jwks, {
      algorithms: ALGORITMOS,
      requiredClaims: CLAIMS_OBLIGATORIAS,
      clockTolerance: this.margen,
    });
    const expira = this.comprobarObligatoriasYFechas(payload);
    this.comprobarEmisorYAudiencia(payload);
    if (payload.tid !== this.tenantId) throw rechazo("tenant");
    return identidadDesdeClaims(payload, { tenant: this.tenantId, audiencia: this.audiencia, expira });
  }

  /** Obligatorias, `iat`, `nbf` y `exp`, en el orden y con las reglas de PyJWT. Devuelve `exp`. */
  private comprobarObligatoriasYFechas(claims: JWTPayload): number {
    // PyJWT da por ausente una claim con valor `null`.
    if (CLAIMS_OBLIGATORIAS.some((claim) => claims[claim] === undefined || claims[claim] === null)) {
      throw rechazo("falta_claim");
    }
    const ahora = Date.now() / 1000;
    if (fechaEntera(claims.iat, "no_valido") > ahora + this.margen) throw rechazo("aun_no_valido");
    if (fechaEntera(claims.nbf, "formato") > ahora + this.margen) throw rechazo("aun_no_valido");
    const expira = fechaEntera(claims.exp, "formato");
    if (expira <= ahora - this.margen) throw rechazo("caducado");
    return expira;
  }

  /** Emisor exacto, `aud` una cadena igual a la audiencia (`strict_aud`) y `sub`/`jti` cadenas si vienen. */
  private comprobarEmisorYAudiencia(claims: JWTPayload): void {
    if (claims.iss !== this.emisor) throw rechazo("emisor");
    if (esFalsoEnPython(claims.aud)) throw rechazo("falta_claim");
    if (claims.aud !== this.audiencia) throw rechazo("audiencia");
    for (const claim of ["sub", "jti"]) {
      if (Object.hasOwn(claims, claim) && typeof claims[claim] !== "string") throw rechazo("no_valido");
    }
  }
}

/**
 * Lo que el gestor exige además de un token válido, como `VerificadorEntra.verify_token`.
 *
 * El validador debe tener como audiencia el client id del gestor. Solo acepta tokens de
 * aplicación pedidos por la API (`azp === apiClientId`): así ni un token de otra aplicación ni
 * un ID token con roles pasan por el agente. Devuelve `null` (y el gestor responde 401) si el
 * token no vale.
 */
export async function verificarTokenGestor(
  validador: ValidadorEntra,
  apiClientId: string,
  token: string,
): Promise<Identidad | null> {
  let identidad: Identidad;
  try {
    identidad = await validador.validar(token);
  } catch (error) {
    // `ValidadorEntra` ya deja el motivo en el log, nunca el token.
    if (error instanceof ErrorToken) return null;
    throw error;
  }
  if (identidad.scopes.size === 0 && identidad.roles.size === 0) {
    registro.info("Token rechazado en el gestor: no trae ámbitos ni roles");
    return null;
  }
  if (identidad.esAplicacion && (!apiClientId || identidad.appId !== apiClientId)) {
    registro.info("Token de aplicación rechazado en el gestor: no lo ha pedido la API");
    return null;
  }
  return identidad;
}

/**
 * JWKS del tenant con caché de cinco minutos. Sin caché por `kid` que no caduque: una clave
 * retirada deja de valer en cuanto expira la caché del conjunto de claves.
 */
function jwksDeEntra(tenantId: string): JWTVerifyGetKey {
  const remoto = createRemoteJWKSet(new URL(`${AUTORIDAD_ENTRA}/${tenantId}/discovery/v2.0/keys`), {
    cacheMaxAge: CACHE_JWKS_MS,
    timeoutDuration: PLAZO_JWKS_MS,
  });
  return async (cabecera, token) => {
    try {
      return await remoto(cabecera, token);
    } catch (error) {
      // Los errores de jose que `motivoDeError` ya clasifica pasan tal cual: «clave» si no hay una
      // clave para el `kid` y «jwks» si Entra no responde a tiempo. Cualquier otro fallo al leer el
      // JWKS se envuelve para que también acabe en «jwks».
      const joseLoClasifica =
        error instanceof errors.JWKSNoMatchingKey ||
        error instanceof errors.JWKSMultipleMatchingKeys ||
        error instanceof errors.JWKSTimeout;
      throw joseLoClasifica ? error : new ErrorConexionJwks(error);
    }
  };
}

/** Como `jwt.get_unverified_header` y las comprobaciones previas de `tokens_entra.py`. */
function comprobarCabecera(token: string): void {
  if (token.split(".").length !== 3) throw rechazo("formato");
  let cabecera: ProtectedHeaderParameters;
  try {
    cabecera = decodeProtectedHeader(token);
  } catch {
    throw rechazo("formato");
  }
  if (Object.hasOwn(cabecera, "kid") && typeof cabecera.kid !== "string") throw rechazo("no_valido");
  if (typeof cabecera.alg !== "string" || !ALGORITMOS.includes(cabecera.alg)) throw rechazo("algoritmo");
  if (!cabecera.kid) throw rechazo("clave");
}

/** Una fecha como el `int(...)` de PyJWT: número finito, truncado. Si no lo es, el motivo de PyJWT. */
function fechaEntera(valor: unknown, motivoSiNoVale: string): number {
  if (typeof valor !== "number" || !Number.isFinite(valor)) throw rechazo(motivoSiNoVale);
  return Math.trunc(valor);
}

/** `not valor` de Python para lo que puede salir de un JSON (`null` ya se ha tratado antes). */
function esFalsoEnPython(valor: unknown): boolean {
  if (Array.isArray(valor)) return valor.length === 0;
  if (typeof valor === "object" && valor !== null) return Object.keys(valor).length === 0;
  return valor === "" || valor === 0 || valor === false;
}

function motivoDelRechazo(error: unknown): string {
  if (error instanceof ErrorToken) return error.motivo;
  const motivo = motivoDeError(error);
  if (MOTIVOS_DEL_SERVIDOR.has(motivo)) {
    const tipo = error instanceof Error ? error.name : typeof error;
    registro.aviso(`No se ha podido validar un token de Entra (${motivo}, ${tipo})`);
  }
  return motivo;
}

/** Del error de jose al mismo motivo que daría la excepción equivalente de PyJWT. */
function motivoDeError(error: unknown): string {
  if (error instanceof errors.JWTExpired) return "caducado";
  if (error instanceof errors.JWTClaimValidationFailed) return motivoDeClaim(error);
  if (error instanceof errors.JWSSignatureVerificationFailed) return "firma";
  if (error instanceof errors.JWKSTimeout || error instanceof ErrorConexionJwks) return "jwks";
  if (error instanceof errors.JWKSNoMatchingKey || error instanceof errors.JWKSMultipleMatchingKeys) return "clave";
  if (error instanceof errors.JOSEAlgNotAllowed) return "algoritmo";
  if (error instanceof errors.JWSInvalid || error instanceof errors.JWTInvalid) return "formato";
  if (error instanceof errors.JOSEError) return "no_valido";
  return "inesperado";
}

/** Lo que jose comprueba de las claims antes que nosotros, con el motivo de PyJWT. */
function motivoDeClaim(error: errors.JWTClaimValidationFailed): string {
  if (error.reason === "missing" || error.payload[error.claim] === null) return "falta_claim";
  if (error.claim === "nbf" && error.reason === "check_failed") return "aun_no_valido";
  // PyJWT: `iat` que no es un número da InvalidIssuedAtError; `exp` o `nbf`, DecodeError.
  return error.claim === "iat" ? "no_valido" : "formato";
}

interface DatosVerificados {
  tenant: string;
  audiencia: string;
  expira: number;
}

function identidadDesdeClaims(claims: JWTPayload, verificados: DatosVerificados): Identidad {
  const oid = cadena(claims, "oid");
  if (!oid) throw rechazo("claims");
  const scp = cadena(claims, "scp");
  const roles = conjunto(claims, "roles");
  return Object.freeze({
    oid,
    nombre: cadena(claims, "name"),
    tenant: verificados.tenant,
    scopes: new Set(scp ? scp.split(BLANCOS_DE_PYTHON).filter((ambito) => ambito !== "") : []),
    roles,
    grupos: conjunto(claims, "groups"),
    esAplicacion: scp === undefined && roles.size > 0,
    appId: cadena(claims, "azp"),
    audiencia: verificados.audiencia,
    expira: verificados.expira,
  });
}

function cadena(claims: JWTPayload, nombre: string): string | undefined {
  const valor = claims[nombre];
  if (valor === undefined || valor === null) return undefined;
  if (typeof valor !== "string") throw rechazo("claims");
  return valor;
}

function conjunto(claims: JWTPayload, nombre: string): Set<string> {
  const valor = claims[nombre];
  if (valor === undefined || valor === null) return new Set();
  if (!Array.isArray(valor) || !valor.every((elemento): elemento is string => typeof elemento === "string")) {
    throw rechazo("claims");
  }
  return new Set(valor);
}

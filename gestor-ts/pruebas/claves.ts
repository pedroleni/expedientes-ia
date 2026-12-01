/**
 * Clave RSA de prueba y tokens con las claims de Entra ID v2, sin red. Es el equivalente de
 * `backend/tests/identidad/claves_prueba.py`.
 *
 * Se crea una clave con `crearClaveDePrueba()`, se inyecta `jwksFalso(clave)` en
 * `new ValidadorEntra(..., { jwks })` y se firman tokens con `firmarToken(clave, claimsEntra(...))`.
 */

import {
  errors,
  exportJWK,
  generateKeyPair,
  importJWK,
  SignJWT,
  type JWK,
  type JWTHeaderParameters,
  type JWTVerifyGetKey,
} from "jose";

export const TENANT = "11111111-1111-4111-8111-111111111111";
export const OTRO_TENANT = "99999999-9999-4999-8999-999999999999";
export const CLIENTE_API = "22222222-2222-4222-8222-222222222222";
export const CLIENTE_GESTOR = "33333333-3333-4333-8333-333333333333";
export const CLIENTE_WEB = "44444444-4444-4444-8444-444444444444";
export const OID_ANA = "55555555-5555-4555-8555-555555555555";
export const GRUPO_MERCANTIL = "66666666-6666-4666-8666-666666666666";
export const GRUPO_LABORAL = "77777777-7777-4777-8777-777777777777";

const KID_POR_DEFECTO = "clave-prueba";

/** Emisor de los tokens v2 de Entra para un tenant. */
export function emisor(tenant: string = TENANT): string {
  return `https://login.microsoftonline.com/${tenant}/v2.0`;
}

export interface ClaveDePrueba {
  kid: string;
  privada: CryptoKey;
  jwkPublica: JWK;
}

/** Par RSA de 2048 bits generado en el momento, con su `kid`. */
export async function crearClaveDePrueba(kid: string = KID_POR_DEFECTO): Promise<ClaveDePrueba> {
  const { publicKey, privateKey } = await generateKeyPair("RS256", { modulusLength: 2048 });
  const jwkPublica = { ...(await exportJWK(publicKey)), kid, use: "sig", alg: "RS256" };
  return { kid, privada: privateKey, jwkPublica };
}

/** Firma con RS256 y el `kid` de la clave; la cabecera extra puede pisarlo (`kid: undefined` lo quita). */
export function firmarToken(
  clave: ClaveDePrueba,
  claims: Record<string, unknown>,
  cabecera: Partial<JWTHeaderParameters> = {},
): Promise<string> {
  return new SignJWT(claims)
    .setProtectedHeader({ alg: "RS256", kid: clave.kid, ...cabecera })
    .sign(clave.privada);
}

/** `JWTVerifyGetKey` que sustituye al JWKS de Entra y cuenta cuántas veces se consulta. */
export type JwksFalso = JWTVerifyGetKey & { readonly consultas: number };

/** Devuelve la clave pública cuyo `kid` coincide, o `JWKSNoMatchingKey` como `createRemoteJWKSet`. */
export function jwksFalso(...claves: ClaveDePrueba[]): JwksFalso {
  const porKid = new Map(claves.map((clave) => [clave.kid, clave.jwkPublica]));
  let consultas = 0;
  const obtenerClave: JWTVerifyGetKey = async (cabecera) => {
    consultas += 1;
    const jwk = cabecera.kid === undefined ? undefined : porKid.get(cabecera.kid);
    if (jwk === undefined) {
      throw new errors.JWKSNoMatchingKey("No hay ninguna clave con ese kid");
    }
    return importJWK(jwk, "RS256");
  };
  return Object.defineProperty(obtenerClave, "consultas", { get: () => consultas }) as JwksFalso;
}

export interface OpcionesClaims {
  tenant?: string;
  audiencia?: string;
  /** `null` quita la claim (token de aplicación). */
  scp?: string | null;
  roles?: string[];
  grupos?: string[];
  oid?: string;
  /** `null` quita la claim. */
  nombre?: string | null;
  azp?: string;
  caducaEn?: number;
  /** Claims que se añaden o pisan tal cual, como el `**extra` de Python. */
  extra?: Record<string, unknown>;
}

/**
 * Claims de un token de acceso v2 de Entra.
 *
 * Por defecto, un token delegado de Ana para la API. Con `scp: null` y `roles` se obtiene un
 * token de aplicación (client credentials).
 */
export function claimsEntra(opciones: OpcionesClaims = {}): Record<string, unknown> {
  const {
    tenant = TENANT,
    audiencia = CLIENTE_API,
    scp = "Expedientes.Usar",
    roles,
    grupos,
    oid = OID_ANA,
    nombre = "Ana Mercantil",
    azp = CLIENTE_WEB,
    caducaEn = 3600,
    extra = {},
  } = opciones;
  const ahora = Math.floor(Date.now() / 1000);
  const claims: Record<string, unknown> = {
    aud: audiencia,
    iss: emisor(tenant),
    iat: ahora - 60,
    nbf: ahora - 60,
    exp: ahora + caducaEn,
    tid: tenant,
    oid,
    sub: `sujeto-${oid}`,
    azp,
    azpacr: "1",
    ver: "2.0",
  };
  if (nombre !== null) claims.name = nombre;
  if (scp !== null) claims.scp = scp;
  if (roles !== undefined) claims.roles = roles;
  if (grupos !== undefined) claims.groups = grupos;
  return { ...claims, ...extra };
}

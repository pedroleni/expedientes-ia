import { InteractionRequiredAuthError } from "@azure/msal-browser";
import type { z } from "zod";

export class ErrorApi extends Error {
  readonly estado: number;
  constructor(estado: number, mensaje: string) {
    super(mensaje);
    this.name = "ErrorApi";
    this.estado = estado;
  }
}

export type ObtenerToken = () => Promise<string>;

const MENSAJE_FORMATO_INESPERADO = "La respuesta del servidor no tiene el formato esperado";

async function tokenMsal(): Promise<string> {
  const { pca, ALCANCES_API } = await import("../auth/msal");
  const cuenta = pca.getActiveAccount() ?? pca.getAllAccounts()[0];
  try {
    const r = await pca.acquireTokenSilent({ scopes: ALCANCES_API, account: cuenta });
    return r.accessToken;
  } catch (e) {
    if (e instanceof InteractionRequiredAuthError) {
      await pca.acquireTokenRedirect({ scopes: ALCANCES_API, account: cuenta });
      return new Promise<string>(() => undefined); // la página se redirige
    }
    throw e;
  }
}

let obtenerToken: ObtenerToken = tokenMsal;

/** Permite inyectar la obtención del token (por ejemplo, en pruebas). */
export function fijarObtenerToken(f: ObtenerToken): void {
  obtenerToken = f;
}

async function mensajeDeError(r: Response): Promise<string> {
  try {
    const cuerpo: unknown = await r.json();
    if (typeof cuerpo === "object" && cuerpo !== null && "detail" in cuerpo) {
      const d = cuerpo.detail;
      if (typeof d === "string") return d;
    }
  } catch {
    // cuerpo sin JSON: se usa el mensaje genérico
  }
  return "Error " + r.status;
}

export async function pedir<T>(ruta: string, esquema: z.ZodType<T>, init: RequestInit = {}): Promise<T> {
  const token = await obtenerToken();
  const cabeceras = new Headers(init.headers);
  cabeceras.set("Authorization", "Bearer " + token);
  const base = (import.meta.env.VITE_API_URL as string | undefined) ?? "";
  const r = await fetch(base + ruta, { ...init, headers: cabeceras });
  if (!r.ok) throw new ErrorApi(r.status, await mensajeDeError(r));
  const resultado = esquema.safeParse(await r.json());
  if (!resultado.success) {
    console.error("Respuesta de " + ruta + " con formato inesperado", resultado.error.issues);
    throw new ErrorApi(r.status, MENSAJE_FORMATO_INESPERADO);
  }
  return resultado.data;
}

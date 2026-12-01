/** Quién llama a una herramienta MCP, según el token ya validado. Porta `Llamante` de `gestor/servidor_mcp.py`. */

import type { AuthInfo } from "@modelcontextprotocol/sdk/server/auth/types.js";
import type { Identidad } from "../identidad/validador.js";

export const ROL_LEER = "Documentos.Leer";
export const AMBITO_GESTIONAR = "Documentos.Gestionar";

/**
 * Se construye solo desde la `Identidad` que devuelve la validación del token: nunca con datos de
 * la petición. Es inmutable y copia los conjuntos, así que nadie lo cambia después.
 */
export class Llamante {
  readonly oid: string;
  readonly esAplicacion: boolean;
  readonly scopes: ReadonlySet<string>;
  readonly roles: ReadonlySet<string>;
  readonly grupos: ReadonlySet<string>;

  constructor(identidad: Identidad) {
    this.oid = identidad.oid;
    this.esAplicacion = identidad.esAplicacion;
    this.scopes = new Set(identidad.scopes);
    this.roles = new Set(identidad.roles);
    this.grupos = new Set(identidad.grupos);
    Object.freeze(this);
  }

  /** Token de aplicación con el rol de lectura. */
  get esAgente(): boolean {
    return this.esAplicacion && this.roles.has(ROL_LEER);
  }

  /** Token delegado con el ámbito de gestión. */
  get esPersona(): boolean {
    return !this.esAplicacion && this.scopes.has(AMBITO_GESTIONAR);
  }

  /** Comparte algún grupo con la lista indicada. */
  comparteGrupoCon(grupos: readonly string[]): boolean {
    return grupos.some((grupo) => this.grupos.has(grupo));
  }
}

/**
 * El llamante que la autenticación dejó en la petición, o `null` si no hay. Solo vale un `Llamante`
 * creado por el propio gestor: nada que venga como JSON puede hacerse pasar por uno.
 */
export function llamanteDe(acceso: AuthInfo | undefined): Llamante | null {
  const llamante = acceso?.extra?.llamante;
  return llamante instanceof Llamante ? llamante : null;
}

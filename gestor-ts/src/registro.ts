/** Log del gestor: una línea por suceso, con el módulo delante. Nunca recibe tokens, secretos ni texto de documentos. */

export interface Registro {
  info(mensaje: string): void;
  aviso(mensaje: string): void;
}

export function crearRegistro(modulo: string): Registro {
  return {
    info: (mensaje) => console.info(`[${modulo}] ${mensaje}`),
    aviso: (mensaje) => console.warn(`[${modulo}] ${mensaje}`),
  };
}

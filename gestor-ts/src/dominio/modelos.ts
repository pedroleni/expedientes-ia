/** Tipos de documento que reconoce el sistema (la misma unión que en Python). */
export type TipoDocumento =
  | "demanda"
  | "contestacion"
  | "sentencia"
  | "auto"
  | "providencia"
  | "diligencia"
  | "escrito"
  | "contrato"
  | "otro";

/** Expediente candidato para un documento. Los campos en snake_case son el contrato JSON de MCP. */
export interface Candidato {
  id: string;
  numero_procedimiento: string;
  titulo: string;
  nifs: string[];
  grupo: string;
  puntuacion: number;
}

/** Máximo de candidatos que devuelve una búsqueda. */
export const MAX_CANDIDATOS = 5;

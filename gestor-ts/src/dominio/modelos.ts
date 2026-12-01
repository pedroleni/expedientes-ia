/** Tipos de documento que reconoce el sistema (los mismos que en Python). */
export const TIPOS_DOCUMENTO = [
  "demanda",
  "contestacion",
  "sentencia",
  "auto",
  "providencia",
  "diligencia",
  "escrito",
  "contrato",
  "otro",
] as const;

export type TipoDocumento = (typeof TIPOS_DOCUMENTO)[number];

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

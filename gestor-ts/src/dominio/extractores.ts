/** Extractores deterministas sobre el texto de un documento. Portan `agente/extractores.py`. */

const RE_PROCEDIMIENTO = /\b\d{1,5}\/\d{4}\b/g;
const RE_NIF_CON_GUIONES = /\b(?:\d{8}-?[A-Z]|[ABCDEFGHJNPQRSUVW]-?\d{7}-?[0-9A-J])\b/gi;

function sinDuplicados(valores: string[]): string[] {
  return [...new Set(valores)];
}

/** Números de procedimiento (p. ej. 214/2026), sin duplicados y en orden de aparición. */
export function extraerNumerosProcedimiento(texto: string): string[] {
  return sinDuplicados(texto.match(RE_PROCEDIMIENTO) ?? []);
}

/** NIF y CIF del texto, normalizados a mayúsculas y sin guiones. */
export function extraerNifs(texto: string): string[] {
  const encontrados = (texto.match(RE_NIF_CON_GUIONES) ?? []).map((nif) => nif.replaceAll("-", "").toUpperCase());
  return sinDuplicados(encontrados);
}

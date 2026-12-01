/** Extractores deterministas sobre el texto de un documento. Portan `agente/extractores.py`. */

// `\b` de JS es ASCII y el de Python es Unicode: se imita con lookarounds sobre letras, números y «_».
const INICIO = String.raw`(?<![\p{L}\p{N}_])`;
const FIN = String.raw`(?![\p{L}\p{N}_])`;
const RE_PROCEDIMIENTO = new RegExp(`${INICIO}\\d{1,5}/\\d{4}${FIN}`, "gu");
const RE_NIF_CON_GUIONES = new RegExp(
  `${INICIO}(?:\\d{8}-?[A-Z]|[ABCDEFGHJNPQRSUVW]-?\\d{7}-?[0-9A-J])${FIN}`,
  "giu",
);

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

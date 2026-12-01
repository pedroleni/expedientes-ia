/** Extracción del texto de los PDF que llegan a la bandeja del gestor. Porta `gestor/texto.py`. */

import { extractText, getDocumentProxy } from "unpdf";

const CABECERA_PDF = Buffer.from("%PDF-");

/**
 * Texto de todas las páginas, separadas por un salto de línea.
 *
 * Lanza `Error("no_es_pdf")` si los bytes no son un PDF legible y
 * `Error("sin_texto")` si el PDF no tiene capa de texto (por ejemplo, un escaneo).
 */
export async function extraerTexto(pdf: Buffer): Promise<string> {
  if (!pdf.subarray(0, CABECERA_PDF.length).equals(CABECERA_PDF)) {
    throw new Error("no_es_pdf");
  }
  let paginas: string[];
  try {
    // unpdf se queda con el búfer que recibe: se le da una copia.
    const documento = await getDocumentProxy(new Uint8Array(pdf));
    paginas = (await extractText(documento, { mergePages: false })).text;
  } catch {
    // El PDF viene de fuera: cualquier fallo al leerlo es «no es un PDF».
    throw new Error("no_es_pdf");
  }
  // Postgres no admite el carácter nulo en columnas de texto.
  const texto = paginas.join("\n").replaceAll("\x00", "").trim();
  if (!texto) {
    throw new Error("sin_texto");
  }
  return texto;
}

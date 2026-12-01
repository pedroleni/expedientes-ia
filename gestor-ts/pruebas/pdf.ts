/**
 * PDF mínimos para los tests, como `pdf_con_texto` y `pdf_sin_texto` de `backend/tests/gestor/apoyo.py`
 * (allí con fpdf2). Una página A4 con Helvetica y codificación WinAnsi: basta para el español.
 */

/** Escapa una línea para un literal de cadena de PDF. */
function literal(linea: string): string {
  return linea.replaceAll("\\", "\\\\").replaceAll("(", "\\(").replaceAll(")", "\\)");
}

function construirPdf(contenido: string | null): Buffer {
  const recursos = "<< /Font << /F1 4 0 R >> >>";
  const pagina =
    contenido === null
      ? `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources ${recursos} >>`
      : `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources ${recursos} /Contents 5 0 R >>`;
  const objetos = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    pagina,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
  ];
  if (contenido !== null) {
    const bytes = Buffer.byteLength(contenido, "latin1");
    objetos.push(`<< /Length ${bytes} >>\nstream\n${contenido}\nendstream`);
  }

  let pdf = "%PDF-1.4\n";
  const posiciones: number[] = [];
  objetos.forEach((objeto, indice) => {
    posiciones.push(Buffer.byteLength(pdf, "latin1"));
    pdf += `${indice + 1} 0 obj\n${objeto}\nendobj\n`;
  });
  const inicioXref = Buffer.byteLength(pdf, "latin1");
  pdf += `xref\n0 ${objetos.length + 1}\n0000000000 65535 f \n`;
  for (const posicion of posiciones) pdf += `${String(posicion).padStart(10, "0")} 00000 n \n`;
  pdf += `trailer\n<< /Size ${objetos.length + 1} /Root 1 0 R >>\nstartxref\n${inicioXref}\n%%EOF\n`;
  return Buffer.from(pdf, "latin1");
}

/** PDF de una página con el texto indicado, una línea del PDF por cada línea del texto. */
export function pdfConTexto(texto: string): Buffer {
  const lineas = texto.split("\n").map((linea) => `(${literal(linea)}) Tj T*`);
  return construirPdf(`BT /F1 12 Tf 14 TL 50 800 Td ${lineas.join(" ")} ET`);
}

/** PDF válido con una página en blanco: no hay texto que extraer. */
export function pdfSinTexto(): Buffer {
  return construirPdf(null);
}

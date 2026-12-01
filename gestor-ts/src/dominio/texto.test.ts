import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { extraerNifs, extraerNumerosProcedimiento } from "./extractores.js";
import { extraerTexto } from "./texto.js";

const CARPETA_PDF = join(import.meta.dirname, "../../../backend/datos/pdf");
const PARIDAD = JSON.parse(readFileSync(join(import.meta.dirname, "../../pruebas/paridad-pdf.json"), "utf-8")) as Record<
  string,
  { numeros_procedimiento: string[]; nifs: string[]; texto: string }
>;
const PDFS = readdirSync(CARPETA_PDF).filter((nombre) => nombre.endsWith(".pdf"));

describe("extraerTexto", () => {
  it("cubre los 12 PDF de demo", () => {
    expect(PDFS).toHaveLength(12);
    expect(Object.keys(PARIDAD).sort()).toEqual([...PDFS].sort());
  });

  it.each(PDFS)("%s da lo mismo que pypdf", async (nombre) => {
    const texto = await extraerTexto(readFileSync(join(CARPETA_PDF, nombre)));
    const esperado = PARIDAD[nombre]!;
    expect(extraerNumerosProcedimiento(texto)).toEqual(esperado.numeros_procedimiento);
    expect(extraerNifs(texto)).toEqual(esperado.nifs);
  });

  it.each(PDFS)("%s da el mismo texto que pypdf, salvo espacios", async (nombre) => {
    const texto = await extraerTexto(readFileSync(join(CARPETA_PDF, nombre)));
    const compacto = (valor: string): string => valor.replace(/\s+/g, " ").trim();
    expect(compacto(texto)).toBe(compacto(PARIDAD[nombre]!.texto));
  });

  it("rechaza lo que no empieza por %PDF-", async () => {
    await expect(extraerTexto(Buffer.from("esto no es un pdf"))).rejects.toThrow("no_es_pdf");
  });

  it("rechaza un PDF corrupto", async () => {
    await expect(extraerTexto(Buffer.from("%PDF-1.4 basura"))).rejects.toThrow("no_es_pdf");
  });
});

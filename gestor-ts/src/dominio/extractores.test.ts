import { describe, expect, it } from "vitest";
import { extraerNifs, extraerNumerosProcedimiento } from "./extractores.js";

const TEXTO = "Procedimiento ordinario 214/2026 promovido por Nordelia S.L. (B12345674) ante el juzgado.";

describe("extractores", () => {
  it("extrae el número de procedimiento y los NIF", () => {
    expect(extraerNumerosProcedimiento(TEXTO)).toEqual(["214/2026"]);
    expect(extraerNifs(TEXTO)).toEqual(["B12345674"]);
  });

  it("devuelve los números sin duplicados y en orden de aparición", () => {
    expect(extraerNumerosProcedimiento("9/2025, 214/2026 y otra vez 9/2025")).toEqual(["9/2025", "214/2026"]);
  });

  it("normaliza los NIF a mayúsculas y sin guiones", () => {
    expect(extraerNifs("NIF 12345678z y CIF b12345674")).toEqual(["12345678Z", "B12345674"]);
    expect(extraerNifs("CIF B-12345674")).toEqual(["B12345674"]);
    expect(extraerNifs("NIF 12345678Z y CIF B12345674")).toEqual(["12345678Z", "B12345674"]);
  });

  it("no encuentra nada en un texto sin datos", () => {
    expect(extraerNifs("sin datos")).toEqual([]);
    expect(extraerNumerosProcedimiento("sin datos")).toEqual([]);
  });

  it("respeta los límites de palabra Unicode como Python", () => {
    expect(extraerNumerosProcedimiento("n.º214/2026")).toEqual([]);
    expect(extraerNumerosProcedimiento("n.º 214/2026")).toEqual(["214/2026"]);
    expect(extraerNifs("ñB12345674")).toEqual([]);
    expect(extraerNifs("B12345674ñ")).toEqual([]);
    expect(extraerNifs("(B12345674)")).toEqual(["B12345674"]);
  });
});

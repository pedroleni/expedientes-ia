import { describe, expect, it } from "vitest";
import { comprobarBaseDeTest } from "./base-de-test.js";

describe("comprobarBaseDeTest", () => {
  it("acepta una base cuyo nombre contiene test", () => {
    expect(() =>
      comprobarBaseDeTest("postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts"),
    ).not.toThrow();
  });

  it("rechaza la base de la demo", () => {
    expect(() => comprobarBaseDeTest("postgresql://expedientes:expedientes@localhost:5433/expedientes")).toThrow(
      "solo se trabaja contra una base de test",
    );
  });

  it("no mira el usuario ni el host, solo el nombre de la base", () => {
    expect(() => comprobarBaseDeTest("postgresql://test:test@test:5433/expedientes")).toThrow();
  });

  it("una URL que no vale no sale en el mensaje", () => {
    expect(() => comprobarBaseDeTest("no es una url secreta")).toThrow(
      expect.objectContaining({ message: expect.not.stringContaining("secreta") as unknown }),
    );
  });
});

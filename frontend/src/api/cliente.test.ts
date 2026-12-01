import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { ErrorApi, fijarObtenerToken, pedir } from "./cliente";
import { esquemaYo } from "./esquemas";

const servidor = setupServer();

beforeAll(() => servidor.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  servidor.resetHandlers();
  vi.restoreAllMocks();
});
afterAll(() => servidor.close());
beforeEach(() => {
  fijarObtenerToken(() => Promise.resolve("token-de-prueba"));
  import.meta.env.VITE_API_URL = "http://localhost:3000";
});

describe("pedir", () => {
  it("devuelve_la_respuesta_validada", async () => {
    const yo = { oid: "o1", nombre: null, roles: [], grupos: [], scopes: [], aud: "api", exp: 1 };
    servidor.use(http.get("http://localhost:3000/yo", () => HttpResponse.json(yo)));

    await expect(pedir("/yo", esquemaYo)).resolves.toEqual(yo);
  });

  it("respuesta_con_formato_inesperado_da_error_api_y_registra_los_problemas", async () => {
    servidor.use(http.get("http://localhost:3000/yo", () => HttpResponse.json({ oid: 7 })));
    const consola = vi.spyOn(console, "error").mockImplementation(() => undefined);

    const error: unknown = await pedir("/yo", esquemaYo).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ErrorApi);
    expect((error as ErrorApi).estado).toBe(200);
    expect((error as ErrorApi).message).toBe("La respuesta del servidor no tiene el formato esperado");
    expect(consola).toHaveBeenCalledTimes(1);
    const problemas = consola.mock.calls[0].find(Array.isArray) as { path: unknown[] }[] | undefined;
    expect(problemas?.map((p) => p.path[0])).toContain("oid");
  });
});

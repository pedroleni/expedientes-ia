import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { crearClienteConsultas, reintentar } from "./consultas";
import { ErrorApi, fijarObtenerToken } from "./cliente";
import { Documento } from "../pantallas/Documento";

let peticiones = 0;
const servidor = setupServer(
  http.get("http://localhost:3000/documentos/d1", () => {
    peticiones += 1;
    return HttpResponse.json({ detail: "Documento no encontrado" }, { status: 404 });
  }),
);

beforeAll(() => servidor.listen({ onUnhandledRequest: "error" }));
afterEach(() => servidor.resetHandlers());
afterAll(() => servidor.close());
beforeEach(() => {
  peticiones = 0;
  fijarObtenerToken(() => Promise.resolve("token-de-prueba"));
  import.meta.env.VITE_API_URL = "http://localhost:3000";
});

describe("reintentar", () => {
  it("no_reintenta_los_errores_4xx", () => {
    for (const estado of [400, 401, 403, 404, 409, 422, 499]) {
      expect(reintentar(0, new ErrorApi(estado, "Error"))).toBe(false);
    }
  });

  it("reintenta_los_5xx_y_los_fallos_de_red_hasta_dos_veces", () => {
    for (const error of [new ErrorApi(500, "Error"), new ErrorApi(503, "Error"), new TypeError("Failed to fetch")]) {
      expect(reintentar(0, error)).toBe(true);
      expect(reintentar(1, error)).toBe(true);
      expect(reintentar(2, error)).toBe(false);
    }
  });
});

describe("crearClienteConsultas", () => {
  it("un_404_se_muestra_sin_reintentos", async () => {
    render(
      <QueryClientProvider client={crearClienteConsultas()}>
        <Documento id="d1" />
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Documento no encontrado");
    expect(peticiones).toBe(1);
  });
});

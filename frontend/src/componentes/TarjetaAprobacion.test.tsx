import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { TarjetaAprobacion } from "./TarjetaAprobacion";
import { fijarObtenerToken } from "../api/cliente";
import type { Documento } from "../api/esquemas";

const texto = "Demanda de Nordelia S.L. contra Vexa. Procedimiento 214/2026.";
const doc: Documento = {
  documento_id: "d1",
  nombre_archivo: "escrito-01.pdf",
  estado: "pendiente_revision",
  linea_tiempo: [],
  propuesta: { expediente_id: "EXP-003", tipo_documento: "demanda", confianza: 0.82, motivo: "Coinciden las partes", citas: [{ inicio: 0, fin: 7 }] },
  validacion: { ok: false, motivos: ["procedimiento_no_coincide"] },
  texto,
  candidatos: [
    { id: "EXP-003", numero_procedimiento: "214/2026", titulo: "Nordelia S.L. contra Vexa", grupo: "g1", puntuacion: 0.91 },
    { id: "EXP-005", numero_procedimiento: "310/2026", titulo: "Otro asunto", grupo: "g1", puntuacion: 0.4 },
  ],
  puede_decidir: true,
};

let cuerpos: unknown[] = [];
const servidor = setupServer(
  http.post("http://localhost:3000/hilos/d1/decision", async ({ request }) => {
    cuerpos.push(await request.json());
    return HttpResponse.json({ ...doc, estado: "archivado", puede_decidir: false });
  }),
);

beforeAll(() => servidor.listen({ onUnhandledRequest: "error" }));
afterEach(() => servidor.resetHandlers());
afterAll(() => servidor.close());
beforeEach(() => {
  cuerpos = [];
  fijarObtenerToken(() => Promise.resolve("token-de-prueba"));
  import.meta.env.VITE_API_URL = "http://localhost:3000";
});

function pintar() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const espia = vi.spyOn(qc, "invalidateQueries");
  render(
    <QueryClientProvider client={qc}>
      <TarjetaAprobacion documento={doc} />
    </QueryClientProvider>,
  );
  return espia;
}

describe("TarjetaAprobacion", () => {
  it("muestra_motivos_traducidos", () => {
    pintar();
    expect(screen.getByText("El número de procedimiento no coincide con el del expediente")).toBeInTheDocument();
    expect(screen.getByText("82 %")).toBeInTheDocument();
    // El id del expediente propuesto, junto a su número y título.
    expect(screen.getByText("(EXP-003)")).toBeInTheDocument();
  });

  it("aprobar_envia_decision", async () => {
    pintar();
    await userEvent.click(screen.getByRole("button", { name: "Aprobar" }));
    await waitFor(() => expect(cuerpos).toEqual([{ accion: "aprobar" }]));
  });

  it("desplegable_de_corregir_muestra_el_id_de_cada_expediente", () => {
    pintar();
    expect(screen.getByRole("option", { name: "214/2026 · Nordelia S.L. contra Vexa (EXP-003)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "310/2026 · Otro asunto (EXP-005)" })).toBeInTheDocument();
  });

  it("corregir_exige_elegir_expediente", async () => {
    pintar();
    await userEvent.click(screen.getByRole("button", { name: "Corregir" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Elige un expediente");
    expect(cuerpos).toEqual([]);
    await userEvent.selectOptions(screen.getByLabelText("Expediente correcto"), "EXP-005");
    await userEvent.click(screen.getByRole("button", { name: "Corregir" }));
    await waitFor(() => expect(cuerpos).toEqual([{ accion: "corregir", expediente_id: "EXP-005" }]));
  });

  it("rechazar_exige_comentario", async () => {
    pintar();
    await userEvent.click(screen.getByRole("button", { name: "Rechazar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Escribe un comentario");
    expect(cuerpos).toEqual([]);
    await userEvent.type(screen.getByLabelText("Comentario del rechazo"), "No corresponde");
    await userEvent.click(screen.getByRole("button", { name: "Rechazar" }));
    await waitFor(() => expect(cuerpos).toEqual([{ accion: "rechazar", comentario: "No corresponde" }]));
  });

  it("conflicto_409_refresca_y_muestra_mensaje", async () => {
    servidor.use(
      http.post("http://localhost:3000/hilos/d1/decision", () =>
        HttpResponse.json({ detail: "El documento ya no está pendiente" }, { status: 409 }),
      ),
    );
    const espia = pintar();
    await userEvent.click(screen.getByRole("button", { name: "Aprobar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("El documento ya no está pendiente");
    const claves = espia.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey));
    expect(claves).toContain(JSON.stringify(["documento", "d1"]));
    expect(claves).toContain(JSON.stringify(["pendientes"]));
  });
});

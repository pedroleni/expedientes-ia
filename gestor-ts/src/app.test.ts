import request from "supertest";
import { describe, expect, it } from "vitest";
import { crearApp } from "./app.js";
import { leerAjustes } from "./config.js";
import { crearPool } from "./db.js";

describe("GET /salud", () => {
  it("responde 200 con el estado ok", async () => {
    const pool = crearPool("postgresql://nadie@localhost:1/ninguna");
    const app = crearApp({ ajustes: leerAjustes({}), pool });
    const respuesta = await request(app).get("/salud");
    expect(respuesta.status).toBe(200);
    expect(respuesta.body).toEqual({ estado: "ok" });
    await pool.end();
  });
});

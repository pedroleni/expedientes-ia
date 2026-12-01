import express from "express";
import request from "supertest";
import { afterEach, describe, expect, it, vi } from "vitest";
import { crearApp, errorInesperado } from "./app.js";
import { leerAjustes } from "./config.js";
import { crearPool } from "./db.js";

afterEach(() => {
  vi.restoreAllMocks();
});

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

describe("errorInesperado", () => {
  const MENSAJE_INTERNO = "se ha caído Postgres en 10.0.0.7 con B12345674";

  /** Una app con una ruta que falla y el manejador de errores del gestor. */
  function appQueFalla(antesDeFallar: (respuesta: express.Response) => void): express.Express {
    const app = express();
    // Fuera de `test`, Express escribe en la consola los errores que le llegan con la respuesta empezada.
    app.set("env", "development");
    app.get("/falla", (_peticion, respuesta, siguiente) => {
      antesDeFallar(respuesta);
      siguiente(new Error(MENSAJE_INTERNO));
    });
    app.use(errorInesperado);
    return app;
  }

  function espiarConsola(): string[] {
    const lineas: string[] = [];
    for (const nivel of ["log", "info", "warn", "error", "debug"] as const) {
      vi.spyOn(console, nivel).mockImplementation((...argumentos: unknown[]) => {
        lineas.push(argumentos.map((argumento) => (argumento instanceof Error ? argumento.stack : String(argumento))).join(" "));
      });
    }
    return lineas;
  }

  it("responde 500 sin el mensaje y en el log solo el tipo", async () => {
    const lineas = espiarConsola();

    const respuesta = await request(appQueFalla(() => undefined)).get("/falla");

    expect(respuesta.status).toBe(500);
    expect(respuesta.body).toEqual({ detail: "Internal Server Error" });
    expect(lineas.join("\n")).toContain("Error inesperado al atender una petición (Error)");
    expect(lineas.join("\n")).not.toContain(MENSAJE_INTERNO);
  });

  it("con la respuesta ya empezada corta la conexión sin escribir el error", async () => {
    const lineas = espiarConsola();

    const peticion = request(
      appQueFalla((respuesta) => {
        respuesta.status(200).type("text/plain").write("a medias");
      }),
    ).get("/falla");

    await expect(peticion).rejects.toThrow();
    expect(lineas.join("\n")).toContain("Error inesperado al atender una petición (Error)");
    expect(lineas.join("\n")).not.toContain(MENSAJE_INTERNO);
  });
});

import express from "express";
import type pg from "pg";
import type { Ajustes } from "./config.js";
import type { ValidadorEntra } from "./identidad/validador.js";

/** Función que calcula el embedding de un texto. La aporta la tarea de embeddings. */
export type Embebedor = (texto: string) => Promise<number[]>;

export interface Dependencias {
  ajustes: Ajustes;
  pool: pg.Pool;
  validador?: ValidadorEntra;
  embeber?: Embebedor;
}

export function crearApp(deps: Dependencias): express.Express {
  void deps;
  const app = express();
  app.get("/salud", (_peticion, respuesta) => {
    respuesta.json({ estado: "ok" });
  });
  return app;
}

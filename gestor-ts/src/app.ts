import express from "express";
import type pg from "pg";
import type { Ajustes } from "./config.js";

/** Función que valida un token de Entra y devuelve sus claims. La aporta la tarea de identidad. */
export type Validador = (token: string) => Promise<Record<string, unknown>>;

/** Función que calcula el embedding de un texto. La aporta la tarea de embeddings. */
export type Embebedor = (texto: string) => Promise<number[]>;

export interface Dependencias {
  ajustes: Ajustes;
  pool: pg.Pool;
  validador?: Validador;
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

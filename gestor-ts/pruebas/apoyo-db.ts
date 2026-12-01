import type pg from "pg";
import pgvector from "pgvector/pg";
import { comprobarBaseDeTest } from "../src/base-de-test.js";
import { aplicarEsquema, conCerrojoDeArranque, crearPool } from "../src/db.js";

export const URL_TEST =
  process.env.DATABASE_URL_TEST ?? "postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts";
export const DIMENSION = 768;

export interface ExpedientePrueba {
  id: string;
  numero_procedimiento: string;
  titulo: string;
  partes: { nombre: string; nif: string }[];
  grupo: string;
  resumen: string;
}

export const GRUPO_MERCANTIL = "11111111-1111-4111-8111-111111111111";
export const GRUPO_LABORAL = "22222222-2222-4222-8222-222222222222";

export const EXP_NORDELIA: ExpedientePrueba = {
  id: "EXP-001",
  numero_procedimiento: "214/2026",
  titulo: "Nordelia S.L. contra Construcciones Albariza S.A.",
  partes: [
    { nombre: "Nordelia S.L.", nif: "B-1234567-4" },
    { nombre: "Construcciones Albariza S.A.", nif: "A7654321C" },
  ],
  grupo: GRUPO_MERCANTIL,
  resumen: "Reclamación de cantidad por un suministro impagado.",
};

export const EXP_CONCURSO: ExpedientePrueba = {
  id: "EXP-002",
  numero_procedimiento: "318/2026",
  titulo: "Concurso de Textiles Imaginarios S.L.",
  partes: [{ nombre: "Textiles Imaginarios S.L.", nif: "B9876543J" }],
  grupo: GRUPO_MERCANTIL,
  resumen: "Concurso voluntario de acreedores.",
};

/** Vector de 768 posiciones que apunta a un eje, o a medio camino entre dos. */
export function vector(eje: number, otro?: number): number[] {
  const valores = new Array<number>(DIMENSION).fill(0);
  valores[eje] = 1;
  if (otro !== undefined) valores[otro] = 1;
  return valores;
}

/**
 * Pool contra la base de test, con el esquema aplicado, las tablas vacías y dos expedientes cargados.
 * Antes de vaciar nada comprueba que es una base de test: un `DATABASE_URL_TEST` equivocado no
 * puede borrar la base de la demo.
 */
export async function prepararBaseTest(): Promise<pg.Pool> {
  comprobarBaseDeTest(URL_TEST);
  const pool = crearPool(URL_TEST);
  try {
    await conCerrojoDeArranque(URL_TEST, () => aplicarEsquema(pool));
    // La auditoría no admite DELETE (trigger), así que se vacía con TRUNCATE.
    await pool.query("TRUNCATE app.trabajos, app.hilos, gestor.documentos, gestor.expedientes, app.auditoria CASCADE");
    for (const [expediente, embedding] of [
      [EXP_NORDELIA, vector(0)],
      [EXP_CONCURSO, vector(1)],
    ] as const) {
      await pool.query(
        `INSERT INTO gestor.expedientes
           (id, numero_procedimiento, titulo, partes, grupo, resumen, resumen_embedding)
         VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7::vector)`,
        [
          expediente.id,
          expediente.numero_procedimiento,
          expediente.titulo,
          JSON.stringify(expediente.partes),
          expediente.grupo,
          expediente.resumen,
          pgvector.toSql(embedding),
        ],
      );
    }
  } catch (error) {
    await pool.end();
    throw error;
  }
  return pool;
}

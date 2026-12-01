import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import pg from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { URL_TEST, prepararBaseTest } from "../pruebas/apoyo-db.js";
import { aplicarEsquema, conCerrojoDeArranque, crearPool } from "./db.js";

const CLAVE = 73102026;

const pausa = (ms: number) => new Promise((resolver) => setTimeout(resolver, ms));

describe("conCerrojoDeArranque", () => {
  it("no solapa dos arranques simultáneos", async () => {
    const eventos: string[] = [];
    const tarea = (nombre: string) => async () => {
      eventos.push(`${nombre}:empieza`);
      await pausa(300);
      eventos.push(`${nombre}:acaba`);
      return nombre;
    };
    const resultados = await Promise.all([
      conCerrojoDeArranque(URL_TEST, tarea("a")),
      conCerrojoDeArranque(URL_TEST, tarea("b")),
    ]);
    expect(resultados).toEqual(["a", "b"]);
    const [primero] = eventos[0]!.split(":");
    const segundo = primero === "a" ? "b" : "a";
    expect(eventos).toEqual([
      `${primero}:empieza`,
      `${primero}:acaba`,
      `${segundo}:empieza`,
      `${segundo}:acaba`,
    ]);
  });

  it("falla si otro proceso retiene el cerrojo más allá del plazo", async () => {
    const otro = new pg.Client({ connectionString: URL_TEST });
    await otro.connect();
    try {
      await otro.query("SELECT pg_advisory_lock($1)", [CLAVE]);
      let ejecutada = false;
      await expect(
        conCerrojoDeArranque(
          URL_TEST,
          () => {
            ejecutada = true;
            return Promise.resolve();
          },
          300,
        ),
      ).rejects.toThrow("Otro proceso tiene el cerrojo de arranque");
      expect(ejecutada).toBe(false);
    } finally {
      await otro.query("SELECT pg_advisory_unlock($1)", [CLAVE]);
      await otro.end();
    }
  });

  it("libera el cerrojo aunque la tarea falle", async () => {
    await expect(
      conCerrojoDeArranque(URL_TEST, () => Promise.reject(new Error("fallo"))),
    ).rejects.toThrow("fallo");
    await expect(conCerrojoDeArranque(URL_TEST, () => Promise.resolve("ok"), 300)).resolves.toBe("ok");
  });
});

describe("aplicarEsquema", () => {
  let pool: pg.Pool;
  beforeAll(() => {
    pool = crearPool(URL_TEST);
  });
  afterAll(async () => {
    await pool.end();
  });

  it("se puede ejecutar dos veces seguidas", async () => {
    await aplicarEsquema(pool);
    await aplicarEsquema(pool);
    const { rows } = await pool.query<{ tabla: string }>("SELECT to_regclass('gestor.documentos') AS tabla");
    expect(rows[0]?.tabla).toBe("gestor.documentos");
  });

  it("lee el esquema de la ruta de ESQUEMA_SQL", async () => {
    const carpeta = await mkdtemp(join(tmpdir(), "esquema-"));
    const ruta = join(carpeta, "otro.sql");
    await writeFile(ruta, "CREATE TABLE IF NOT EXISTS public.prueba_esquema_sql (id int);");
    try {
      vi.stubEnv("ESQUEMA_SQL", ruta);
      await aplicarEsquema(pool);
      const { rows } = await pool.query<{ tabla: string | null }>("SELECT to_regclass('public.prueba_esquema_sql') AS tabla");
      expect(rows[0]?.tabla).toBe("prueba_esquema_sql");
      vi.stubEnv("ESQUEMA_SQL", join(carpeta, "no-existe.sql"));
      await expect(aplicarEsquema(pool)).rejects.toThrow(/ENOENT/);
    } finally {
      vi.unstubAllEnvs();
      await pool.query("DROP TABLE IF EXISTS public.prueba_esquema_sql");
    }
  });

  it("deja el tipo vector leído como lista de números", async () => {
    await aplicarEsquema(pool);
    const { rows } = await pool.query<{ v: number[] }>("SELECT '[1,2,3]'::vector AS v");
    expect(rows[0]?.v).toEqual([1, 2, 3]);
  });
});

describe("prepararBaseTest", () => {
  it("deja dos expedientes con su embedding de 768 dimensiones y sin documentos", async () => {
    const pool = await prepararBaseTest();
    try {
      const { rows } = await pool.query<{ id: string; resumen_embedding: number[] }>(
        "SELECT id, resumen_embedding FROM gestor.expedientes ORDER BY id",
      );
      expect(rows.map((fila) => fila.id)).toEqual(["EXP-001", "EXP-002"]);
      expect(rows[0]?.resumen_embedding).toHaveLength(768);
      expect(rows[0]?.resumen_embedding[0]).toBe(1);
      const documentos = await pool.query("SELECT 1 FROM gestor.documentos");
      expect(documentos.rowCount).toBe(0);
    } finally {
      await pool.end();
    }
  });
});

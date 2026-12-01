import type pg from "pg";
import { afterAll, beforeEach, describe, expect, it } from "vitest";
import {
  EXP_CONCURSO,
  EXP_NORDELIA,
  GRUPO_LABORAL,
  GRUPO_MERCANTIL,
  prepararBaseTest,
  vector,
  type ExpedientePrueba,
} from "../../pruebas/apoyo-db.js";
import type { Candidato } from "./modelos.js";
import {
  DocumentoYaArchivado,
  archivar,
  buscarExpedientes,
  describirExpedientes,
  guardarDocumento,
  insertarExpediente,
  obtenerDocumento,
} from "./repositorio.js";

const OID_ANA = "55555555-5555-4555-8555-555555555555";
const INEXISTENTE = "00000000-0000-4000-8000-000000000000";

const EXP_LABORAL: ExpedientePrueba = {
  id: "EXP-005",
  numero_procedimiento: "77/2026",
  titulo: "Marta Inventada contra Logística Ficticia S.L.",
  partes: [
    { nombre: "Marta Inventada", nif: "12345678Z" },
    { nombre: "Logística Ficticia S.L.", nif: "B1111111H" },
  ],
  grupo: GRUPO_LABORAL,
  resumen: "Despido improcedente de una trabajadora.",
};

const TEXTO_DEMANDA =
  "AL JUZGADO DE LO MERCANTIL\n" +
  "Procedimiento ordinario 214/2026.\n" +
  "Nordelia S.L., con NIF B12345674, presenta demanda de reclamación de cantidad.";

const pdfFicticio = () => Buffer.from("%PDF-1.4 ficticio");

let pool: pg.Pool;
let documentoId: string;

beforeEach(async () => {
  await pool?.end();
  pool = await prepararBaseTest();
  await insertarExpediente(pool, EXP_NORDELIA, vector(0));
  await insertarExpediente(pool, EXP_CONCURSO, vector(1));
  await insertarExpediente(pool, EXP_LABORAL, vector(1, 2));
  documentoId = await guardarDocumento(pool, {
    nombreArchivo: "demanda-nordelia.pdf",
    pdf: pdfFicticio(),
    texto: TEXTO_DEMANDA,
    gruposPermitidos: [GRUPO_MERCANTIL],
    subidoPor: OID_ANA,
  });
});

afterAll(async () => {
  await pool?.end();
});

const ids = (candidatos: Candidato[]) => candidatos.map((c) => c.id);

describe("guardarDocumento y obtenerDocumento", () => {
  it("extrae números de procedimiento y NIF", async () => {
    const id = await guardarDocumento(pool, {
      nombreArchivo: "demanda.pdf",
      pdf: pdfFicticio(),
      texto: TEXTO_DEMANDA,
      gruposPermitidos: new Set([GRUPO_MERCANTIL]),
      subidoPor: OID_ANA,
    });
    const documento = await obtenerDocumento(pool, id);
    expect(documento).not.toBeNull();
    expect(documento).toMatchObject({
      id,
      nombre_archivo: "demanda.pdf",
      texto: TEXTO_DEMANDA,
      numeros_procedimiento: ["214/2026"],
      nifs: ["B12345674"],
      grupos_permitidos: [GRUPO_MERCANTIL],
      subido_por: OID_ANA,
      estado: "bandeja",
      expediente_id: null,
    });
  });

  it("inexistente o id inválido da null", async () => {
    expect(await obtenerDocumento(pool, INEXISTENTE)).toBeNull();
    expect(await obtenerDocumento(pool, "no-es-un-uuid")).toBeNull();
  });
});

describe("buscarExpedientes", () => {
  it("exacto por número y luego por similitud", async () => {
    const candidatos = await buscarExpedientes(pool, {
      documentoId, numero: "214/2026", nifs: [], vector: vector(1), limite: 5,
    });
    expect(ids(candidatos)).toEqual(["EXP-001", "EXP-002"]);
    expect(candidatos[0]).toEqual({
      id: "EXP-001",
      numero_procedimiento: "214/2026",
      titulo: EXP_NORDELIA.titulo,
      nifs: ["B12345674", "A7654321C"],
      grupo: GRUPO_MERCANTIL,
      puntuacion: 1.0,
    });
    expect(candidatos[1]!.puntuacion).toBeCloseTo(1.0);
  });

  it("exacto por NIF normalizado", async () => {
    const candidatos = await buscarExpedientes(pool, {
      documentoId, numero: null, nifs: ["B12345674"], vector: vector(1), limite: 5,
    });
    expect(candidatos[0]!.id).toBe("EXP-001");
    expect(candidatos[0]!.puntuacion).toBe(1.0);
  });

  it("por similitud coseno", async () => {
    const consulta = vector(0);
    consulta[1] = 0.5;
    const candidatos = await buscarExpedientes(pool, {
      documentoId, numero: null, nifs: [], vector: consulta, limite: 5,
    });
    expect(ids(candidatos)).toEqual(["EXP-001", "EXP-002"]);
    expect(candidatos[0]!.puntuacion).toBeCloseTo(1 / Math.sqrt(1.25));
    expect(candidatos[1]!.puntuacion).toBeCloseTo(0.5 / Math.sqrt(1.25));
  });

  it("nunca sale de los grupos del documento", async () => {
    const candidatos = await buscarExpedientes(pool, {
      documentoId, numero: "77/2026", nifs: ["12345678Z"], vector: vector(2), limite: 5,
    });
    expect(ids(candidatos)).not.toContain("EXP-005");
    expect(new Set(candidatos.map((c) => c.grupo))).toEqual(new Set([GRUPO_MERCANTIL]));
  });

  it("respeta el límite", async () => {
    const candidatos = await buscarExpedientes(pool, {
      documentoId, numero: null, nifs: [], vector: vector(0), limite: 1,
    });
    expect(ids(candidatos)).toEqual(["EXP-001"]);
  });

  it("documento inexistente o id inválido no devuelve nada", async () => {
    for (const id of [INEXISTENTE, "no-es-un-uuid"]) {
      expect(
        await buscarExpedientes(pool, { documentoId: id, numero: "214/2026", nifs: [], vector: vector(0) }),
      ).toEqual([]);
    }
  });

  it("rechaza un vector de dimensión incorrecta", async () => {
    await expect(
      buscarExpedientes(pool, { documentoId, numero: null, nifs: [], vector: [0.1, 0.2] }),
    ).rejects.toThrow();
  });
});

describe("describirExpedientes", () => {
  it("sin grupos ve todo y en el orden pedido", async () => {
    const expedientes = await describirExpedientes(pool, ["EXP-005", "EXP-002", "EXP-999"], null);
    expect(ids(expedientes)).toEqual(["EXP-005", "EXP-002"]);
    expect(expedientes[0]!.nifs).toEqual(["12345678Z", "B1111111H"]);
    expect(expedientes[0]!.puntuacion).toBe(0);
  });

  it("con grupos filtra", async () => {
    const expedientes = await describirExpedientes(pool, ["EXP-001", "EXP-005"], new Set([GRUPO_LABORAL]));
    expect(ids(expedientes)).toEqual(["EXP-005"]);
    expect(await describirExpedientes(pool, ["EXP-001"], new Set())).toEqual([]);
  });
});

describe("archivar", () => {
  it("es idempotente", async () => {
    expect(await archivar(pool, documentoId, "EXP-001", "demanda", OID_ANA)).toBe(true);
    expect(await archivar(pool, documentoId, "EXP-001", "demanda", OID_ANA)).toBe(false);
    const documento = await obtenerDocumento(pool, documentoId);
    expect(documento).toMatchObject({
      estado: "archivado",
      expediente_id: "EXP-001",
      tipo_documento: "demanda",
      archivado_por: OID_ANA,
    });
    expect(documento!.archivado_en).not.toBeNull();
  });

  it("en otro expediente falla", async () => {
    await archivar(pool, documentoId, "EXP-001", "demanda", OID_ANA);
    await expect(archivar(pool, documentoId, "EXP-002", "demanda", OID_ANA)).rejects.toBeInstanceOf(
      DocumentoYaArchivado,
    );
  });

  it("de un documento inexistente falla", async () => {
    await expect(archivar(pool, INEXISTENTE, "EXP-001", "demanda", OID_ANA)).rejects.toThrow(
      "documento_no_encontrado",
    );
    await expect(archivar(pool, "no-es-un-uuid", "EXP-001", "demanda", OID_ANA)).rejects.toThrow(
      "documento_no_encontrado",
    );
  });

  it("dos llamadas a la vez lo archivan una sola vez", async () => {
    const resultados = await Promise.all([
      archivar(pool, documentoId, "EXP-001", "demanda", OID_ANA),
      archivar(pool, documentoId, "EXP-001", "demanda", OID_ANA),
    ]);
    expect(resultados.sort()).toEqual([false, true]);
  });
});

describe("insertarExpediente", () => {
  it("actualiza si ya existe", async () => {
    await insertarExpediente(pool, EXP_CONCURSO, vector(0));
    await insertarExpediente(pool, { ...EXP_CONCURSO, titulo: "Título nuevo" }, vector(1));
    const expedientes = await describirExpedientes(pool, ["EXP-002"], null);
    expect(expedientes.map((e) => e.titulo)).toEqual(["Título nuevo"]);
  });

  it("exige un vector de 768", async () => {
    await expect(insertarExpediente(pool, EXP_LABORAL, [0.1, 0.2])).rejects.toThrow();
  });
});

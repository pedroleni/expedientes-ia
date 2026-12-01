/**
 * Permisos del servidor MCP del gestor: cada herramienta por HTTP, con tokens firmados. Porta
 * `backend/tests/gestor/test_permisos_mcp.py` (cada `it` lleva el nombre del test de Python).
 */

import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { getOAuthProtectedResourceMetadataUrl } from "@modelcontextprotocol/sdk/server/auth/router.js";
import type pg from "pg";
import request from "supertest";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { crearApp, type Dependencias } from "../app.js";
import type { Ajustes } from "../config.js";
import { obtenerDocumento, type FilaDocumento } from "../dominio/repositorio.js";
import { prepararBaseTest, vector } from "../../pruebas/apoyo-db.js";
import {
  AJUSTES,
  CLIENTE_AJENO,
  DOCUMENTO_INEXISTENTE,
  EXP_CONCURSO,
  EXP_LABORAL,
  EXP_NORDELIA,
  EmbebedorFalso,
  HOST_GESTOR,
  OID_LUIS,
  TEXTO_DEMANDA,
  cargarDatos,
  llamarHerramienta,
  servir,
  textoDe,
  tokenAgente,
  tokenPersona,
  validadorDePrueba,
} from "../../pruebas/apoyo-gestor.js";
import { GRUPO_LABORAL, GRUPO_MERCANTIL, OID_ANA, crearClaveDePrueba, type ClaveDePrueba } from "../../pruebas/claves.js";

const PERMISO_DENEGADO = "permiso_denegado";
const LISTAR_HERRAMIENTAS = { jsonrpc: "2.0", id: 1, method: "tools/list", params: {} };

let pool: pg.Pool;
let clave: ClaveDePrueba;
let documentoId: string;
let embebedor: EmbebedorFalso;

interface Cambios {
  ajustes?: Partial<Ajustes>;
  pool?: pg.Pool;
  embeber?: Dependencias["embeber"];
}

function dependencias(cambios: Cambios = {}, hosts?: string[]): Dependencias {
  return {
    ajustes: { ...AJUSTES, ...(hosts ? { gestorHostsPermitidos: hosts } : {}), ...cambios.ajustes },
    pool: cambios.pool ?? pool,
    validador: validadorDePrueba(clave),
    // La consulta se parece más al concurso (eje 1) que a Nordelia (eje 0).
    embeber: "embeber" in cambios ? cambios.embeber : embebedor.embeber,
  };
}

/** Arranca una app nueva, le habla con el cliente MCP oficial y la para. */
async function llamar(
  token: string,
  herramienta: string,
  argumentos: Record<string, unknown>,
  cambios: Cambios = {},
): Promise<CallToolResult> {
  const servidor = await servir((host) => crearApp(dependencias(cambios, [host])));
  try {
    return await llamarHerramienta(servidor.url, token, herramienta, argumentos);
  } finally {
    await servidor.cerrar();
  }
}

/** Petición JSON-RPC en bruto a `/mcp`, para ver el código HTTP de la autenticación. */
function postMcp(token: string | null): request.Test {
  const peticion = request(crearApp(dependencias()))
    .post("/mcp")
    .set("Host", HOST_GESTOR)
    .set("Accept", "application/json, text/event-stream");
  if (token) peticion.set("Authorization", `Bearer ${token}`);
  return peticion.send(LISTAR_HERRAMIENTAS);
}

/** Error de herramienta con el texto exacto y sin ningún dato. */
function denegado(resultado: CallToolResult): boolean {
  return (
    resultado.isError === true &&
    textoDe(resultado) === PERMISO_DENEGADO &&
    resultado.structuredContent === undefined &&
    resultado.content.length === 1
  );
}

async function documento(id: string): Promise<FilaDocumento> {
  const fila = await obtenerDocumento(pool, id);
  expect(fila).not.toBeNull();
  return fila!;
}

beforeAll(async () => {
  pool = await prepararBaseTest();
  clave = await crearClaveDePrueba();
});

afterAll(async () => {
  await pool.end();
});

beforeEach(async () => {
  documentoId = await cargarDatos(pool);
  embebedor = new EmbebedorFalso(vector(1));
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("archivar", () => {
  it("app no puede archivar", async () => {
    const argumentos = { documento_id: documentoId, expediente_id: "EXP-001", tipo_documento: "demanda" };
    // Ni siquiera un token de aplicación que trajera grupos y un rol con el nombre del ámbito.
    const reforzado = await tokenAgente(clave, {
      roles: ["Documentos.Leer", "Documentos.Gestionar"],
      groups: [GRUPO_MERCANTIL],
    });

    for (const token of [await tokenAgente(clave), reforzado]) {
      expect(denegado(await llamar(token, "archivar_documento", argumentos))).toBe(true);
    }

    const fila = await documento(documentoId);
    expect(fila.estado).toBe("bandeja");
    expect(fila.expediente_id).toBeNull();
  });

  it("persona sin grupo no archiva", async () => {
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);

    const resultado = await llamar(luis, "archivar_documento", {
      documento_id: documentoId,
      expediente_id: "EXP-001",
      tipo_documento: "demanda",
    });

    expect(denegado(resultado)).toBe(true);
    expect((await documento(documentoId)).estado).toBe("bandeja");
  });

  it("persona no archiva en expediente ajeno al documento", async () => {
    // Luis tiene el grupo del expediente laboral, pero el documento es solo del mercantil.
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);

    const resultado = await llamar(luis, "archivar_documento", {
      documento_id: documentoId,
      expediente_id: "EXP-005",
      tipo_documento: "demanda",
    });

    expect(denegado(resultado)).toBe(true);
    expect((await documento(documentoId)).estado).toBe("bandeja");
  });

  it("persona con grupo archiva e idempotente", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);
    const argumentos = { documento_id: documentoId, expediente_id: "EXP-001", tipo_documento: "demanda" };

    const primera = await llamar(ana, "archivar_documento", argumentos);
    const segunda = await llamar(ana, "archivar_documento", argumentos);

    expect(primera.isError).toBeFalsy();
    expect(primera.structuredContent).toEqual({ archivado: true, ya_estaba: false });
    expect(segunda.isError).toBeFalsy();
    expect(segunda.structuredContent).toEqual({ archivado: true, ya_estaba: true });
    const fila = await documento(documentoId);
    expect(fila.estado).toBe("archivado");
    expect(fila.expediente_id).toBe("EXP-001");
    expect(fila.tipo_documento).toBe("demanda");
    expect(fila.archivado_por).toBe(OID_ANA);
    expect(fila.archivado_en).toBeInstanceOf(Date);
  });

  it("archivar en otro expediente no mueve el documento", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);
    const base = { documento_id: documentoId, tipo_documento: "demanda" };
    await llamar(ana, "archivar_documento", { ...base, expediente_id: "EXP-001" });

    const resultado = await llamar(ana, "archivar_documento", { ...base, expediente_id: "EXP-002" });

    expect(resultado.isError).toBe(true);
    expect(textoDe(resultado)).toBe("ya_archivado_en_otro_expediente");
    expect(resultado.content).toHaveLength(1);
    expect(resultado.structuredContent).toBeUndefined();
    expect((await documento(documentoId)).expediente_id).toBe("EXP-001");
  });

  it("persona sin ambito no archiva", async () => {
    // Token delegado de Ana, pero con el ámbito de la API en vez del del gestor.
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL], { scp: "Expedientes.Usar" });

    const resultado = await llamar(ana, "archivar_documento", {
      documento_id: documentoId,
      expediente_id: "EXP-001",
      tipo_documento: "demanda",
    });

    expect(denegado(resultado)).toBe(true);
  });

  it("archivar documento inexistente es permiso denegado", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);

    const resultado = await llamar(ana, "archivar_documento", {
      documento_id: DOCUMENTO_INEXISTENTE,
      expediente_id: "EXP-001",
      tipo_documento: "demanda",
    });

    expect(denegado(resultado)).toBe(true);
  });
});

describe("leer", () => {
  it("persona ajena no lee", async () => {
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);

    const resultado = await llamar(luis, "leer_documento", { documento_id: documentoId });

    expect(denegado(resultado)).toBe(true);
  });

  it("persona del grupo lee", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);

    const resultado = await llamar(ana, "leer_documento", { documento_id: documentoId });

    expect(resultado.isError).toBeFalsy();
    expect(resultado.structuredContent).toEqual({
      documento_id: documentoId,
      texto: TEXTO_DEMANDA,
      numeros_procedimiento: ["214/2026"],
      nifs: ["B12345674"],
    });
    // El mismo JSON va también como texto, como `_resultado` en Python.
    expect(JSON.parse(textoDe(resultado))).toEqual(resultado.structuredContent);
  });

  it("app lee con el rol", async () => {
    const resultado = await llamar(await tokenAgente(clave), "leer_documento", { documento_id: documentoId });

    expect(resultado.isError).toBeFalsy();
    expect(resultado.structuredContent?.texto).toBe(TEXTO_DEMANDA);
  });

  it("app sin rol no lee", async () => {
    const resultado = await llamar(await tokenAgente(clave, { roles: ["Otra.Cosa"] }), "leer_documento", {
      documento_id: documentoId,
    });

    expect(denegado(resultado)).toBe(true);
  });

  it("app recibe no encontrado si el documento no existe", async () => {
    const resultado = await llamar(await tokenAgente(clave), "leer_documento", {
      documento_id: DOCUMENTO_INEXISTENTE,
    });

    expect(resultado.isError).toBe(true);
    expect(textoDe(resultado)).toBe("documento_no_encontrado");
    expect(resultado.structuredContent).toBeUndefined();
  });

  it("persona no sabe si un documento existe", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);

    for (const id of [DOCUMENTO_INEXISTENTE, "no-es-un-uuid"]) {
      expect(denegado(await llamar(ana, "leer_documento", { documento_id: id }))).toBe(true);
    }
    // Para Luis, el documento de Ana que existe y uno que no existe dan exactamente lo mismo.
    const existe = await llamar(luis, "leer_documento", { documento_id: documentoId });
    const noExiste = await llamar(luis, "leer_documento", { documento_id: DOCUMENTO_INEXISTENTE });
    expect(existe).toEqual(noExiste);
    expect(denegado(existe)).toBe(true);
  });
});

describe("buscar", () => {
  it("buscar filtra por grupos del documento", async () => {
    // El número y los NIF son los del expediente laboral, y la consulta se le parece.
    embebedor.resultado = vector(2);

    const resultado = await llamar(await tokenAgente(clave), "buscar_expedientes", {
      documento_id: documentoId,
      numero_procedimiento: EXP_LABORAL.numero_procedimiento,
      nifs: ["12345678Z"],
      consulta: "despido de una trabajadora",
    });

    expect(resultado.isError).toBeFalsy();
    const candidatos = resultado.structuredContent?.candidatos as { id: string }[];
    const ids = candidatos.map((candidato) => candidato.id);
    expect(ids).not.toContain("EXP-005");
    expect(new Set(ids)).toEqual(new Set(["EXP-001", "EXP-002"]));
    expect(embebedor.consultas).toEqual(["despido de una trabajadora"]);
  });

  it("buscar pone primero la coincidencia exacta", async () => {
    const resultado = await llamar(await tokenAgente(clave), "buscar_expedientes", {
      documento_id: documentoId,
      numero_procedimiento: "214/2026",
      nifs: [],
      consulta: "reclamación de cantidad",
    });

    const candidatos = resultado.structuredContent?.candidatos as { id: string; puntuacion: number }[];
    expect(candidatos[0]).toEqual({
      id: "EXP-001",
      numero_procedimiento: "214/2026",
      titulo: EXP_NORDELIA.titulo,
      nifs: ["B12345674", "A7654321C"],
      grupo: GRUPO_MERCANTIL,
      puntuacion: 1.0,
    });
    expect(candidatos[1]!.id).toBe(EXP_CONCURSO.id);
    expect(candidatos[1]!.puntuacion).toBeCloseTo(1.0);
  });

  it("persona no puede buscar", async () => {
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);

    const resultado = await llamar(ana, "buscar_expedientes", {
      documento_id: documentoId,
      numero_procedimiento: null,
      nifs: [],
      consulta: "x",
    });

    expect(denegado(resultado)).toBe(true);
  });

  it("app sin rol no busca", async () => {
    const sinRol = await tokenAgente(clave, { roles: ["Otra.Cosa"] });

    const resultado = await llamar(sinRol, "buscar_expedientes", {
      documento_id: documentoId,
      numero_procedimiento: "214/2026",
      nifs: [],
      consulta: "x",
    });

    expect(denegado(resultado)).toBe(true);
    expect(embebedor.consultas).toEqual([]);
  });

  it("buscar embebe la consulta con prefijo de consulta", async () => {
    // Sin embebedor inyectado, la app usa el cliente real de Ollama (aquí, un Ollama falso).
    const cuerpos: unknown[] = [];
    const ollama = createServer((peticion, respuesta) => {
      let cuerpo = "";
      peticion.on("data", (trozo: Buffer) => (cuerpo += trozo.toString()));
      peticion.on("end", () => {
        cuerpos.push({ ruta: peticion.url, cuerpo: JSON.parse(cuerpo) as unknown });
        respuesta.setHeader("Content-Type", "application/json");
        respuesta.end(JSON.stringify({ embeddings: [vector(1)] }));
      });
    });
    await new Promise<void>((resolver) => ollama.listen(0, "127.0.0.1", resolver));
    const ollamaUrl = `http://127.0.0.1:${(ollama.address() as AddressInfo).port}`;

    try {
      const resultado = await llamar(
        await tokenAgente(clave),
        "buscar_expedientes",
        { documento_id: documentoId, numero_procedimiento: null, nifs: [], consulta: "concurso" },
        { embeber: undefined, ajustes: { ollamaUrl } },
      );

      expect(resultado.isError).toBeFalsy();
      expect(cuerpos).toEqual([
        { ruta: "/api/embed", cuerpo: { model: AJUSTES.modeloEmbeddings, input: "search_query: concurso" } },
      ]);
    } finally {
      await new Promise((resolver) => ollama.close(resolver));
    }
  });

  it("rechaza más de 50 NIF sin llegar a buscar", async () => {
    const resultado = await llamar(await tokenAgente(clave), "buscar_expedientes", {
      documento_id: documentoId,
      numero_procedimiento: null,
      nifs: Array.from({ length: 51 }, () => "B12345674"),
      consulta: "x",
    });

    expect(resultado.isError).toBe(true);
    expect(embebedor.consultas).toEqual([]);
  });
});

describe("describir", () => {
  it("describir app ve todos", async () => {
    const resultado = await llamar(await tokenAgente(clave), "describir_expedientes", {
      expediente_ids: ["EXP-005", "EXP-001", "EXP-999"],
    });

    expect(resultado.isError).toBeFalsy();
    const expedientes = resultado.structuredContent?.expedientes as { id: string }[];
    expect(expedientes.map((expediente) => expediente.id)).toEqual(["EXP-005", "EXP-001"]);
  });

  it("describir persona solo ve los de sus grupos", async () => {
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);

    const resultado = await llamar(luis, "describir_expedientes", { expediente_ids: ["EXP-001", "EXP-005"] });

    expect(resultado.isError).toBeFalsy();
    const expedientes = resultado.structuredContent?.expedientes as { id: string }[];
    expect(expedientes.map((expediente) => expediente.id)).toEqual(["EXP-005"]);
  });

  it("app sin rol no describe", async () => {
    const sinRol = await tokenAgente(clave, { roles: ["Otra.Cosa"] });

    const resultado = await llamar(sinRol, "describir_expedientes", { expediente_ids: ["EXP-001", "EXP-005"] });

    expect(denegado(resultado)).toBe(true);
  });

  it("rechaza más de 50 ids", async () => {
    const resultado = await llamar(await tokenAgente(clave), "describir_expedientes", {
      expediente_ids: Array.from({ length: 51 }, (_, indice) => `EXP-${indice}`),
    });

    expect(resultado.isError).toBe(true);
  });
});

describe("tokens", () => {
  it("sin token 401", async () => {
    const respuesta = await postMcp(null);

    expect(respuesta.status).toBe(401);
  });

  it("token de otra app 401", async () => {
    // Firmado por Entra para el gestor y con el rol, pero pedido por otra aplicación.
    const respuesta = await postMcp(await tokenAgente(clave, { azp: CLIENTE_AJENO }));

    expect(respuesta.status).toBe(401);
  });

  it("token para otra audiencia 401", async () => {
    const respuesta = await postMcp(await tokenAgente(clave, { aud: "api://otra-cosa" }));

    expect(respuesta.status).toBe(401);
  });

  it("token sin ámbitos ni roles 401", async () => {
    const respuesta = await postMcp(await tokenAgente(clave, { roles: [] }));

    expect(respuesta.status).toBe(401);
  });

  it("cabecera con algo detrás del token 401", async () => {
    // El token es válido, pero como en Python todo lo que va detrás de «Bearer » es el token.
    const token = await tokenAgente(clave);

    const respuesta = await postMcp(`${token} basura`);

    expect(respuesta.status).toBe(401);
    expect(respuesta.headers["www-authenticate"]).toContain('error="invalid_token"');
    expect(respuesta.headers["www-authenticate"]).toContain(
      `resource_metadata="${getOAuthProtectedResourceMetadataUrl(new URL(AJUSTES.gestorUrlRecurso))}"`,
    );
  });

  it("el esquema Bearer no distingue mayúsculas", async () => {
    const respuesta = await request(crearApp(dependencias()))
      .post("/mcp")
      .set("Host", HOST_GESTOR)
      .set("Accept", "application/json, text/event-stream")
      .set("Authorization", `bearer ${await tokenAgente(clave)}`)
      .send(LISTAR_HERRAMIENTAS);

    expect(respuesta.status).toBe(200);
  });

  it("el token no aparece en logs ni respuestas", async () => {
    const lineas: string[] = [];
    for (const nivel of ["log", "info", "warn", "error", "debug"] as const) {
      vi.spyOn(console, nivel).mockImplementation((...argumentos: unknown[]) => {
        lineas.push(argumentos.map(String).join(" "));
      });
    }
    const luis = await tokenPersona(clave, OID_LUIS, [GRUPO_LABORAL]);
    const ajeno = await tokenAgente(clave, { azp: CLIENTE_AJENO });

    const denegada = await llamar(luis, "leer_documento", { documento_id: documentoId });
    const rechazo = await postMcp(ajeno);

    // Los rechazos sí quedan en el log, pero sin el token.
    const registro = lineas.join("\n");
    expect(registro).toContain("Permiso denegado en leer_documento");
    expect(registro).toContain("no lo ha pedido la API");
    const respuestaEnBruto = JSON.stringify(rechazo.headers) + rechazo.text;
    for (const token of [luis, ajeno]) {
      expect(registro).not.toContain(token);
      expect(respuestaEnBruto).not.toContain(token);
      expect(JSON.stringify(denegada)).not.toContain(token);
    }
  });
});

describe("errores inesperados", () => {
  const MENSAJE_INTERNO = "se ha caído Postgres en 10.0.0.7 con B12345674";

  /** Un pool que falla en cada consulta, como un Postgres caído. */
  function poolRoto(): pg.Pool {
    const fallar = (): Promise<never> => Promise.reject(new Error(MENSAJE_INTERNO));
    return { query: fallar, connect: fallar } as unknown as pg.Pool;
  }

  function errorSinDatos(resultado: CallToolResult): void {
    expect(resultado.isError).toBe(true);
    expect(resultado.content).toHaveLength(1);
    expect(resultado.structuredContent).toBeUndefined();
    expect(JSON.stringify(resultado)).not.toContain(MENSAJE_INTERNO);
    expect(JSON.stringify(resultado)).not.toContain("Postgres");
  }

  it("una excepción del repositorio no llega al cliente", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL]);
    const roto = { pool: poolRoto() };

    errorSinDatos(await llamar(await tokenAgente(clave), "leer_documento", { documento_id: documentoId }, roto));
    errorSinDatos(
      await llamar(
        ana,
        "archivar_documento",
        { documento_id: documentoId, expediente_id: "EXP-001", tipo_documento: "demanda" },
        roto,
      ),
    );
    errorSinDatos(await llamar(await tokenAgente(clave), "describir_expedientes", { expediente_ids: ["EXP-001"] }, roto));
  });

  it("un fallo del embebedor no llega al cliente ni al log", async () => {
    const avisos: string[] = [];
    vi.spyOn(console, "warn").mockImplementation((...argumentos: unknown[]) => {
      avisos.push(argumentos.map(String).join(" "));
    });
    const embeber = (): Promise<number[]> => Promise.reject(new Error(MENSAJE_INTERNO));

    const resultado = await llamar(
      await tokenAgente(clave),
      "buscar_expedientes",
      { documento_id: documentoId, numero_procedimiento: null, nifs: [], consulta: "x" },
      { embeber },
    );

    errorSinDatos(resultado);
    expect(avisos.join("\n")).toContain("buscar_expedientes");
    expect(avisos.join("\n")).not.toContain(MENSAJE_INTERNO);
  });
});

describe("contrato", () => {
  it("anuncia las cuatro herramientas con los argumentos, salidas y anotaciones de Python", async () => {
    const servidor = await servir((host) => crearApp(dependencias({}, [host])));
    const cliente = new Client({ name: "prueba", version: "1" });
    try {
      await cliente.connect(
        new StreamableHTTPClientTransport(new URL(`${servidor.url}/mcp`), {
          requestInit: { headers: { Authorization: `Bearer ${await tokenAgente(clave)}` } },
        }),
      );
      expect(cliente.getServerVersion()?.name).toBe("gestor-documental");
      expect(cliente.getInstructions()).toBe(
        "Gestor documental: leer documentos de la bandeja, buscar y describir expedientes y archivar.",
      );
      const { tools } = await cliente.listTools();
      const porNombre = Object.fromEntries(tools.map((herramienta) => [herramienta.name, herramienta]));
      expect(Object.keys(porNombre).sort()).toEqual([
        "archivar_documento",
        "buscar_expedientes",
        "describir_expedientes",
        "leer_documento",
      ]);
      for (const nombre of ["leer_documento", "buscar_expedientes", "describir_expedientes"]) {
        expect(porNombre[nombre]!.annotations).toEqual({ readOnlyHint: true });
      }
      expect(porNombre.archivar_documento!.annotations).toEqual({
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: true,
      });

      const entrada = (nombre: string) => porNombre[nombre]!.inputSchema;
      expect(entrada("leer_documento").required).toEqual(["documento_id"]);
      expect(entrada("buscar_expedientes").required).toEqual([
        "documento_id",
        "numero_procedimiento",
        "nifs",
        "consulta",
      ]);
      expect(entrada("buscar_expedientes").properties?.nifs).toMatchObject({ type: "array", maxItems: 50 });
      expect(entrada("describir_expedientes").properties?.expediente_ids).toMatchObject({
        type: "array",
        maxItems: 50,
      });
      expect(entrada("archivar_documento").properties?.tipo_documento).toMatchObject({
        enum: ["demanda", "contestacion", "sentencia", "auto", "providencia", "diligencia", "escrito", "contrato", "otro"],
      });

      const salida = (nombre: string) => porNombre[nombre]!.outputSchema;
      expect(salida("leer_documento")?.required).toEqual(["documento_id", "texto", "numeros_procedimiento", "nifs"]);
      expect(salida("buscar_expedientes")?.required).toEqual(["candidatos"]);
      expect(salida("describir_expedientes")?.required).toEqual(["expedientes"]);
      expect(salida("archivar_documento")?.required).toEqual(["archivado", "ya_estaba"]);
    } finally {
      await cliente.close();
      await servidor.cerrar();
    }
  });
});

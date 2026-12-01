/**
 * Configuración del gestor en `/mcp`: hosts permitidos, URL del recurso y `WWW-Authenticate`. Porta
 * `backend/tests/gestor/test_configuracion.py` (cada `it` lleva el nombre del test de Python). Los
 * valores por defecto y la regla de las claves de Azure están en `config.test.ts`.
 */

import type pg from "pg";
import request from "supertest";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { crearApp } from "./app.js";
import type { Ajustes } from "./config.js";
import { prepararBaseTest, vector } from "../pruebas/apoyo-db.js";
import { AJUSTES, EmbebedorFalso, HOST_GESTOR, tokenAgente, validadorDePrueba } from "../pruebas/apoyo-gestor.js";
import { crearClaveDePrueba, emisor, type ClaveDePrueba } from "../pruebas/claves.js";

const INICIAR = {
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "prueba", version: "1" } },
};
const AZURE_COMPLETO: Partial<Ajustes> = {
  proveedorIa: "azure",
  azureOpenaiEndpoint: "https://ia.ejemplo.net",
  azureOpenaiDespliegueEmbeddings: "embeddings",
};

let pool: pg.Pool;
let clave: ClaveDePrueba;

function nuevaApp(cambios: Partial<Ajustes> = {}, conEmbebedor = true) {
  return crearApp({
    ajustes: { ...AJUSTES, ...cambios },
    pool,
    validador: validadorDePrueba(clave),
    ...(conEmbebedor ? { embeber: new EmbebedorFalso(vector(1)).embeber } : {}),
  });
}

function postMcp(
  app: ReturnType<typeof crearApp>,
  host: string = HOST_GESTOR,
  token?: string,
  cabeceras: Record<string, string> = {},
): request.Test {
  const peticion = request(app)
    .post("/mcp")
    .set("Host", host)
    .set("Accept", "application/json, text/event-stream")
    .set(cabeceras);
  if (token) peticion.set("Authorization", `Bearer ${token}`);
  return peticion.send(INICIAR);
}

beforeAll(async () => {
  pool = await prepararBaseTest();
  clave = await crearClaveDePrueba();
});

afterAll(async () => {
  await pool.end();
});

describe("Azure OpenAI al arrancar", () => {
  it("con azure incompleto el gestor no arranca", () => {
    expect(() => nuevaApp({ ...AZURE_COMPLETO, azureOpenaiEndpoint: "" }, false)).toThrow(/azureOpenaiEndpoint/);
  });

  it("con azure completo el gestor arranca", () => {
    expect(() => nuevaApp(AZURE_COMPLETO, false)).not.toThrow();
  });
});

describe("hosts permitidos y URL del recurso", () => {
  it("el gestor solo atiende los hosts configurados", async () => {
    const token = await tokenAgente(clave);
    const ajustes = { gestorHostsPermitidos: ["gestor.interno:8443"] };

    const configurado = await postMcp(nuevaApp(ajustes), "gestor.interno:8443", token);
    const otro = await postMcp(nuevaApp(ajustes), HOST_GESTOR, token);

    expect(configurado.status, configurado.text).toBe(200);
    expect(otro.status).toBe(421);
  });

  it("el host se compara con su puerto", async () => {
    const token = await tokenAgente(clave);
    const ajustes = { gestorHostsPermitidos: ["gestor.interno:8443"] };

    expect((await postMcp(nuevaApp(ajustes), "gestor.interno", token)).status).toBe(421);
    expect((await postMcp(nuevaApp(ajustes), "gestor.interno:8444", token)).status).toBe(421);
  });

  it("un host con :* admite cualquier puerto", async () => {
    const token = await tokenAgente(clave);
    const ajustes = { gestorHostsPermitidos: ["gestor.interno:*"] };

    expect((await postMcp(nuevaApp(ajustes), "gestor.interno:9000", token)).status).toBe(200);
    expect((await postMcp(nuevaApp(ajustes), "gestor.interno", token)).status).toBe(421);
  });

  it("una petición con Origin recibe 403", async () => {
    const respuesta = await postMcp(nuevaApp(), HOST_GESTOR, await tokenAgente(clave), {
      Origin: "http://localhost:5173",
    });

    expect(respuesta.status).toBe(403);
  });

  it("la url del recurso sale de la configuracion", async () => {
    const url = "https://gestor.ejemplo.net/mcp";

    const respuesta = await postMcp(nuevaApp({ gestorUrlRecurso: url }));

    expect(respuesta.status).toBe(401);
    const metadatos = "https://gestor.ejemplo.net/.well-known/oauth-protected-resource/mcp";
    expect(respuesta.headers["www-authenticate"]).toContain(`resource_metadata="${metadatos}"`);
    expect(respuesta.headers["www-authenticate"]).toMatch(/^Bearer error="invalid_token"/);
  });

  it("publica los metadatos del recurso protegido", async () => {
    const respuesta = await request(nuevaApp({ gestorUrlRecurso: "https://gestor.ejemplo.net/mcp" })).get(
      "/.well-known/oauth-protected-resource/mcp",
    );

    expect(respuesta.status).toBe(200);
    expect(respuesta.body).toEqual({
      resource: "https://gestor.ejemplo.net/mcp",
      authorization_servers: [emisor()],
      bearer_methods_supported: ["header"],
    });
  });

  it("sin token en un host no permitido responde 401, como Python", async () => {
    const respuesta = await postMcp(nuevaApp({ gestorHostsPermitidos: ["gestor.interno:8443"] }), HOST_GESTOR);

    expect(respuesta.status).toBe(401);
  });
});

/**
 * Datos ficticios, tokens de prueba y llamadas MCP para los tests del gestor. Es el equivalente de
 * `backend/tests/gestor/apoyo.py` y de las fixtures de `backend/tests/gestor/conftest.py`.
 */

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type express from "express";
import type pg from "pg";
import { leerAjustes, type Ajustes } from "../src/config.js";
import type { Embebedor } from "../src/dominio/embeddings.js";
import { guardarDocumento, insertarExpediente, type ExpedienteNuevo } from "../src/dominio/repositorio.js";
import { ValidadorEntra } from "../src/identidad/validador.js";
import { vector } from "./apoyo-db.js";
import {
  CLIENTE_API,
  CLIENTE_GESTOR,
  GRUPO_LABORAL,
  GRUPO_MERCANTIL,
  OID_ANA,
  TENANT,
  claimsEntra,
  firmarToken,
  jwksFalso,
  type ClaveDePrueba,
} from "./claves.js";

export const OID_LUIS = "88888888-8888-4888-8888-888888888888";
export const OID_AGENTE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
export const CLIENTE_AJENO = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
/** El `Host` con el que llegan las peticiones HTTP de los tests, como `URL_GESTOR` en Python. */
export const HOST_GESTOR = "localhost:8001";
export const DOCUMENTO_INEXISTENTE = "00000000-0000-4000-8000-000000000000";

export const AJUSTES: Ajustes = leerAjustes({
  ENTRA_TENANT_ID: TENANT,
  API_CLIENT_ID: CLIENTE_API,
  GESTOR_CLIENT_ID: CLIENTE_GESTOR,
});

// Dos expedientes mercantiles y uno laboral, con los grupos de los tokens de prueba.
export const EXP_NORDELIA: ExpedienteNuevo = {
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
export const EXP_CONCURSO: ExpedienteNuevo = {
  id: "EXP-002",
  numero_procedimiento: "318/2026",
  titulo: "Concurso de Textiles Imaginarios S.L.",
  partes: [{ nombre: "Textiles Imaginarios S.L.", nif: "B9876543J" }],
  grupo: GRUPO_MERCANTIL,
  resumen: "Concurso voluntario de acreedores.",
};
export const EXP_LABORAL: ExpedienteNuevo = {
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

export const TEXTO_DEMANDA =
  "AL JUZGADO DE LO MERCANTIL\n" +
  "Procedimiento ordinario 214/2026.\n" +
  "Nordelia S.L., con NIF B12345674, presenta demanda de reclamación de cantidad.";

/** Token de aplicación de la API (client credentials) para el gestor. */
export function tokenAgente(clave: ClaveDePrueba, extra: Record<string, unknown> = {}): Promise<string> {
  const claims = claimsEntra({
    audiencia: CLIENTE_GESTOR,
    scp: null,
    roles: ["Documentos.Leer"],
    oid: OID_AGENTE,
    nombre: null,
    azp: CLIENTE_API,
    extra,
  });
  return firmarToken(clave, claims);
}

/** Token OBO delegado de una persona para el gestor. */
export function tokenPersona(
  clave: ClaveDePrueba,
  oid: string,
  grupos: string[],
  extra: Record<string, unknown> = {},
): Promise<string> {
  const claims = claimsEntra({
    audiencia: CLIENTE_GESTOR,
    scp: "Documentos.Gestionar",
    grupos,
    oid,
    azp: CLIENTE_API,
    extra,
  });
  return firmarToken(clave, claims);
}

export function validadorDePrueba(clave: ClaveDePrueba): ValidadorEntra {
  return new ValidadorEntra(TENANT, CLIENTE_GESTOR, { jwks: jwksFalso(clave) });
}

/** Sustituye a Ollama: devuelve siempre el mismo vector y anota las consultas. */
export class EmbebedorFalso {
  readonly consultas: string[] = [];

  constructor(public resultado: number[]) {}

  readonly embeber: Embebedor = (consulta) => {
    this.consultas.push(consulta);
    return Promise.resolve(this.resultado);
  };
}

/** Tres expedientes y una demanda de Nordelia subida por Ana (grupo mercantil). Devuelve el id del documento. */
export async function cargarDatos(pool: pg.Pool): Promise<string> {
  await pool.query("TRUNCATE gestor.documentos, gestor.expedientes CASCADE");
  await insertarExpediente(pool, EXP_NORDELIA, vector(0));
  await insertarExpediente(pool, EXP_CONCURSO, vector(1));
  await insertarExpediente(pool, EXP_LABORAL, vector(1, 2));
  return guardarDocumento(pool, {
    nombreArchivo: "demanda-nordelia.pdf",
    pdf: Buffer.from("%PDF-1.4 ficticio"),
    texto: TEXTO_DEMANDA,
    gruposPermitidos: [GRUPO_MERCANTIL],
    subidoPor: OID_ANA,
  });
}

/** Sirve en un puerto libre de 127.0.0.1 la app que devuelve `crear` para el `Host` de ese puerto. */
export async function servir(crear: (host: string) => express.Express): Promise<{ url: string; cerrar: () => Promise<void> }> {
  const servidor: Server = createServer();
  await new Promise<void>((resolver) => servidor.listen(0, "127.0.0.1", resolver));
  const host = `127.0.0.1:${(servidor.address() as AddressInfo).port}`;
  servidor.on("request", crear(host));
  return {
    url: `http://${host}`,
    cerrar: () =>
      new Promise<void>((resolver, rechazar) => {
        servidor.closeAllConnections();
        servidor.close((error) => (error ? rechazar(error) : resolver()));
      }),
  };
}

/**
 * Llama a una herramienta MCP por HTTP con el cliente oficial del SDK y `Authorization: Bearer`.
 * Abre una conexión por llamada, como `ClienteGestorMCP` de Python.
 */
export async function llamarHerramienta(
  url: string,
  token: string,
  herramienta: string,
  argumentos: Record<string, unknown>,
): Promise<CallToolResult> {
  const cliente = new Client({ name: "prueba", version: "1" });
  const transporte = new StreamableHTTPClientTransport(new URL(`${url}/mcp`), {
    requestInit: { headers: { Authorization: `Bearer ${token}` } },
  });
  await cliente.connect(transporte);
  try {
    return (await cliente.callTool({ name: herramienta, arguments: argumentos })) as CallToolResult;
  } finally {
    await cliente.close();
  }
}

/** Texto de todos los bloques de texto del resultado. */
export function textoDe(resultado: CallToolResult): string {
  return resultado.content.map((bloque) => (bloque.type === "text" ? bloque.text : "")).join("");
}

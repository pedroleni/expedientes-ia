/**
 * Servidor MCP del gestor documental: cuatro herramientas y sus permisos. Porta `gestor/servidor_mcp.py`.
 *
 * Cada petición trae un token de acceso de Entra ID que se valida antes de llegar a ninguna
 * herramienta (sin token válido, 401). Después, cada herramienta decide con el `Llamante` sacado
 * de ese token y nunca con datos de quien llama:
 *
 * - El agente usa un token de aplicación de la API con el rol `Documentos.Leer`: lee, busca y
 *   describe, pero nunca archiva.
 * - Una persona usa un token delegado (OBO) con el ámbito `Documentos.Gestionar`: lee y archiva
 *   solo lo que pertenece a sus grupos.
 *
 * Un permiso denegado es un error de herramienta con el texto `permiso_denegado`, sin ningún dato.
 * Un fallo inesperado devuelve `error_interno`, nunca su mensaje. El token no se escribe nunca.
 */

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { AuthInfo } from "@modelcontextprotocol/sdk/server/auth/types.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type pg from "pg";
import { z } from "zod";
import type { Embebedor } from "../dominio/embeddings.js";
import { MAX_CANDIDATOS, type Candidato } from "../dominio/modelos.js";
import { DocumentoYaArchivado, archivar, buscarExpedientes, describirExpedientes, obtenerDocumento } from "../dominio/repositorio.js";
import { crearRegistro } from "../registro.js";
import { Llamante, llamanteDe } from "./llamante.js";

const registro = crearRegistro("gestor.servidor_mcp");

export const NOMBRE_SERVIDOR = "gestor-documental";
export const INSTRUCCIONES =
  "Gestor documental: leer documentos de la bandeja, buscar y describir expedientes y archivar.";
export const PERMISO_DENEGADO = "permiso_denegado";
export const DOCUMENTO_NO_ENCONTRADO = "documento_no_encontrado";
export const YA_ARCHIVADO_EN_OTRO = "ya_archivado_en_otro_expediente";
export const ERROR_INTERNO = "error_interno";
export const MAX_IDS = 50;
const VERSION_SERVIDOR = "1.0.0";

const TIPOS_DOCUMENTO = [
  "demanda",
  "contestacion",
  "sentencia",
  "auto",
  "providencia",
  "diligencia",
  "escrito",
  "contrato",
  "otro",
] as const;

// Salidas estructuradas de las herramientas, con los mismos campos que los modelos de Python.

const esquemaCandidato = z
  .object({
    id: z.string(),
    numero_procedimiento: z.string(),
    titulo: z.string(),
    nifs: z.array(z.string()),
    grupo: z.string(),
    puntuacion: z.number(),
  })
  .describe("Expediente candidato recuperado para un documento.");

const DocumentoLeido = z.object({
  documento_id: z.string(),
  texto: z.string(),
  numeros_procedimiento: z.array(z.string()),
  nifs: z.array(z.string()),
});

const ResultadoBusqueda = z.object({ candidatos: z.array(esquemaCandidato) });

const ExpedientesDescritos = z.object({ expedientes: z.array(esquemaCandidato) });

const ResultadoArchivo = z.object({
  archivado: z.boolean().describe("El documento queda archivado en ese expediente"),
  ya_estaba: z.boolean().describe("Ya estaba archivado ahí antes de esta llamada"),
});

export interface DependenciasMcp {
  pool: pg.Pool;
  /** Recibe la consulta tal cual y devuelve su vector como consulta de búsqueda. */
  embeber: Embebedor;
}

function resultado(salida: Record<string, unknown>): CallToolResult {
  return { content: [{ type: "text", text: JSON.stringify(salida) }], structuredContent: salida };
}

/** Error de herramienta con un código fijo y ningún dato más. */
function error(codigo: string): CallToolResult {
  return { content: [{ type: "text", text: codigo }], isError: true };
}

function denegado(herramienta: string, llamante: Llamante | null): CallToolResult {
  const tipo = llamante === null ? "sin identidad" : llamante.esAplicacion ? "aplicación" : "persona";
  registro.info(`Permiso denegado en ${herramienta} (${tipo})`);
  return error(PERMISO_DENEGADO);
}

/**
 * Envuelve una herramienta: le da el llamante del token y convierte cualquier excepción en
 * `error_interno`. El mensaje de la excepción no sale ni al cliente ni al log, porque podría llevar
 * argumentos o texto de un documento: solo se registra su tipo.
 */
function herramienta<A>(
  nombre: string,
  cuerpo: (argumentos: A, llamante: Llamante | null) => Promise<CallToolResult>,
): (argumentos: A, extra: { authInfo?: AuthInfo }) => Promise<CallToolResult> {
  return async (argumentos, extra) => {
    try {
      return await cuerpo(argumentos, llamanteDe(extra.authInfo));
    } catch (excepcion) {
      const tipo = excepcion instanceof Error ? excepcion.name : typeof excepcion;
      registro.aviso(`Error inesperado en ${nombre} (${tipo})`);
      return error(ERROR_INTERNO);
    }
  };
}

/** Servidor MCP del gestor. Se crea uno por petición HTTP (transporte sin sesión). */
export function crearServidorMcp(deps: DependenciasMcp): McpServer {
  const { pool, embeber } = deps;
  const servidor = new McpServer(
    { name: NOMBRE_SERVIDOR, version: VERSION_SERVIDOR },
    { instructions: INSTRUCCIONES },
  );

  servidor.registerTool(
    "leer_documento",
    {
      description: "Texto de un documento y los números de procedimiento y NIF que el gestor sacó de él.",
      inputSchema: { documento_id: z.string() },
      outputSchema: DocumentoLeido,
      annotations: { readOnlyHint: true },
    },
    herramienta("leer_documento", async ({ documento_id }: { documento_id: string }, llamante) => {
      if (llamante === null || !(llamante.esAgente || llamante.esPersona)) {
        return denegado("leer_documento", llamante);
      }
      const documento = await obtenerDocumento(pool, documento_id);
      if (documento === null) {
        // A una persona no se le dice si el documento existe.
        if (llamante.esPersona) return denegado("leer_documento", llamante);
        return error(DOCUMENTO_NO_ENCONTRADO);
      }
      if (llamante.esPersona && !llamante.comparteGrupoCon(documento.grupos_permitidos)) {
        return denegado("leer_documento", llamante);
      }
      return resultado({
        documento_id: documento.id,
        texto: documento.texto,
        numeros_procedimiento: documento.numeros_procedimiento,
        nifs: documento.nifs,
      });
    }),
  );

  servidor.registerTool(
    "buscar_expedientes",
    {
      description:
        "Hasta cinco expedientes candidatos para un documento, solo entre los de sus grupos.\n\n" +
        "Primero las coincidencias exactas por número de procedimiento o NIF y después\n" +
        "los más parecidos a la consulta. Los grupos los pone el gestor, no quien llama.",
      inputSchema: {
        documento_id: z.string(),
        numero_procedimiento: z.string().nullable(),
        nifs: z.array(z.string()).max(MAX_IDS),
        consulta: z.string(),
      },
      outputSchema: ResultadoBusqueda,
      annotations: { readOnlyHint: true },
    },
    herramienta(
      "buscar_expedientes",
      async (
        argumentos: { documento_id: string; numero_procedimiento: string | null; nifs: string[]; consulta: string },
        llamante,
      ) => {
        if (llamante === null || !llamante.esAgente) return denegado("buscar_expedientes", llamante);
        const vector = await embeber(argumentos.consulta);
        const candidatos: Candidato[] = await buscarExpedientes(pool, {
          documentoId: argumentos.documento_id,
          numero: argumentos.numero_procedimiento,
          nifs: argumentos.nifs,
          vector,
          limite: MAX_CANDIDATOS,
        });
        return resultado({ candidatos });
      },
    ),
  );

  servidor.registerTool(
    "describir_expedientes",
    {
      description: "Datos de los expedientes pedidos. Una persona solo ve los de sus grupos.",
      inputSchema: { expediente_ids: z.array(z.string()).max(MAX_IDS) },
      outputSchema: ExpedientesDescritos,
      annotations: { readOnlyHint: true },
    },
    herramienta("describir_expedientes", async ({ expediente_ids }: { expediente_ids: string[] }, llamante) => {
      if (llamante === null || !(llamante.esAgente || llamante.esPersona)) {
        return denegado("describir_expedientes", llamante);
      }
      const grupos = llamante.esAgente ? null : llamante.grupos;
      const expedientes = await describirExpedientes(pool, expediente_ids, grupos);
      return resultado({ expedientes });
    }),
  );

  servidor.registerTool(
    "archivar_documento",
    {
      description:
        "Archiva un documento de la bandeja en un expediente, en nombre de una persona.\n\n" +
        "Solo con un token delegado: el grupo del expediente tiene que estar entre los\n" +
        "de la persona y entre los guardados con el documento. Es idempotente.",
      inputSchema: {
        documento_id: z.string(),
        expediente_id: z.string(),
        tipo_documento: z.enum(TIPOS_DOCUMENTO),
      },
      outputSchema: ResultadoArchivo,
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    herramienta(
      "archivar_documento",
      async (
        argumentos: { documento_id: string; expediente_id: string; tipo_documento: (typeof TIPOS_DOCUMENTO)[number] },
        llamante,
      ) => {
        if (llamante === null || !llamante.esPersona) return denegado("archivar_documento", llamante);
        const documento = await obtenerDocumento(pool, argumentos.documento_id);
        const expedientes = await describirExpedientes(pool, [argumentos.expediente_id], llamante.grupos);
        const expediente = expedientes[0];
        if (documento === null || expediente === undefined || !documento.grupos_permitidos.includes(expediente.grupo)) {
          return denegado("archivar_documento", llamante);
        }
        let archivadoAhora: boolean;
        try {
          archivadoAhora = await archivar(
            pool,
            documento.id,
            argumentos.expediente_id,
            argumentos.tipo_documento,
            llamante.oid,
          );
        } catch (excepcion) {
          if (excepcion instanceof DocumentoYaArchivado) return error(YA_ARCHIVADO_EN_OTRO);
          throw excepcion;
        }
        if (archivadoAhora) registro.info(`Documento ${documento.id} archivado en ${argumentos.expediente_id}`);
        return resultado({ archivado: true, ya_estaba: !archivadoAhora });
      },
    ),
  );

  return servidor;
}

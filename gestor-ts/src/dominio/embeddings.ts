/**
 * Embeddings con `nomic-embed-text` en Ollama o con Azure OpenAI (token de Entra, sin clave).
 * Porta `embeddings.py` y `ia_azure.py`. Solo se calculan consultas: el prefijo es `search_query: `,
 * y con Azure no se añade, porque es propio de nomic.
 */

import { DefaultAzureCredential, ManagedIdentityCredential } from "@azure/identity";
import type { Ajustes } from "../config.js";

export const DIMENSION = 768;
const PREFIJO_CONSULTA = "search_query: ";
const AMBITO_AZURE_OPENAI = "https://cognitiveservices.azure.com/.default";
const TIMEOUT_MS = 30_000;

/** Calcula el embedding de una consulta. */
export type Embebedor = (consulta: string) => Promise<number[]>;

/** Devuelve un token Bearer de Entra para Azure OpenAI. */
export type ProveedorToken = () => Promise<string>;

function proveedorTokenEntra(ajustes: Ajustes): ProveedorToken {
  // La credencial y su caché de token se reutilizan mientras viva el embebedor.
  const credencial = ajustes.azureClientIdIdentidad
    ? new ManagedIdentityCredential({ clientId: ajustes.azureClientIdIdentidad })
    : new DefaultAzureCredential();
  return async () => {
    const token = await credencial.getToken(AMBITO_AZURE_OPENAI);
    return token.token;
  };
}

async function publicarJson(url: string, cuerpo: unknown, cabeceras: Record<string, string> = {}): Promise<unknown> {
  const respuesta = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...cabeceras },
    body: JSON.stringify(cuerpo),
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!respuesta.ok) {
    throw new Error(`El proveedor de embeddings ha respondido ${respuesta.status}`);
  }
  return respuesta.json();
}

function esVector(valor: unknown): valor is number[] {
  return Array.isArray(valor);
}

function embebedorOllama(ajustes: Ajustes): Embebedor {
  return async (consulta) => {
    const cuerpo = (await publicarJson(`${ajustes.ollamaUrl}/api/embed`, {
      model: ajustes.modeloEmbeddings,
      input: PREFIJO_CONSULTA + consulta,
    })) as { embeddings?: unknown } | null;
    const vectores = cuerpo?.embeddings;
    const primero = Array.isArray(vectores) ? (vectores[0] as unknown) : undefined;
    if (!esVector(primero)) {
      throw new Error("Ollama no ha devuelto ningún embedding");
    }
    return primero;
  };
}

function embebedorAzure(ajustes: Ajustes, proveedorToken: ProveedorToken): Embebedor {
  const faltan = (
    [
      ["azureOpenaiEndpoint", ajustes.azureOpenaiEndpoint],
      ["azureOpenaiDespliegueEmbeddings", ajustes.azureOpenaiDespliegueEmbeddings],
    ] as const
  )
    .filter(([, valor]) => !valor)
    .map(([nombre]) => nombre);
  if (faltan.length > 0) {
    throw new Error(`Falta configuración de Azure OpenAI: ${faltan.join(", ")}`);
  }
  const url =
    `${ajustes.azureOpenaiEndpoint.replace(/\/+$/, "")}/openai/deployments/` +
    `${ajustes.azureOpenaiDespliegueEmbeddings}/embeddings?api-version=${encodeURIComponent(ajustes.azureOpenaiApiVersion)}`;
  return async (consulta) => {
    const token = await proveedorToken();
    const cuerpo = (await publicarJson(
      url,
      { input: consulta, dimensions: DIMENSION },
      { Authorization: `Bearer ${token}` },
    )) as { data?: { embedding?: unknown }[] } | null;
    const embedding = cuerpo?.data?.[0]?.embedding;
    if (!esVector(embedding)) {
      throw new Error("Azure OpenAI no ha devuelto ningún embedding");
    }
    return embedding;
  };
}

/**
 * Embebedor según el proveedor configurado. El vector siempre tiene 768 dimensiones; si no, falla.
 * Con Azure falla al crearse si falta el endpoint o el despliegue. `proveedorToken` solo se inyecta en los tests.
 */
export function crearEmbebedor(ajustes: Ajustes, proveedorToken?: ProveedorToken): Embebedor {
  const embeber =
    ajustes.proveedorIa === "azure"
      ? embebedorAzure(ajustes, proveedorToken ?? proveedorTokenEntra(ajustes))
      : embebedorOllama(ajustes);
  return async (consulta) => {
    const vector = await embeber(consulta);
    if (vector.length !== DIMENSION) {
      throw new Error(`El embedding tiene ${vector.length} posiciones y se esperaban ${DIMENSION}`);
    }
    return vector.map(Number);
  };
}

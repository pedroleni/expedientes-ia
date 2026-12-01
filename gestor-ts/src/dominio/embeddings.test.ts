import { afterEach, describe, expect, it, vi } from "vitest";
import { leerAjustes } from "../config.js";
import { crearEmbebedor } from "./embeddings.js";

const vector = (n: number): number[] => Array.from({ length: n }, (_, i) => i / 1000);

function respuestaJson(cuerpo: unknown, estado = 200): Response {
  return new Response(JSON.stringify(cuerpo), { status: estado, headers: { "content-type": "application/json" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("embebedor de Ollama", () => {
  const ajustes = leerAjustes({ OLLAMA_URL: "http://ollama:11434", MODELO_EMBEDDINGS: "nomic-embed-text" });

  it("envía el prefijo search_query y devuelve el vector", async () => {
    const simulado = vi.fn(() => Promise.resolve(respuestaJson({ embeddings: [vector(768)] })));
    vi.stubGlobal("fetch", simulado);
    const resultado = await crearEmbebedor(ajustes)("contrato de suministro");
    expect(resultado).toHaveLength(768);
    const [url, init] = simulado.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://ollama:11434/api/embed");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      model: "nomic-embed-text",
      input: "search_query: contrato de suministro",
    });
  });

  it("rechaza un vector que no tiene 768 dimensiones", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(respuestaJson({ embeddings: [vector(10)] })));
    await expect(crearEmbebedor(ajustes)("x")).rejects.toThrow(/768/);
  });

  it("falla si Ollama no devuelve ningún embedding", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(respuestaJson({})));
    await expect(crearEmbebedor(ajustes)("x")).rejects.toThrow();
  });

  it("falla si Ollama responde con error", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(respuestaJson({}, 500)));
    await expect(crearEmbebedor(ajustes)("x")).rejects.toThrow();
  });
});

describe("embebedor de Azure", () => {
  it("falla al crearse sin azureOpenaiEndpoint", () => {
    const ajustes = leerAjustes({ PROVEEDOR_IA: "azure", AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS: "emb" });
    expect(() => crearEmbebedor(ajustes)).toThrow(/azureOpenaiEndpoint/);
  });

  it("falla al crearse sin despliegue de embeddings", () => {
    const ajustes = leerAjustes({ PROVEEDOR_IA: "azure", AZURE_OPENAI_ENDPOINT: "https://x.openai.azure.com" });
    expect(() => crearEmbebedor(ajustes)).toThrow(/azureOpenaiDespliegueEmbeddings/);
  });

  it("pide 768 dimensiones con token Bearer, sin clave y sin prefijo", async () => {
    const ajustes = leerAjustes({
      PROVEEDOR_IA: "azure",
      AZURE_OPENAI_ENDPOINT: "https://x.openai.azure.com/",
      AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS: "emb",
    });
    const simulado = vi.fn(() => Promise.resolve(respuestaJson({ data: [{ embedding: vector(768) }] })));
    vi.stubGlobal("fetch", simulado);
    const resultado = await crearEmbebedor(ajustes, () => Promise.resolve("token-de-prueba"))("consulta");
    expect(resultado).toHaveLength(768);
    const [url, init] = simulado.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://x.openai.azure.com/openai/deployments/emb/embeddings?api-version=2024-10-21");
    expect(init.headers).toEqual(expect.objectContaining({ Authorization: "Bearer token-de-prueba" }));
    expect(JSON.parse(init.body as string)).toEqual({ input: "consulta", dimensions: 768 });
  });

  it("rechaza un vector de otra dimensión", async () => {
    const ajustes = leerAjustes({
      PROVEEDOR_IA: "azure",
      AZURE_OPENAI_ENDPOINT: "https://x.openai.azure.com",
      AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS: "emb",
    });
    vi.stubGlobal("fetch", () => Promise.resolve(respuestaJson({ data: [{ embedding: vector(1536) }] })));
    await expect(crearEmbebedor(ajustes, () => Promise.resolve("t"))("x")).rejects.toThrow(/768/);
  });
});

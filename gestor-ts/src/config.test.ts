import { describe, expect, it } from "vitest";
import { comprobarConfigAzure, leerAjustes } from "./config.js";

describe("leerAjustes", () => {
  it("da los mismos valores por defecto que la configuración de Python", () => {
    expect(leerAjustes({})).toEqual({
      databaseUrl: "postgresql://expedientes:expedientes@localhost:5433/expedientes",
      entraTenantId: "",
      gestorClientId: "",
      apiClientId: "",
      gestorHostsPermitidos: ["gestor:8001", "localhost:8001", "127.0.0.1:8001"],
      gestorUrlRecurso: "http://gestor:8001/mcp",
      proveedorIa: "ollama",
      ollamaUrl: "http://localhost:11434",
      modeloEmbeddings: "nomic-embed-text",
      azureOpenaiEndpoint: "",
      azureOpenaiApiVersion: "2024-10-21",
      azureOpenaiDespliegueEmbeddings: "",
      azureClientIdIdentidad: "",
    });
  });

  it("separa los hosts por comas sin espacios ni elementos vacíos", () => {
    const ajustes = leerAjustes({ GESTOR_HOSTS_PERMITIDOS: " a:1 , ,b:2,, c:3 " });
    expect(ajustes.gestorHostsPermitidos).toEqual(["a:1", "b:2", "c:3"]);
  });

  it("lee las variables de entorno", () => {
    const ajustes = leerAjustes({
      DATABASE_URL: "postgresql://x/y",
      ENTRA_TENANT_ID: "tenant",
      GESTOR_CLIENT_ID: "gestor",
      API_CLIENT_ID: "api",
      PROVEEDOR_IA: "azure",
      AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS: "emb",
    });
    expect(ajustes).toMatchObject({
      databaseUrl: "postgresql://x/y",
      entraTenantId: "tenant",
      gestorClientId: "gestor",
      apiClientId: "api",
      proveedorIa: "azure",
      azureOpenaiDespliegueEmbeddings: "emb",
    });
  });

  it("rechaza un proveedor de IA desconocido", () => {
    expect(() => leerAjustes({ PROVEEDOR_IA: "otro" })).toThrow(/PROVEEDOR_IA/);
  });
});

describe("comprobarConfigAzure", () => {
  const azure = leerAjustes({ PROVEEDOR_IA: "azure" });

  it.each(["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_AD_TOKEN"])("rechaza %s con Azure", (nombre) => {
    expect(() => comprobarConfigAzure(azure, { [nombre]: "secreto" })).toThrow(nombre);
  });

  it("no pone pegas sin claves, ni con Ollama", () => {
    expect(() => comprobarConfigAzure(azure, {})).not.toThrow();
    expect(() => comprobarConfigAzure(leerAjustes({}), { AZURE_OPENAI_API_KEY: "x" })).not.toThrow();
  });

  it("no incluye el valor de la clave en el mensaje", () => {
    expect(() => comprobarConfigAzure(azure, { AZURE_OPENAI_API_KEY: "valor-secreto" })).toThrow(
      /AZURE_OPENAI_API_KEY(?!.*valor-secreto)/,
    );
  });
});

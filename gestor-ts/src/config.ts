/** Configuración del gestor, leída de las mismas variables y con los mismos valores por defecto que `backend/src/expedientes/config.py`. */

export interface Ajustes {
  databaseUrl: string;
  entraTenantId: string;
  gestorClientId: string;
  apiClientId: string;
  gestorHostsPermitidos: string[];
  gestorUrlRecurso: string;
  proveedorIa: "ollama" | "azure";
  ollamaUrl: string;
  modeloEmbeddings: string;
  azureOpenaiEndpoint: string;
  azureOpenaiApiVersion: string;
  azureOpenaiDespliegueEmbeddings: string;
  azureClientIdIdentidad: string;
}

export type Entorno = Record<string, string | undefined>;

const VARIABLES_PROHIBIDAS_AZURE = ["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_AD_TOKEN"];

/** Valores de una variable separada por comas, sin espacios ni elementos vacíos. */
function lista(valor: string): string[] {
  return valor
    .split(",")
    .map((elemento) => elemento.trim())
    .filter((elemento) => elemento !== "");
}

function proveedor(valor: string): "ollama" | "azure" {
  if (valor !== "ollama" && valor !== "azure") {
    throw new Error(`PROVEEDOR_IA debe ser «ollama» o «azure», no «${valor}»`);
  }
  return valor;
}

export function leerAjustes(entorno: Entorno = process.env): Ajustes {
  const texto = (nombre: string, porDefecto: string): string => entorno[nombre] ?? porDefecto;
  return {
    databaseUrl: texto("DATABASE_URL", "postgresql://expedientes:expedientes@localhost:5433/expedientes"),
    entraTenantId: texto("ENTRA_TENANT_ID", ""),
    gestorClientId: texto("GESTOR_CLIENT_ID", ""),
    apiClientId: texto("API_CLIENT_ID", ""),
    gestorHostsPermitidos: lista(texto("GESTOR_HOSTS_PERMITIDOS", "gestor:8001,localhost:8001,127.0.0.1:8001")),
    gestorUrlRecurso: texto("GESTOR_URL_RECURSO", "http://gestor:8001/mcp"),
    proveedorIa: proveedor(texto("PROVEEDOR_IA", "ollama")),
    ollamaUrl: texto("OLLAMA_URL", "http://localhost:11434"),
    modeloEmbeddings: texto("MODELO_EMBEDDINGS", "nomic-embed-text"),
    azureOpenaiEndpoint: texto("AZURE_OPENAI_ENDPOINT", ""),
    azureOpenaiApiVersion: texto("AZURE_OPENAI_API_VERSION", "2024-10-21"),
    azureOpenaiDespliegueEmbeddings: texto("AZURE_OPENAI_DESPLIEGUE_EMBEDDINGS", ""),
    azureClientIdIdentidad: texto("AZURE_CLIENT_ID_IDENTIDAD", ""),
  };
}

/**
 * Falla si con Azure hay una clave o un token de Azure OpenAI en el entorno: solo se usa Entra ID.
 * Es la misma regla que `comprobar_config_azure` de Python.
 */
export function comprobarConfigAzure(ajustes: Ajustes, entorno: Entorno = process.env): void {
  if (ajustes.proveedorIa !== "azure") return;
  const presentes = VARIABLES_PROHIBIDAS_AZURE.filter((nombre) => entorno[nombre]);
  if (presentes.length > 0) {
    throw new Error(
      `Con PROVEEDOR_IA=azure no debe haber ${presentes.join(", ")} en el entorno: solo se usa Entra ID`,
    );
  }
}

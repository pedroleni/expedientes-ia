/**
 * Arranque SOLO PARA PRUEBAS del gestor, sin Entra ni Ollama. Lo usa la prueba de interoperabilidad
 * con el cliente Python (`pruebas/interop_cliente_python.py`) y nunca se usa en producción: no se
 * compila a `dist/` (está excluido en `tsconfig.json`), así que no llega a la imagen de Docker.
 *
 * - Los tokens se validan con un JWKS falso leído del fichero de `JWKS_PRUEBAS`, con las claves
 *   públicas de quien firma los tokens de prueba. El resto de la validación es la de siempre.
 * - La consulta de búsqueda se embebe siempre en el mismo vector: el eje 1 de 768 dimensiones, que
 *   es el del expediente del concurso en los datos de la prueba, como el `EmbebedorFalso(vector(1))`
 *   de `backend/tests/gestor/conftest.py`.
 *
 * Uso: `JWKS_PRUEBAS=jwks.json DATABASE_URL=... PUERTO=... npx tsx src/servidor-pruebas.ts`, con las
 * mismas variables que el gestor (`ENTRA_TENANT_ID`, `GESTOR_CLIENT_ID`, `API_CLIENT_ID`...).
 */

import { readFileSync } from "node:fs";
import { createLocalJWKSet, type JSONWebKeySet } from "jose";
import { arrancarGestor } from "./arranque.js";
import { leerAjustes } from "./config.js";
import { DIMENSION, type Embebedor } from "./dominio/embeddings.js";
import { ValidadorEntra } from "./identidad/validador.js";

const EJE_DE_LA_CONSULTA = 1;

function jwksDelFichero(): JSONWebKeySet {
  const ruta = process.env.JWKS_PRUEBAS;
  if (!ruta) throw new Error("Falta JWKS_PRUEBAS: la ruta del JWKS falso");
  // `createLocalJWKSet` comprueba la forma (`keys` como lista de JWK) y lanza si no la tiene.
  return JSON.parse(readFileSync(ruta, "utf-8")) as JSONWebKeySet;
}

const embebedorDeterminista: Embebedor = () => {
  const vector = new Array<number>(DIMENSION).fill(0);
  vector[EJE_DE_LA_CONSULTA] = 1;
  return Promise.resolve(vector);
};

/** Con tokens falsos solo se atiende una base de test: su nombre tiene que contener «test». */
function comprobarBaseDeTest(databaseUrl: string): void {
  let base: string;
  try {
    base = new URL(databaseUrl).pathname.slice(1);
  } catch {
    // Sin la URL en el mensaje: lleva la contraseña.
    throw new Error("DATABASE_URL no es una URL válida");
  }
  if (!base.includes("test")) {
    throw new Error("solo se arranca contra una base de test (su nombre tiene que contener «test»)");
  }
}

if (process.env.NODE_ENV === "production") {
  console.error("servidor-pruebas.ts no se arranca con NODE_ENV=production");
  process.exit(1);
}

try {
  const ajustes = leerAjustes();
  comprobarBaseDeTest(ajustes.databaseUrl);
  const validador = new ValidadorEntra(ajustes.entraTenantId, ajustes.gestorClientId, {
    jwks: createLocalJWKSet(jwksDelFichero()),
  });
  arrancarGestor({ validador, embeber: embebedorDeterminista });
} catch (error) {
  console.error("No se ha podido arrancar el gestor de pruebas:", error instanceof Error ? error.message : error);
  process.exit(1);
}

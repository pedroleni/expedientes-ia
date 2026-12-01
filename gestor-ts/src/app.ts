/**
 * App del gestor documental: la bandeja REST y el servidor MCP en una misma app de Express, como
 * `gestor/app.py`.
 *
 * - `GET /salud`.
 * - `POST /bandeja`: la API sube aquí el PDF con el token OBO de quien lo sube.
 * - `/mcp`: el servidor MCP (Streamable HTTP, sin sesión), detrás de `requireBearerAuth` del SDK.
 * - `/.well-known/oauth-protected-resource/mcp`: los metadatos del recurso protegido.
 *
 * Crear la app no abre conexiones: el pool lo crea quien llama.
 */

import express from "express";
import { metadataHandler } from "@modelcontextprotocol/sdk/server/auth/handlers/metadata.js";
import { requireBearerAuth } from "@modelcontextprotocol/sdk/server/auth/middleware/bearerAuth.js";
import { InvalidTokenError } from "@modelcontextprotocol/sdk/server/auth/errors.js";
import type { OAuthTokenVerifier } from "@modelcontextprotocol/sdk/server/auth/provider.js";
import { getOAuthProtectedResourceMetadataUrl } from "@modelcontextprotocol/sdk/server/auth/router.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import type pg from "pg";
import { manejadorBandeja } from "./bandeja.js";
import type { Ajustes } from "./config.js";
import { crearEmbebedor, type Embebedor } from "./dominio/embeddings.js";
import { ValidadorEntra, verificarTokenGestor } from "./identidad/validador.js";
import { Llamante } from "./mcp/llamante.js";
import { crearServidorMcp, type DependenciasMcp } from "./mcp/servidor-mcp.js";
import { crearRegistro } from "./registro.js";

const registro = crearRegistro("gestor.app");
const RUTA_MCP = "/mcp";

export interface Dependencias {
  ajustes: Ajustes;
  pool: pg.Pool;
  /** En los tests, con un JWKS falso; si no, el de Entra con el client id del gestor como audiencia. */
  validador?: ValidadorEntra;
  /** Embedding de la consulta de búsqueda; si no, el del proveedor configurado. */
  embeber?: Embebedor;
}

/**
 * Lo que el SDK necesita para `requireBearerAuth`: el token se valida con `verificarTokenGestor` y
 * el `Llamante` sale de la identidad validada. Un token que no vale da 401.
 */
function verificador(validador: ValidadorEntra, apiClientId: string): OAuthTokenVerifier {
  return {
    async verifyAccessToken(token) {
      const identidad = await verificarTokenGestor(validador, apiClientId, token);
      if (identidad === null) throw new InvalidTokenError("Token no válido");
      return {
        token,
        clientId: identidad.appId ?? "",
        scopes: [...(identidad.scopes.size > 0 ? identidad.scopes : identidad.roles)].sort(),
        expiresAt: identidad.expira,
        extra: { llamante: new Llamante(identidad) },
      };
    },
  };
}

/**
 * Lo que acepta el `BearerAuthBackend` de Python: `Bearer`, un espacio y el token entero, sin más
 * espacios. `requireBearerAuth` se queda con el segundo trozo y descarta el resto, así que
 * «Bearer <token> basura» pasaría; aquí da 401 antes de llegar a él.
 */
const CABECERA_BEARER = /^Bearer [^ ]+$/i;

function cabeceraBearerEstricta(urlMetadatos: string): express.RequestHandler {
  return (peticion, respuesta, siguiente) => {
    const cabecera = peticion.headers.authorization;
    if (cabecera === undefined || CABECERA_BEARER.test(cabecera)) {
      siguiente();
      return;
    }
    // La misma respuesta que da `requireBearerAuth` a una cabecera mal formada.
    const error = new InvalidTokenError("Invalid Authorization header format, expected 'Bearer TOKEN'");
    respuesta.set(
      "WWW-Authenticate",
      `Bearer error="${error.errorCode}", error_description="${error.message}", resource_metadata="${urlMetadatos}"`,
    );
    respuesta.status(401).json(error.toResponseObject());
  };
}

/** Un host permitido coincide exacto o, si acaba en `:*`, con cualquier puerto (como el SDK de Python). */
function hostPermitido(host: string | undefined, permitidos: readonly string[]): boolean {
  if (!host) return false;
  return permitidos.some((permitido) =>
    permitido.endsWith(":*") ? host.startsWith(permitido.slice(0, -1)) : host === permitido,
  );
}

/**
 * Protección contra DNS rebinding de `TransportSecurityMiddleware` de Python: 421 si el `Host` no
 * está entre los permitidos y 403 si llega una cabecera `Origin` (no se admite ningún origen).
 */
function seguridadDelTransporte(hostsPermitidos: readonly string[]): express.RequestHandler {
  return (peticion, respuesta, siguiente) => {
    if (!hostPermitido(peticion.headers.host, hostsPermitidos)) {
      registro.aviso("Petición MCP rechazada: Host no permitido");
      respuesta.status(421).type("text/plain").send("Invalid Host header");
      return;
    }
    if (peticion.headers.origin) {
      registro.aviso("Petición MCP rechazada: Origin no permitido");
      respuesta.status(403).type("text/plain").send("Invalid Origin header");
      return;
    }
    siguiente();
  };
}

/**
 * Atiende una petición MCP con un servidor y un transporte nuevos y sin sesión: el cliente de
 * Python abre una conexión por llamada, así que no hace falta guardar sesiones entre peticiones.
 */
function manejadorMcp(deps: DependenciasMcp): express.RequestHandler {
  return async (peticion, respuesta, siguiente) => {
    const servidor = crearServidorMcp(deps);
    const transporte = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
    respuesta.on("close", () => {
      void transporte.close();
      void servidor.close();
    });
    try {
      await servidor.connect(transporte);
      await transporte.handleRequest(peticion, respuesta);
    } catch (excepcion) {
      siguiente(excepcion);
    }
  };
}

/** Sin sesión no hay flujo de eventos (GET) ni sesión que cerrar (DELETE). */
function metodoNoPermitido(_peticion: express.Request, respuesta: express.Response): void {
  respuesta
    .status(405)
    .set("Allow", "POST")
    .json({ jsonrpc: "2.0", error: { code: -32000, message: "Method not allowed." }, id: null });
}

/**
 * Último recurso: 500 sin ningún detalle; en el log, solo el tipo del error. Si la respuesta ya
 * había empezado, se corta la conexión: pasarle el error a Express lo escribiría entero (mensaje y
 * pila) en la consola.
 */
export function errorInesperado(
  excepcion: unknown,
  _peticion: express.Request,
  respuesta: express.Response,
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- Express reconoce un manejador de errores por sus cuatro parámetros.
  _siguiente: express.NextFunction,
): void {
  const tipo = excepcion instanceof Error ? excepcion.name : typeof excepcion;
  registro.aviso(`Error inesperado al atender una petición (${tipo})`);
  if (respuesta.headersSent) {
    respuesta.destroy();
    return;
  }
  respuesta.status(500).json({ detail: "Internal Server Error" });
}

export function crearApp(deps: Dependencias): express.Express {
  const { ajustes, pool } = deps;
  const validador = deps.validador ?? new ValidadorEntra(ajustes.entraTenantId, ajustes.gestorClientId);
  const embeber = deps.embeber ?? crearEmbebedor(ajustes);
  const urlRecurso = new URL(ajustes.gestorUrlRecurso);
  const urlMetadatos = getOAuthProtectedResourceMetadataUrl(urlRecurso);

  const app = express();
  app.disable("x-powered-by");

  app.get("/salud", (_peticion, respuesta) => {
    respuesta.json({ estado: "ok" });
  });

  app.post("/bandeja", manejadorBandeja({ pool, validador }));

  // RFC 9728: los metadatos del recurso protegido, en la ruta que corresponde a la URL del recurso.
  app.use(
    new URL(urlMetadatos).pathname,
    metadataHandler({
      // El `aud` de Entra es el client id del gestor, no esta URL: la audiencia la comprueba el validador.
      resource: ajustes.gestorUrlRecurso,
      authorization_servers: [validador.emisor],
      bearer_methods_supported: ["header"],
    }),
  );

  // Como en Python: primero el token (401) y después el Host y el Origin del transporte.
  app.all(
    RUTA_MCP,
    cabeceraBearerEstricta(urlMetadatos),
    requireBearerAuth({ verifier: verificador(validador, ajustes.apiClientId), resourceMetadataUrl: urlMetadatos }),
    seguridadDelTransporte(ajustes.gestorHostsPermitidos),
  );
  app.post(RUTA_MCP, manejadorMcp({ pool, embeber }));
  app.all(RUTA_MCP, metodoNoPermitido);

  app.use(errorInesperado);
  return app;
}

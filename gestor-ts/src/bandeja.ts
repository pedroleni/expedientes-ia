/**
 * `POST /bandeja`: la API sube aquí el PDF con el token OBO de quien lo sube. Porta `subir_a_bandeja`,
 * `_leer_pdf` y `_nombre_seguro` de `gestor/app.py` y `dependencia_identidad` de `tokens_entra.py`.
 *
 * El token se valida antes de leer el cuerpo. Los grupos que podrán ver el documento son los del
 * token de quien lo sube, nunca un dato de la petición.
 */

import express from "express";
import multer from "multer";
import type pg from "pg";
import { extraerTexto } from "./dominio/texto.js";
import { guardarDocumento } from "./dominio/repositorio.js";
import { ErrorToken, type Identidad, type ValidadorEntra } from "./identidad/validador.js";
import { AMBITO_GESTIONAR } from "./mcp/llamante.js";
import { crearRegistro } from "./registro.js";

const registro = crearRegistro("gestor.bandeja");

export const TAMANO_MAXIMO = 10 * 1024 * 1024;
// Lo que el multipart añade al archivo (cabeceras y separadores), con holgura.
export const MARGEN_MULTIPART = 64 * 1024;
const NOMBRE_POR_DEFECTO = "documento.pdf";
const LONGITUD_MAXIMA_NOMBRE = 255;
const CAMPO_ARCHIVO = "archivo";

export const MENSAJES_422 = {
  no_es_pdf: "El archivo no es un PDF",
  sin_texto: "El PDF no tiene texto",
  demasiado_grande: "El archivo supera el máximo de 10 MB",
  sin_archivo: "Falta el archivo",
} as const;
type Motivo422 = keyof typeof MENSAJES_422;

// Lo que `str.isprintable()` de Python no da por imprimible: las categorías C, Zl, Zp y Zs, salvo
// el espacio normal.
const NO_IMPRIMIBLE = /[\p{C}\p{Zl}\p{Zp}]|(?! )\p{Zs}/gu;

/** Error HTTP con el cuerpo `{"detail": ...}` de FastAPI. */
class ErrorHttp extends Error {
  constructor(
    readonly estado: number,
    readonly detalle: string,
    readonly cabeceras: Record<string, string> = {},
  ) {
    super(detalle);
    this.name = "ErrorHttp";
  }
}

function rechazo(motivo: Motivo422): ErrorHttp {
  return new ErrorHttp(422, MENSAJES_422[motivo]);
}

function esMotivo422(valor: string): valor is Motivo422 {
  return Object.hasOwn(MENSAJES_422, valor);
}

/**
 * Solo el nombre del archivo, sin rutas ni caracteres de control, como `_nombre_seguro` de Python:
 * el último componente de la ruta (sin vacíos ni «.»), sin lo que Python no da por imprimible, sin
 * espacios a los lados y con 255 caracteres como mucho.
 */
export function nombreSeguro(nombre: string | undefined): string {
  const componentes = (nombre ?? "")
    .replaceAll("\\", "/")
    .split("/")
    .filter((componente) => componente !== "" && componente !== ".");
  const base = (componentes.at(-1) ?? "").replace(NO_IMPRIMIBLE, "").trim();
  return Array.from(base).slice(0, LONGITUD_MAXIMA_NOMBRE).join("") || NOMBRE_POR_DEFECTO;
}

/**
 * Exige `Authorization: Bearer` con el ámbito `Documentos.Gestionar`, como `dependencia_identidad`:
 * 401 sin cabecera o con un token no válido y 403 si falta el ámbito. Los tokens de aplicación no
 * traen `scp`, así que aquí siempre reciben 403.
 */
async function identidadConAmbito(validador: ValidadorEntra, cabecera: string | undefined): Promise<Identidad> {
  // Como `HTTPBearer` de FastAPI: el esquema hasta el primer espacio y el resto, el token.
  const espacio = (cabecera ?? "").indexOf(" ");
  const esquema = espacio === -1 ? cabecera : cabecera!.slice(0, espacio);
  const token = espacio === -1 ? "" : cabecera!.slice(espacio + 1);
  if (!esquema || !token || esquema.toLowerCase() !== "bearer") {
    throw new ErrorHttp(401, "Falta el token de acceso", { "WWW-Authenticate": "Bearer" });
  }
  let identidad: Identidad;
  try {
    identidad = await validador.validar(token);
  } catch (excepcion) {
    if (!(excepcion instanceof ErrorToken)) throw excepcion;
    throw new ErrorHttp(401, "Token de acceso no válido", { "WWW-Authenticate": 'Bearer error="invalid_token"' });
  }
  if (!identidad.scopes.has(AMBITO_GESTIONAR)) {
    registro.info(`Acceso denegado: el token no tiene el ámbito ${AMBITO_GESTIONAR}`);
    throw new ErrorHttp(403, `Falta el ámbito ${AMBITO_GESTIONAR}`, {
      "WWW-Authenticate": `Bearer error="insufficient_scope", scope="${AMBITO_GESTIONAR}"`,
    });
  }
  return identidad;
}

const formulario = multer({
  storage: multer.memoryStorage(),
  // La ruta llega entera y la limpia `nombreSeguro`, como en Python; el nombre se lee en UTF-8.
  preservePath: true,
  defParamCharset: "utf8",
  limits: { fileSize: TAMANO_MAXIMO, files: 1, fields: 10 },
}).any();

/** Lee el multipart con multer; sus límites dan 422 (archivo grande) o 400 (formulario no válido). */
function leerFormulario(peticion: express.Request, respuesta: express.Response): Promise<void> {
  return new Promise((resolver, rechazar) => {
    formulario(peticion, respuesta, (excepcion?: unknown) => {
      if (excepcion === undefined || excepcion === null) return resolver();
      if (excepcion instanceof multer.MulterError) {
        return rechazar(excepcion.code === "LIMIT_FILE_SIZE" ? rechazo("demasiado_grande") : new ErrorHttp(400, "Formulario no válido"));
      }
      // Un multipart mal formado: el parser no lo ha podido leer.
      rechazar(new ErrorHttp(400, "Formulario no válido"));
    });
  });
}

/** Lee el campo `archivo` del multipart sin pasar de 10 MB. */
async function leerPdf(peticion: express.Request, respuesta: express.Response): Promise<{ nombre: string; pdf: Buffer }> {
  const longitud = peticion.headers["content-length"];
  if (longitud === undefined || !/^\d+$/.test(longitud)) {
    throw new ErrorHttp(411, "Falta la longitud de la petición");
  }
  // Se corta antes de leer el cuerpo: nada de guardar en memoria un archivo enorme.
  if (Number(longitud) > TAMANO_MAXIMO + MARGEN_MULTIPART) throw rechazo("demasiado_grande");
  await leerFormulario(peticion, respuesta);
  const archivos = Array.isArray(peticion.files) ? peticion.files : [];
  const archivo = archivos.find((fichero) => fichero.fieldname === CAMPO_ARCHIVO);
  if (archivo === undefined) throw rechazo("sin_archivo");
  return { nombre: nombreSeguro(archivo.originalname), pdf: archivo.buffer };
}

async function extraer(pdf: Buffer): Promise<string> {
  try {
    return await extraerTexto(pdf);
  } catch (excepcion) {
    const mensaje = excepcion instanceof Error ? excepcion.message : "";
    throw rechazo(esMotivo422(mensaje) ? mensaje : "no_es_pdf");
  }
}

export interface DependenciasBandeja {
  pool: pg.Pool;
  validador: ValidadorEntra;
}

/** Manejador de `POST /bandeja`: responde 201 `{"documento_id": ...}`. */
export function manejadorBandeja(deps: DependenciasBandeja): express.RequestHandler {
  return async (peticion, respuesta, siguiente) => {
    try {
      const identidad = await identidadConAmbito(deps.validador, peticion.headers.authorization);
      const { nombre, pdf } = await leerPdf(peticion, respuesta);
      const texto = await extraer(pdf);
      const documentoId = await guardarDocumento(deps.pool, {
        nombreArchivo: nombre,
        pdf,
        texto,
        gruposPermitidos: identidad.grupos,
        subidoPor: identidad.oid,
      });
      registro.info(`Documento ${documentoId} recibido en la bandeja (${pdf.length} bytes)`);
      respuesta.status(201).json({ documento_id: documentoId });
    } catch (excepcion) {
      if (!(excepcion instanceof ErrorHttp)) return siguiente(excepcion);
      respuesta.status(excepcion.estado).set(excepcion.cabeceras).json({ detail: excepcion.detalle });
    }
  };
}

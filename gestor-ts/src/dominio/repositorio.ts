/**
 * Acceso a las tablas del gestor documental (esquema `gestor`).
 *
 * Aquí no se comprueban permisos de quien llama: eso lo hace el servidor MCP con el token
 * validado. Lo que sí garantiza el repositorio es que la búsqueda nunca sale de los grupos
 * guardados con el documento al subirlo.
 */
import type pg from "pg";
import pgvector from "pgvector/pg";
import { DIMENSION } from "./embeddings.js";
import { extraerNifs, extraerNumerosProcedimiento } from "./extractores.js";
import { MAX_CANDIDATOS, type Candidato } from "./modelos.js";

const CAMPOS_EXPEDIENTE = ["id", "numero_procedimiento", "titulo", "partes", "grupo", "resumen"] as const;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** El documento ya está archivado en otro expediente; no se mueve. */
export class DocumentoYaArchivado extends Error {
  constructor() {
    super("ya_archivado_en_otro_expediente");
    this.name = "DocumentoYaArchivado";
  }
}

export interface FilaDocumento {
  id: string;
  nombre_archivo: string;
  texto: string;
  numeros_procedimiento: string[];
  nifs: string[];
  grupos_permitidos: string[];
  subido_por: string;
  estado: string;
  expediente_id: string | null;
  tipo_documento: string | null;
  archivado_por: string | null;
  archivado_en: Date | null;
  creado: Date;
}

export interface ExpedienteNuevo {
  id: string;
  numero_procedimiento: string;
  titulo: string;
  partes: { nombre: string; nif: string }[];
  grupo: string;
  resumen: string;
}

/** Una id que no es un UUID válido se trata como inexistente. */
function uuidValido(valor: string): string | null {
  return UUID.test(valor) ? valor.toLowerCase() : null;
}

/** Mayúsculas y sin guiones ni espacios, como los devuelve `extraerNifs`. */
export function normalizarNif(nif: string): string {
  return nif.replaceAll("-", "").replaceAll(" ", "").toUpperCase();
}

function literalVector(valores: readonly number[]): string {
  if (valores.length !== DIMENSION) {
    throw new Error(`El vector tiene ${valores.length} posiciones y se esperaban ${DIMENSION}`);
  }
  return pgvector.toSql([...valores]) as string;
}

function nifsDePartes(partes: unknown): string[] {
  if (!Array.isArray(partes)) return [];
  const nifs: string[] = [];
  for (const parte of partes as unknown[]) {
    const nif = typeof parte === "object" && parte !== null ? (parte as { nif?: unknown }).nif : undefined;
    if (typeof nif === "string" && nif) nifs.push(normalizarNif(nif));
  }
  return [...new Set(nifs)];
}

interface FilaExpediente {
  id: string;
  numero_procedimiento: string;
  titulo: string;
  partes: unknown;
  grupo: string;
}

function candidato(fila: FilaExpediente, puntuacion: number): Candidato {
  return {
    id: fila.id,
    numero_procedimiento: fila.numero_procedimiento,
    titulo: fila.titulo,
    nifs: nifsDePartes(fila.partes),
    grupo: fila.grupo,
    puntuacion,
  };
}

/**
 * Guarda el documento en la bandeja y devuelve su id (uuid en texto).
 *
 * Los números de procedimiento y los NIF se sacan aquí del texto, para que el gestor tenga su
 * propia copia y no dependa de lo que diga quien llama.
 */
export async function guardarDocumento(
  pool: pg.Pool,
  datos: {
    nombreArchivo: string;
    pdf: Buffer;
    texto: string;
    gruposPermitidos: Iterable<string>;
    subidoPor: string;
  },
): Promise<string> {
  const { rows } = await pool.query<{ id: string }>(
    `INSERT INTO gestor.documentos
         (nombre_archivo, pdf, texto, numeros_procedimiento, nifs, grupos_permitidos, subido_por)
     VALUES ($1, $2, $3, $4, $5, $6, $7)
     RETURNING id`,
    [
      datos.nombreArchivo,
      datos.pdf,
      datos.texto,
      extraerNumerosProcedimiento(datos.texto),
      extraerNifs(datos.texto),
      [...new Set(datos.gruposPermitidos)].sort(),
      datos.subidoPor,
    ],
  );
  return String(rows[0]!.id);
}

/** Datos del documento, sin el PDF. `null` si no existe o el id no es un uuid. */
export async function obtenerDocumento(pool: pg.Pool, id: string): Promise<FilaDocumento | null> {
  const identificador = uuidValido(id);
  if (identificador === null) return null;
  const { rows } = await pool.query<FilaDocumento>(
    `SELECT id, nombre_archivo, texto, numeros_procedimiento, nifs, grupos_permitidos,
            subido_por, estado, expediente_id, tipo_documento, archivado_por,
            archivado_en, creado
     FROM gestor.documentos
     WHERE id = $1`,
    [identificador],
  );
  return rows[0] ?? null;
}

/**
 * Candidatos para un documento, solo entre los expedientes de sus grupos.
 *
 * El filtro por `grupos_permitidos` del documento va en el `WHERE`, antes de ordenar. Primero las
 * coincidencias exactas por número de procedimiento o por NIF de alguna parte (puntuación 1.0) y
 * después el resto por similitud coseno entre la consulta y el resumen del expediente.
 */
export async function buscarExpedientes(
  pool: pg.Pool,
  datos: {
    documentoId: string;
    numero: string | null;
    nifs: readonly string[];
    vector: readonly number[];
    limite?: number;
  },
): Promise<Candidato[]> {
  const identificador = uuidValido(datos.documentoId);
  if (identificador === null) return [];
  const consulta = literalVector(datos.vector);
  const limite = Math.min(datos.limite ?? MAX_CANDIDATOS, MAX_CANDIDATOS);
  const { rows } = await pool.query<FilaExpediente & { exacto: boolean; similitud: number }>(
    `WITH visibles AS (
         SELECT e.id, e.numero_procedimiento, e.titulo, e.partes, e.grupo,
                (
                    ($2::text IS NOT NULL AND e.numero_procedimiento = $2::text)
                    OR EXISTS (
                        SELECT 1
                        FROM jsonb_array_elements(e.partes) AS parte
                        WHERE upper(replace(replace(parte ->> 'nif', '-', ''), ' ', ''))
                              = ANY($3::text[])
                    )
                ) AS exacto,
                coalesce(1 - (e.resumen_embedding <=> $4::vector), 0) AS similitud
         FROM gestor.expedientes AS e
         JOIN gestor.documentos AS d ON d.id = $1
         WHERE e.grupo = ANY(d.grupos_permitidos)
     )
     SELECT id, numero_procedimiento, titulo, partes, grupo, exacto, similitud
     FROM visibles
     ORDER BY exacto DESC, similitud DESC, id
     LIMIT $5`,
    [identificador, datos.numero || null, datos.nifs.map(normalizarNif), consulta, limite],
  );
  return rows.map((fila) => candidato(fila, fila.exacto ? 1.0 : Number(fila.similitud)));
}

/**
 * Datos de los expedientes pedidos, en el mismo orden; los que no existen se omiten.
 *
 * Con `grupos = null` no se filtra (la aplicación ve todos). Con un conjunto, solo los
 * expedientes de esos grupos. Aquí no se puntúa: `puntuacion` vale 0.
 */
export async function describirExpedientes(
  pool: pg.Pool,
  ids: readonly string[],
  grupos: ReadonlySet<string> | null,
): Promise<Candidato[]> {
  const { rows } = await pool.query<FilaExpediente>(
    `SELECT id, numero_procedimiento, titulo, partes, grupo
     FROM gestor.expedientes
     WHERE id = ANY($1::text[])
       AND ($2::boolean OR grupo = ANY($3::text[]))
     ORDER BY array_position($1::text[], id)`,
    [[...ids], grupos === null, [...(grupos ?? [])].sort()],
  );
  return rows.map((fila) => candidato(fila, 0));
}

/**
 * Archiva el documento en el expediente. Idempotente.
 *
 * Devuelve `true` si lo archiva ahora y `false` si ya estaba archivado en ese mismo expediente.
 * Lanza `DocumentoYaArchivado` si está en otro expediente y `Error("documento_no_encontrado")` si
 * el documento no existe. La fila se bloquea mientras tanto, así que dos llamadas a la vez no lo
 * archivan dos veces.
 */
export async function archivar(
  pool: pg.Pool,
  documentoId: string,
  expedienteId: string,
  tipo: string,
  archivadoPor: string,
): Promise<boolean> {
  const identificador = uuidValido(documentoId);
  if (identificador === null) throw new Error("documento_no_encontrado");
  const conexion = await pool.connect();
  try {
    await conexion.query("BEGIN");
    const { rows } = await conexion.query<{ expediente_id: string | null }>(
      "SELECT expediente_id FROM gestor.documentos WHERE id = $1 FOR UPDATE",
      [identificador],
    );
    const fila = rows[0];
    if (fila === undefined) throw new Error("documento_no_encontrado");
    if (fila.expediente_id !== null) {
      if (fila.expediente_id === expedienteId) {
        await conexion.query("COMMIT");
        return false;
      }
      throw new DocumentoYaArchivado();
    }
    await conexion.query(
      `UPDATE gestor.documentos
       SET estado = 'archivado', expediente_id = $1, tipo_documento = $2,
           archivado_por = $3, archivado_en = now()
       WHERE id = $4`,
      [expedienteId, tipo, archivadoPor, identificador],
    );
    await conexion.query("COMMIT");
    return true;
  } catch (error) {
    await conexion.query("ROLLBACK").catch(() => undefined);
    throw error;
  } finally {
    conexion.release();
  }
}

/** Crea el expediente con el embedding de su resumen, o lo actualiza si ya existe. */
export async function insertarExpediente(
  pool: pg.Pool,
  expediente: ExpedienteNuevo,
  embedding: readonly number[],
): Promise<void> {
  const datos = expediente as unknown as Record<string, unknown>;
  const faltan = CAMPOS_EXPEDIENTE.filter((campo) => !(campo in datos));
  if (faltan.length > 0) throw new Error(`Faltan campos del expediente: ${faltan.join(", ")}`);
  if (!Array.isArray(expediente.partes)) throw new Error("Las partes del expediente deben ser una lista");
  await pool.query(
    `INSERT INTO gestor.expedientes
         (id, numero_procedimiento, titulo, partes, grupo, resumen, resumen_embedding)
     VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7::vector)
     ON CONFLICT (id) DO UPDATE SET
         numero_procedimiento = EXCLUDED.numero_procedimiento,
         titulo = EXCLUDED.titulo,
         partes = EXCLUDED.partes,
         grupo = EXCLUDED.grupo,
         resumen = EXCLUDED.resumen,
         resumen_embedding = EXCLUDED.resumen_embedding`,
    [
      expediente.id,
      expediente.numero_procedimiento,
      expediente.titulo,
      JSON.stringify(expediente.partes),
      expediente.grupo,
      expediente.resumen,
      literalVector(embedding),
    ],
  );
}

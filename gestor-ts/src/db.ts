import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import pg from "pg";
import pgvector from "pgvector/pg";

/** Clave del cerrojo consultivo con el que se prepara la base al arrancar (la misma que en Python). */
export const CLAVE_CERROJO_ARRANQUE = 73_102_026;
export const PLAZO_CERROJO_MS = 60_000;
export const PAUSA_CERROJO_MS = 200;

const ESQUEMA_POR_DEFECTO = fileURLToPath(new URL("../../backend/sql/001_esquema.sql", import.meta.url));

/** Registra el tipo `vector` de pgvector. Si la extensión aún no existe, se deja para después del esquema. */
async function registrarVector(cliente: pg.ClientBase): Promise<void> {
  try {
    await pgvector.registerTypes(cliente);
  } catch (error) {
    if (!(error instanceof Error) || !error.message.includes("vector type not found")) throw error;
  }
}

/** Cliente de `pg` que registra el tipo `vector` en cada conexión nueva, antes de darla al pool. */
class ClienteConVector extends pg.Client {
  override connect(): Promise<this>;
  override connect(callback: (err: Error) => void): void;
  override connect(callback: (err: null, cliente: this) => void): void;
  override connect(callback?: ((err: Error) => void) | ((err: null, cliente: this) => void)): Promise<this> | void {
    if (callback === undefined) {
      return super.connect().then(() => registrarVector(this)).then(() => this);
    }
    const terminar = callback as (err: Error | null, cliente?: this) => void;
    super.connect((errorConexion: Error | null) => {
      if (errorConexion) return terminar(errorConexion);
      registrarVector(this).then(
        () => terminar(null, this),
        (errorRegistro: unknown) => terminar(errorRegistro instanceof Error ? errorRegistro : new Error(String(errorRegistro))),
      );
    });
  }
}

export function crearPool(url: string): pg.Pool {
  const pool = new pg.Pool({ connectionString: url, Client: ClienteConVector });
  // Una conexión ociosa cortada por Postgres emite `error`: sin escuchador tumbaría el proceso.
  pool.on("error", (error) => {
    console.error("Error en una conexión ociosa del pool:", error.message);
  });
  return pool;
}

/**
 * Serializa entre procesos la preparación de la base (API, worker y gestor arrancan a la vez).
 *
 * Se espera con `pg_try_advisory_lock` y pausas, nunca con `pg_advisory_lock`: una sentencia
 * bloqueada esperando el cerrojo mantiene abierta su instantánea y reabriría el interbloqueo con el
 * `CREATE INDEX CONCURRENTLY` del checkpointer. El cerrojo vive en una conexión propia, fuera del pool.
 */
export async function conCerrojoDeArranque<T>(
  url: string,
  fn: () => Promise<T>,
  plazoMs: number = PLAZO_CERROJO_MS,
): Promise<T> {
  const cliente = new pg.Client({ connectionString: url });
  cliente.on("error", (error) => {
    console.error("Error en la conexión del cerrojo de arranque:", error.message);
  });
  await cliente.connect();
  try {
    const limite = Date.now() + plazoMs;
    while (!(await tomarCerrojo(cliente))) {
      if (Date.now() >= limite) {
        throw new Error(
          `Otro proceso tiene el cerrojo de arranque de la base desde hace más de ${plazoMs / 1000} s`,
        );
      }
      await new Promise((resolver) => setTimeout(resolver, PAUSA_CERROJO_MS));
    }
    try {
      return await fn();
    } finally {
      // Si el unlock falla no debe tapar el error de `fn`: al cerrar el cliente el cerrojo se libera igual.
      await cliente.query("SELECT pg_advisory_unlock($1)", [CLAVE_CERROJO_ARRANQUE]).catch(() => undefined);
    }
  } finally {
    await cliente.end();
  }
}

async function tomarCerrojo(cliente: pg.Client): Promise<boolean> {
  const { rows } = await cliente.query<{ conseguido: boolean }>("SELECT pg_try_advisory_lock($1) AS conseguido", [
    CLAVE_CERROJO_ARRANQUE,
  ]);
  return rows[0]?.conseguido === true;
}

/** Ejecuta el esquema (idempotente) de la ruta de `ESQUEMA_SQL`, o de `backend/sql/001_esquema.sql`. */
export async function aplicarEsquema(pool: pg.Pool): Promise<void> {
  const sql = await readFile(process.env.ESQUEMA_SQL ?? ESQUEMA_POR_DEFECTO, "utf-8");
  const cliente = await pool.connect();
  try {
    await cliente.query(sql);
    // En una base nueva la extensión se acaba de crear: ahora ya se puede registrar el tipo.
    await registrarVector(cliente);
  } finally {
    cliente.release();
  }
}

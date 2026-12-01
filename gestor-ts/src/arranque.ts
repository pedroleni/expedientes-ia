/**
 * Arranque del gestor: lee la configuración, aplica el esquema bajo el cerrojo de arranque y
 * escucha en `PUERTO` (8001 por defecto). Lo comparten `servidor.ts` y `servidor-pruebas.ts`.
 */

import { crearApp, type Dependencias } from "./app.js";
import { comprobarConfigAzure, leerAjustes } from "./config.js";
import { aplicarEsquema, conCerrojoDeArranque, crearPool } from "./db.js";

const PUERTO_POR_DEFECTO = 8001;

/** Lo que se puede sustituir en el arranque: el validador de tokens y el embebedor. */
export type Sustitutos = Pick<Dependencias, "validador" | "embeber">;

async function arrancar(sustitutos: Sustitutos): Promise<void> {
  const ajustes = leerAjustes();
  comprobarConfigAzure(ajustes);
  const pool = crearPool(ajustes.databaseUrl);
  await conCerrojoDeArranque(ajustes.databaseUrl, () => aplicarEsquema(pool));

  const puerto = Number(process.env.PUERTO ?? PUERTO_POR_DEFECTO);
  const servidor = crearApp({ ajustes, pool, ...sustitutos }).listen(puerto, (error?: Error) => {
    if (error) {
      console.error("No se ha podido escuchar en el puerto", puerto, error.message);
      process.exit(1);
    }
    console.log(`Gestor documental escuchando en el puerto ${puerto}`);
  });

  const parar = (): void => {
    servidor.close(() => {
      void pool.end().then(() => process.exit(0));
    });
  };
  process.on("SIGTERM", parar);
  process.on("SIGINT", parar);
}

/** Arranca el gestor y, si algo falla antes de escuchar, sale con 1 y solo el mensaje del error. */
export function arrancarGestor(sustitutos: Sustitutos = {}): void {
  arrancar(sustitutos).catch((error: unknown) => {
    console.error("No se ha podido arrancar el gestor:", error instanceof Error ? error.message : error);
    process.exit(1);
  });
}

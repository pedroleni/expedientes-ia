import { crearApp } from "./app.js";
import { comprobarConfigAzure, leerAjustes } from "./config.js";
import { aplicarEsquema, conCerrojoDeArranque, crearPool } from "./db.js";

const PUERTO_POR_DEFECTO = 8001;

async function main(): Promise<void> {
  const ajustes = leerAjustes();
  comprobarConfigAzure(ajustes);
  const pool = crearPool(ajustes.databaseUrl);
  await conCerrojoDeArranque(ajustes.databaseUrl, () => aplicarEsquema(pool));

  const puerto = Number(process.env.PUERTO ?? PUERTO_POR_DEFECTO);
  const servidor = crearApp({ ajustes, pool }).listen(puerto, (error?: Error) => {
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

main().catch((error: unknown) => {
  console.error("No se ha podido arrancar el gestor:", error instanceof Error ? error.message : error);
  process.exit(1);
});

/**
 * Comprobación SOLO PARA PRUEBAS: lo que vacía tablas o acepta tokens falsos solo trabaja contra una
 * base de test. La usan `servidor-pruebas.ts` y `pruebas/apoyo-db.ts`. No se compila a `dist/`
 * (está excluida en `tsconfig.json`), así que no llega a la imagen de Docker.
 */

/** Lanza si el nombre de la base de `databaseUrl` no contiene «test». */
export function comprobarBaseDeTest(databaseUrl: string): void {
  let base: string;
  try {
    base = new URL(databaseUrl).pathname.slice(1);
  } catch {
    // Sin la URL en el mensaje: lleva la contraseña.
    throw new Error("La URL de la base no es una URL válida");
  }
  if (!base.includes("test")) {
    throw new Error("solo se trabaja contra una base de test (su nombre tiene que contener «test»)");
  }
}

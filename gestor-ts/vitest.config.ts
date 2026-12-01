import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["src/**/*.test.ts"],
    // Las pruebas comparten una única base de datos: los ficheros se ejecutan uno tras otro.
    fileParallelism: false,
    testTimeout: 15000,
  },
});

import { QueryClient } from "@tanstack/react-query";
import { ErrorApi } from "./cliente";

const MAX_REINTENTOS = 2;

function esErrorDelCliente(error: Error): boolean {
  return error instanceof ErrorApi && error.estado >= 400 && error.estado < 500;
}

/** Reintenta los fallos de red y los 5xx; un 4xx no se arregla repitiendo la misma petición. */
export function reintentar(intentos: number, error: Error): boolean {
  return !esErrorDelCliente(error) && intentos < MAX_REINTENTOS;
}

export function crearClienteConsultas(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: reintentar } } });
}

#!/usr/bin/env bash
# Puerta automática de clean code: lint, formato, tipos y tests de backend y frontend.
# El gestor en TypeScript tiene su propia puerta en su repositorio (expedientes-gestor-ts).
# Uso: bash scripts/clean_code.sh   (DATABASE_URL_TEST opcional para el pytest del backend)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fallos=()
resumen=()

paso() {
  local nombre="$1" carpeta="$2"
  shift 2
  echo
  echo "==> ${nombre}"
  if (cd "${RAIZ}/${carpeta}" && "$@"); then
    resumen+=("OK     ${nombre}")
  else
    resumen+=("FALLA  ${nombre}")
    fallos+=("${nombre}")
  fi
}

# El pytest del backend necesita Postgres.
if ! docker compose -f "${RAIZ}/docker-compose.yml" up -d --wait postgres; then
  echo "Aviso: no se pudo levantar Postgres; el pytest puede fallar."
fi

paso "backend: ruff check" backend uv run ruff check
paso "backend: ruff format --check" backend uv run ruff format --check
paso "backend: pytest" backend uv run pytest -q
paso "frontend: tsc --noEmit" frontend npx tsc --noEmit
paso "frontend: eslint" frontend npx eslint .
paso "frontend: vitest" frontend npx vitest run

echo
echo "==== Resumen de la puerta ===="
printf '%s\n' "${resumen[@]}"

if ((${#fallos[@]} > 0)); then
  echo "Puerta en rojo (${#fallos[@]} paso(s) fallan)."
  exit 1
fi
echo "Puerta en verde."

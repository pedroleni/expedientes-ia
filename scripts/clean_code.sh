#!/usr/bin/env bash
# Puerta automática de clean code: lint, formato, tipos y tests de backend, frontend y gestor TS.
# Uso: bash scripts/clean_code.sh   (DATABASE_URL_TEST opcional para el pytest del backend y
# DATABASE_URL_TEST_TS opcional para el vitest del gestor TS)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# El gestor TS usa su propia base de test, para no pisarse con la del backend.
URL_TEST_TS="${DATABASE_URL_TEST_TS:-postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts}"
# El nombre de la base es lo que va tras la última barra, sin parámetros.
BASE_TEST_TS="${URL_TEST_TS##*/}"
BASE_TEST_TS="${BASE_TEST_TS%%\?*}"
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

# El pytest del backend y el vitest del gestor TS necesitan Postgres.
if docker compose -f "${RAIZ}/docker-compose.yml" up -d --wait postgres; then
  bash "${RAIZ}/scripts/base-test-ts.sh" "${BASE_TEST_TS}" || echo "Aviso: no se pudo crear la base de test del gestor TS."
else
  echo "Aviso: no se pudo levantar Postgres; el pytest y el vitest del gestor TS pueden fallar."
fi

paso "backend: ruff check" backend uv run ruff check
paso "backend: ruff format --check" backend uv run ruff format --check
paso "backend: pytest" backend uv run pytest -q
paso "frontend: tsc --noEmit" frontend npx tsc --noEmit
paso "frontend: eslint" frontend npx eslint .
paso "frontend: vitest" frontend npx vitest run
paso "gestor-ts: tsc --noEmit" gestor-ts npm run typecheck
paso "gestor-ts: eslint" gestor-ts npm run lint
paso "gestor-ts: vitest" gestor-ts env DATABASE_URL_TEST="${URL_TEST_TS}" npx vitest run

echo
echo "==== Resumen de la puerta ===="
printf '%s\n' "${resumen[@]}"

if ((${#fallos[@]} > 0)); then
  echo "Puerta en rojo (${#fallos[@]} paso(s) fallan)."
  exit 1
fi
echo "Puerta en verde."

#!/usr/bin/env bash
# Crea en el Postgres de Docker la base de test del gestor TS (expedientes_test_ts) si no existe.
# `backend/sql/init` solo crea expedientes_test y solo al estrenar el volumen, así que en un volumen
# que ya existía esta base falta. Nunca toca la base de la demo.
# Uso: bash scripts/base-test-ts.sh   (con el Postgres de docker-compose.yml en marcha)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="expedientes_test_ts"
compose=(docker compose -f "${RAIZ}/docker-compose.yml")

existe="$("${compose[@]}" exec -T postgres psql -U expedientes -d postgres -tAc \
  "SELECT 1 FROM pg_database WHERE datname = '${BASE}'")"
if [[ "${existe}" != "1" ]]; then
  "${compose[@]}" exec -T postgres createdb -U expedientes "${BASE}"
  echo "Base ${BASE} creada."
fi

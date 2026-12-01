#!/usr/bin/env bash
# Crea en el Postgres de Docker la base de test de la prueba de interoperabilidad con el gestor TS
# (`make tests-ts`) si no existe (por defecto, expedientes_test_ts).
# `backend/sql/init` solo crea expedientes_test y solo al estrenar el volumen, así que en un volumen
# que ya existía esta base falta. Nunca toca la base de la demo.
# Uso: bash scripts/base-test-ts.sh [base]   (con el Postgres de docker-compose.yml en marcha)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="${1:-expedientes_test_ts}"
# El nombre va dentro del SQL: solo se admiten letras minúsculas, cifras y guiones bajos.
if [[ ! "${BASE}" =~ ^[a-z0-9_]+$ ]]; then
  echo "Nombre de base no válido: ${BASE}" >&2
  exit 1
fi
compose=(docker compose -f "${RAIZ}/docker-compose.yml")

existe="$("${compose[@]}" exec -T postgres psql -U expedientes -d postgres -tAc \
  "SELECT 1 FROM pg_database WHERE datname = '${BASE}'")"
if [[ "${existe}" != "1" ]]; then
  "${compose[@]}" exec -T postgres createdb -U expedientes "${BASE}"
  echo "Base ${BASE} creada."
fi

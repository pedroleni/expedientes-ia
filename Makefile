.PHONY: arrancar parar tests datos evals entra entra-borrar calidad

arrancar:
	docker compose up -d --build

parar:
	docker compose down

tests:
	docker compose up -d postgres
	cd backend && uv run pytest -q
	cd frontend && npm test -- --run

datos:
	cd backend && uv run python -m datos.generar --cargar

evals:
	cd backend && uv run python evaluar.py

entra:
	bash scripts/entra-crear.sh

entra-borrar:
	bash scripts/entra-borrar.sh

calidad:
	bash scripts/clean_code.sh

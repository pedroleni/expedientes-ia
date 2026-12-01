.PHONY: arrancar parar tests datos evals entra entra-borrar calidad

arrancar:
	docker compose up -d --build

parar:
	docker compose down

tests:
	docker compose up -d postgres
	cd backend && uv run pytest -q
	cd frontend && npm test -- --run

# Carga los expedientes de demo desde el host en el Postgres de Docker, con Ollama del host.
datos:
	cd backend && DATABASE_URL=postgresql://expedientes:expedientes@localhost:5433/expedientes \
		OLLAMA_URL=http://localhost:11434 uv run python -m datos.generar --cargar

# Evalúa el agente con Ollama del host sobre una base aparte, para no ensuciar la de la demo.
EVAL_ENTORNO = DATABASE_URL=postgresql://expedientes:expedientes@localhost:5433/expedientes_eval \
	OLLAMA_URL=http://localhost:11434 PROVEEDOR_IA=ollama \
	GRUPO_MERCANTIL_ID=grupo-mercantil-eval GRUPO_LABORAL_ID=grupo-laboral-eval

evals:
	cd backend && $(EVAL_ENTORNO) uv run python -m datos.generar --cargar --subir-como-sistema
	cd backend && $(EVAL_ENTORNO) uv run python evaluar.py

entra:
	bash scripts/entra-crear.sh

entra-borrar:
	bash scripts/entra-borrar.sh

calidad:
	bash scripts/clean_code.sh

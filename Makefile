.PHONY: arrancar arrancar-ts parar tests tests-ts datos evals evals-juez revisar-calibracion entra entra-borrar calidad

arrancar:
	docker compose up -d --build

# La misma pila con el gestor en TypeScript en lugar del de Python. El gestor TS es otro repositorio,
# expedientes-gestor-ts, en la carpeta hermana de esta. Se para con `make parar`.
arrancar-ts:
	docker compose -f docker-compose.yml -f docker-compose.ts.yml up -d --build

parar:
	docker compose down

tests:
	docker compose up -d postgres
	cd backend && uv run pytest -q
	cd frontend && npm test -- --run

# La prueba de interoperabilidad: el cliente MCP de Python contra el servidor de pruebas del gestor TS
# (repositorio hermano), en su propia base de test. Los tests propios del gestor TS van en su repositorio.
GESTOR_TS = ../expedientes-gestor-ts
URL_TEST_TS = postgresql://expedientes:expedientes@localhost:5433/expedientes_test_ts

tests-ts:
	docker compose up -d --wait postgres
	bash scripts/base-test-ts.sh
	test -d $(GESTOR_TS)/node_modules || (cd $(GESTOR_TS) && npm ci)
	cd backend && DATABASE_URL_TEST=$(URL_TEST_TS) uv run python pruebas_interop/interop_gestor_ts.py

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

# Como `evals`, pero con un LLM como juez (MODELO_JUEZ, por defecto gemma3:12b en el mismo Ollama).
# La puerta decide el código de salida; hasta que alguien revise las etiquetas el juez solo informa.
evals-juez:
	cd backend && $(EVAL_ENTORNO) uv run python -m datos.generar --cargar --subir-como-sistema
	cd backend && $(EVAL_ENTORNO) uv run python evaluar.py --juez

# Enseña una a una las etiquetas de calibración del juez para aceptarlas (s) o corregirlas (n).
revisar-calibracion:
	cd backend && uv run python revisar_calibracion.py

entra:
	bash scripts/entra-crear.sh

entra-borrar:
	bash scripts/entra-borrar.sh

calidad:
	bash scripts/clean_code.sh

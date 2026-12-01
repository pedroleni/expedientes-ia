-- Esquema de la aplicación y del gestor documental simulado.
-- Idempotente: se puede ejecutar en cada arranque.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS gestor;
CREATE SCHEMA IF NOT EXISTS app;

-- Gestor documental -----------------------------------------------------------

CREATE TABLE IF NOT EXISTS gestor.expedientes (
    id                    text PRIMARY KEY,
    numero_procedimiento  text UNIQUE NOT NULL,
    titulo                text NOT NULL,
    partes                jsonb NOT NULL,
    grupo                 text NOT NULL,
    resumen               text NOT NULL,
    resumen_embedding     vector(768)
);

CREATE INDEX IF NOT EXISTS expedientes_embedding_hnsw
    ON gestor.expedientes USING hnsw (resumen_embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS gestor.documentos (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nombre_archivo         text NOT NULL,
    pdf                    bytea NOT NULL,
    texto                  text NOT NULL,
    numeros_procedimiento  text[] NOT NULL DEFAULT '{}',
    nifs                   text[] NOT NULL DEFAULT '{}',
    grupos_permitidos      text[] NOT NULL,
    subido_por             text NOT NULL,
    estado                 text NOT NULL DEFAULT 'bandeja',
    expediente_id          text REFERENCES gestor.expedientes(id),
    tipo_documento         text,
    archivado_por          text,
    archivado_en           timestamptz,
    creado                 timestamptz NOT NULL DEFAULT now()
);

-- Aplicación ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS app.trabajos (
    id            bigserial PRIMARY KEY,
    documento_id  uuid NOT NULL,
    estado        text NOT NULL DEFAULT 'pendiente',
    intentos      int NOT NULL DEFAULT 0,
    error         text,
    creado        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.hilos (
    documento_id          uuid PRIMARY KEY,
    nombre_archivo        text,
    subido_por            text,
    estado                text NOT NULL,
    expediente_propuesto  text,
    candidatos            jsonb NOT NULL DEFAULT '[]',
    grupos_decision       text[] NOT NULL DEFAULT '{}',
    actualizado           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.auditoria (
    id            bigserial PRIMARY KEY,
    documento_id  uuid NOT NULL,
    paso          text NOT NULL,
    actor         text NOT NULL,
    detalle       jsonb NOT NULL DEFAULT '{}',
    cuando        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS auditoria_documento ON app.auditoria (documento_id, id);

-- La auditoría solo admite inserciones.
CREATE OR REPLACE FUNCTION app.auditoria_inmutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'La auditoría no se puede modificar ni borrar';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS auditoria_sin_cambios ON app.auditoria;
CREATE TRIGGER auditoria_sin_cambios
    BEFORE UPDATE OR DELETE ON app.auditoria
    FOR EACH ROW EXECUTE FUNCTION app.auditoria_inmutable();

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ErrorApi, pedir } from "../api/cliente";
import { esquemaDocumento, MOTIVOS, type Decision, type Documento } from "../api/esquemas";
import { TextoResaltado } from "./TextoResaltado";

export function TarjetaAprobacion({ documento }: { documento: Documento }) {
  const qc = useQueryClient();
  const [expedienteId, setExpedienteId] = useState("");
  const [comentario, setComentario] = useState("");
  const [aviso, setAviso] = useState<string | null>(null);

  const decidir = useMutation({
    mutationFn: (d: Decision) =>
      pedir("/hilos/" + documento.documento_id + "/decision", esquemaDocumento, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(d),
      }),
    onSuccess: (nuevo) => {
      qc.setQueryData(["documento", documento.documento_id], nuevo);
      void qc.invalidateQueries({ queryKey: ["pendientes"] });
    },
    onError: (e) => {
      if (e instanceof ErrorApi && e.estado === 409) {
        void qc.invalidateQueries({ queryKey: ["documento", documento.documento_id] });
        void qc.invalidateQueries({ queryKey: ["pendientes"] });
      }
    },
  });

  const propuesta = documento.propuesta;
  const propuestoId = propuesta?.expediente_id ?? null;
  const candidato = documento.candidatos.find((c) => c.id === propuestoId);
  const motivos = documento.validacion?.motivos ?? [];

  function enviar(d: Decision) {
    setAviso(null);
    decidir.mutate(d);
  }

  function corregir() {
    if (!expedienteId) {
      setAviso("Elige un expediente para corregir la propuesta.");
      return;
    }
    enviar({ accion: "corregir", expediente_id: expedienteId });
  }

  function rechazar() {
    const c = comentario.trim();
    if (!c) {
      setAviso("Escribe un comentario para rechazar el documento.");
      return;
    }
    enviar({ accion: "rechazar", comentario: c });
  }

  return (
    <section className="tarjeta" aria-label="Propuesta del agente">
      <h2>Propuesta del agente</h2>
      {propuesta && (
        <dl className="propuesta">
          <dt>Expediente propuesto</dt>
          <dd>
            {propuestoId ? (
              <>
                {candidato ? candidato.numero_procedimiento + " · " + candidato.titulo : propuestoId}
                <span className="id"> ({propuestoId})</span>
              </>
            ) : (
              "Ninguno"
            )}
          </dd>
          <dt>Tipo de documento</dt>
          <dd>{propuesta.tipo_documento ?? "Sin determinar"}</dd>
          <dt>Confianza</dt>
          <dd>{Math.round(propuesta.confianza * 100)} %</dd>
          <dt>Motivo</dt>
          <dd>{propuesta.motivo}</dd>
        </dl>
      )}

      {motivos.length > 0 && (
        <div className="validacion">
          <h3>Avisos de validación</h3>
          <ul>
            {motivos.map((m) => (
              <li key={m}>{MOTIVOS[m] ?? m}</li>
            ))}
          </ul>
        </div>
      )}

      {documento.texto !== null && (
        <div>
          <h3>Texto del documento</h3>
          <TextoResaltado texto={documento.texto} citas={propuesta?.citas ?? []} />
        </div>
      )}

      <div className="acciones">
        <div className="accion">
          <button type="button" className="primario" disabled={decidir.isPending} onClick={() => enviar({ accion: "aprobar" })}>
            Aprobar
          </button>
        </div>

        <div className="accion">
          <label htmlFor="corregir-expediente">Expediente correcto</label>
          <select id="corregir-expediente" value={expedienteId} onChange={(e) => setExpedienteId(e.target.value)}>
            <option value="">Elige un expediente…</option>
            {documento.candidatos.map((c) => (
              <option key={c.id} value={c.id}>
                {c.numero_procedimiento} · {c.titulo} ({c.id})
              </option>
            ))}
          </select>
          <button type="button" disabled={decidir.isPending} onClick={corregir}>
            Corregir
          </button>
        </div>

        <div className="accion">
          <label htmlFor="rechazar-comentario">Comentario del rechazo</label>
          <textarea
            id="rechazar-comentario"
            rows={2}
            maxLength={500}
            value={comentario}
            onChange={(e) => setComentario(e.target.value)}
          />
          <button type="button" className="peligro" disabled={decidir.isPending} onClick={rechazar}>
            Rechazar
          </button>
        </div>
      </div>

      {aviso && (
        <p role="alert" className="error">
          {aviso}
        </p>
      )}
      {decidir.isError && (
        <p role="alert" className="error">
          {decidir.error.message}
        </p>
      )}
    </section>
  );
}

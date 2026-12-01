import type { Evento } from "../api/esquemas";

const ETIQUETAS: Record<Evento["paso"], string> = {
  subido: "Documento subido",
  leido: "Texto leído",
  candidatos_buscados: "Expedientes candidatos buscados",
  propuesta: "Propuesta del agente",
  validado: "Propuesta validada",
  esperando_revision: "Pendiente de revisión",
  decision: "Decisión del abogado",
  archivado: "Archivado en el expediente",
  rechazado: "Rechazado",
  error: "Error en el proceso",
};

export function LineaTiempo({ eventos }: { eventos: Evento[] }) {
  return (
    <ol className="linea-tiempo">
      {eventos.map((e, i) => (
        <li key={i} className={"paso paso-" + e.paso}>
          <span className="paso-titulo">{ETIQUETAS[e.paso]}</span>
          <span className="paso-meta">
            {e.actor === "agente" ? "Agente" : "Usuario"} · {new Date(e.cuando).toLocaleString("es-ES")}
          </span>
        </li>
      ))}
    </ol>
  );
}

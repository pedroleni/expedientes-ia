import { useQuery } from "@tanstack/react-query";
import { pedir } from "../api/cliente";
import { esquemaDocumento } from "../api/esquemas";
import { LineaTiempo } from "../componentes/LineaTiempo";
import { TarjetaAprobacion } from "../componentes/TarjetaAprobacion";

const ESTADOS_TEXTO = {
  procesando: "Procesando",
  pendiente_revision: "Pendiente de revisión",
  archivado: "Archivado",
  rechazado: "Rechazado",
  error: "Error",
} as const;

export function Documento({ id }: { id: string }) {
  const q = useQuery({
    queryKey: ["documento", id],
    queryFn: () => pedir("/documentos/" + id, esquemaDocumento),
    refetchInterval: (consulta) => (consulta.state.data?.estado === "procesando" ? 2000 : false),
  });

  if (q.isPending) return <p>Cargando…</p>;
  if (q.isError)
    return (
      <p role="alert" className="error">
        {q.error.message}
      </p>
    );
  const d = q.data;

  return (
    <section>
      <h1>{d.nombre_archivo}</h1>
      <p>
        <span className={"estado estado-" + d.estado}>{ESTADOS_TEXTO[d.estado]}</span>
      </p>
      <h2>Historial</h2>
      <LineaTiempo eventos={d.linea_tiempo} />
      {d.estado === "pendiente_revision" && d.puede_decidir && <TarjetaAprobacion documento={d} />}
      {d.estado === "pendiente_revision" && !d.puede_decidir && (
        <p className="ayuda">Este documento espera la revisión de un abogado con acceso a los expedientes candidatos.</p>
      )}
    </section>
  );
}

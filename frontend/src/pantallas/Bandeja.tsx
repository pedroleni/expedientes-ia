import { useQuery } from "@tanstack/react-query";
import { pedir } from "../api/cliente";
import { esquemaPendientes } from "../api/esquemas";

export function Bandeja({ abrir }: { abrir: (id: string) => void }) {
  const q = useQuery({
    queryKey: ["pendientes"],
    queryFn: () => pedir("/pendientes", esquemaPendientes),
    refetchInterval: 5000,
  });

  return (
    <section>
      <h1>Bandeja de revisión</h1>
      {q.isPending && <p>Cargando…</p>}
      {q.isError && (
        <p role="alert" className="error">
          {q.error.message}
        </p>
      )}
      {q.data && q.data.length === 0 && <p className="ayuda">No hay documentos pendientes de revisión.</p>}
      {q.data && q.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Documento</th>
              <th>Expediente propuesto</th>
              <th>Actualizado</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {q.data.map((p) => (
              <tr key={p.documento_id}>
                <td>{p.nombre_archivo}</td>
                <td>{p.expediente_propuesto ?? "Ninguno"}</td>
                <td>{new Date(p.actualizado).toLocaleString("es-ES")}</td>
                <td>
                  <button type="button" onClick={() => abrir(p.documento_id)}>
                    Revisar
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

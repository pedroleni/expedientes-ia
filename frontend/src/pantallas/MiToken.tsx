import { useQuery } from "@tanstack/react-query";
import { pedir } from "../api/cliente";
import { esquemaYo } from "../api/esquemas";

const EXPLICACIONES: { clave: string; texto: string }[] = [
  { clave: "oid", texto: "Identificador único del usuario en Entra ID." },
  { clave: "nombre", texto: "Nombre visible de la cuenta, si el token lo incluye." },
  { clave: "roles", texto: "Roles de aplicación asignados; «Abogado» permite decidir sobre las propuestas." },
  { clave: "grupos", texto: "Grupos de seguridad del usuario; determinan qué expedientes puede ver." },
  { clave: "scopes", texto: "Permisos delegados concedidos a la aplicación web para llamar a la API." },
  { clave: "aud", texto: "Audiencia: la API para la que se emitió el token." },
  { clave: "exp", texto: "Momento en que caduca el token." },
];

export function MiToken() {
  const q = useQuery({ queryKey: ["yo"], queryFn: () => pedir("/yo", esquemaYo) });

  if (q.isPending) return <p>Cargando…</p>;
  if (q.isError)
    return (
      <p role="alert" className="error">
        {q.error.message}
      </p>
    );
  const yo = q.data;
  const valores: Record<string, string> = {
    oid: yo.oid,
    nombre: yo.nombre ?? "(no incluido)",
    roles: yo.roles.join(", ") || "(ninguno)",
    grupos: yo.grupos.join(", ") || "(ninguno)",
    scopes: yo.scopes.join(", ") || "(ninguno)",
    aud: yo.aud,
    exp: new Date(yo.exp * 1000).toLocaleString("es-ES"),
  };

  return (
    <section>
      <h1>Mi token</h1>
      <p className="ayuda">Estas son las claims que la API ha leído de tu token. El token en sí no se muestra.</p>
      <table>
        <thead>
          <tr>
            <th>Claim</th>
            <th>Valor</th>
            <th>Qué significa</th>
          </tr>
        </thead>
        <tbody>
          {EXPLICACIONES.map((e) => (
            <tr key={e.clave}>
              <td>
                <code>{e.clave}</code>
              </td>
              <td className="valor">{valores[e.clave]}</td>
              <td>{e.texto}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

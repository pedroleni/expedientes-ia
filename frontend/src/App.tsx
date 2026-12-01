import { useEffect, useState } from "react";
import { useIsAuthenticated, useMsal } from "@azure/msal-react";
import { ALCANCES_API } from "./auth/msal";
import { Subir } from "./pantallas/Subir";
import { Documento } from "./pantallas/Documento";
import { Bandeja } from "./pantallas/Bandeja";
import { MiToken } from "./pantallas/MiToken";

function rutaActual(): string {
  return location.hash.replace(/^#/, "") || "/";
}

function Entrar() {
  const { instance } = useMsal();
  return (
    <main className="entrada">
      <h1>Expedientes</h1>
      <p>Archivo asistido de documentos jurídicos.</p>
      <button type="button" className="primario" onClick={() => void instance.loginRedirect({ scopes: ALCANCES_API })}>
        Entrar con Microsoft
      </button>
    </main>
  );
}

export function App() {
  const autenticado = useIsAuthenticated();
  const { instance } = useMsal();
  const [ruta, setRuta] = useState(rutaActual);

  useEffect(() => {
    const alCambiar = () => setRuta(rutaActual());
    window.addEventListener("hashchange", alCambiar);
    return () => window.removeEventListener("hashchange", alCambiar);
  }, []);

  if (!autenticado) return <Entrar />;

  const ir = (r: string) => {
    location.hash = r;
  };
  const partes = ruta.split("/");
  let pantalla;
  if (partes[1] === "documento" && partes[2]) pantalla = <Documento id={partes[2]} />;
  else if (partes[1] === "bandeja") pantalla = <Bandeja abrir={(id) => ir("/documento/" + id)} />;
  else if (partes[1] === "token") pantalla = <MiToken />;
  else pantalla = <Subir alSubir={(id) => ir("/documento/" + id)} />;

  return (
    <>
      <header className="cabecera">
        <strong>Expedientes</strong>
        <nav>
          <a href="#/">Subir</a>
          <a href="#/bandeja">Bandeja</a>
          <a href="#/token">Mi token</a>
        </nav>
        <button type="button" onClick={() => void instance.logoutRedirect()}>
          Salir
        </button>
      </header>
      <main className="contenido">{pantalla}</main>
    </>
  );
}

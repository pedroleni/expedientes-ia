import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MsalProvider } from "@azure/msal-react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { iniciarMsal, pca } from "./auth/msal";
import { App } from "./App";
import "./estilos.css";

const clienteConsultas = new QueryClient();

async function arrancar() {
  await iniciarMsal();
  const cuentas = pca.getAllAccounts();
  if (cuentas.length > 0 && !pca.getActiveAccount()) pca.setActiveAccount(cuentas[0]);
  const raiz = document.getElementById("raiz");
  if (!raiz) throw new Error("Falta el elemento raíz");
  createRoot(raiz).render(
    <StrictMode>
      <MsalProvider instance={pca}>
        <QueryClientProvider client={clienteConsultas}>
          <App />
        </QueryClientProvider>
      </MsalProvider>
    </StrictMode>,
  );
}

arrancar().catch(() => {
  const raiz = document.getElementById("raiz");
  if (!raiz) return;
  const aviso = document.createElement("p");
  aviso.setAttribute("role", "alert");
  aviso.className = "error";
  aviso.textContent = "No se ha podido iniciar la sesión con Microsoft. Revisa la configuración y recarga.";
  raiz.replaceChildren(aviso);
});

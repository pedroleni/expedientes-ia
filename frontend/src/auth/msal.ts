import { PublicClientApplication } from "@azure/msal-browser";

export const pca = new PublicClientApplication({
  auth: {
    clientId: import.meta.env.VITE_WEB_CLIENT_ID as string,
    authority: "https://login.microsoftonline.com/" + (import.meta.env.VITE_TENANT_ID as string),
    redirectUri: location.origin,
  },
  cache: { cacheLocation: "sessionStorage" },
});

export const ALCANCES_API = ["api://" + (import.meta.env.VITE_API_CLIENT_ID as string) + "/Expedientes.Usar"];

export async function iniciarMsal(): Promise<void> {
  await pca.initialize();
  await pca.handleRedirectPromise();
}

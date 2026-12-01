/**
 * `POST /bandeja` del gestor. Porta los casos HTTP de `backend/tests/gestor/test_bandeja.py` (cada `it`
 * lleva el nombre del test de Python); la extracción de texto ya está en `dominio/texto.test.ts`.
 */

import { request as peticionHttp } from "node:http";
import type pg from "pg";
import request from "supertest";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { crearApp } from "./app.js";
import { TAMANO_MAXIMO, nombreSeguro } from "./bandeja.js";
import { obtenerDocumento } from "./dominio/repositorio.js";
import { prepararBaseTest } from "../pruebas/apoyo-db.js";
import { AJUSTES, EmbebedorFalso, HOST_GESTOR, TEXTO_DEMANDA, servir, tokenAgente, tokenPersona, validadorDePrueba } from "../pruebas/apoyo-gestor.js";
import {
  CLIENTE_GESTOR,
  GRUPO_LABORAL,
  GRUPO_MERCANTIL,
  OID_ANA,
  claimsEntra,
  crearClaveDePrueba,
  firmarToken,
  type ClaveDePrueba,
} from "../pruebas/claves.js";
import { pdfConTexto, pdfSinTexto } from "../pruebas/pdf.js";
import { vector } from "../pruebas/apoyo-db.js";

let pool: pg.Pool;
let clave: ClaveDePrueba;
let ana: string;

function nuevaApp(poolDeLaApp: pg.Pool = pool) {
  return crearApp({
    ajustes: AJUSTES,
    pool: poolDeLaApp,
    validador: validadorDePrueba(clave),
    embeber: new EmbebedorFalso(vector(1)).embeber,
  });
}

/**
 * Sube el archivo en un multipart escrito a mano: form-data se quedaría solo con el nombre del
 * archivo y así llega la ruta tal cual, como la mandaría un cliente cualquiera.
 */
function subir(token: string | null, contenido: Buffer, nombre = "demanda.pdf", app = nuevaApp()): request.Test {
  const separador = "separador-de-prueba";
  const cuerpo = Buffer.concat([
    Buffer.from(
      `--${separador}\r\n` +
        `Content-Disposition: form-data; name="archivo"; filename="${nombre}"\r\n` +
        "Content-Type: application/pdf\r\n\r\n",
    ),
    contenido,
    Buffer.from(`\r\n--${separador}--\r\n`),
  ]);
  const peticion = request(app)
    .post("/bandeja")
    .set("Host", HOST_GESTOR)
    .set("Content-Type", `multipart/form-data; boundary=${separador}`);
  if (token) peticion.set("Authorization", `Bearer ${token}`);
  return peticion.send(cuerpo);
}

async function documentos(): Promise<{ id: string }[]> {
  const { rows } = await pool.query<{ id: string }>("SELECT id FROM gestor.documentos");
  return rows;
}

/** Petición HTTP en bruto: para mandar cabeceras que supertest siempre rellena. */
function enBruto(
  url: string,
  cabeceras: Record<string, string>,
  cuerpo: string,
): Promise<{ estado: number; cuerpo: string }> {
  return new Promise((resolver, rechazar) => {
    const peticion = peticionHttp(url, { method: "POST", headers: { Host: HOST_GESTOR, ...cabeceras } }, (respuesta) => {
      let texto = "";
      respuesta.on("data", (trozo: Buffer) => (texto += trozo.toString()));
      respuesta.on("end", () => resolver({ estado: respuesta.statusCode ?? 0, cuerpo: texto }));
    });
    peticion.on("error", rechazar);
    // No se termina la petición: el gestor tiene que contestar sin esperar al resto del cuerpo.
    peticion.write(cuerpo);
    if (!("Content-Length" in cabeceras)) peticion.end();
  });
}

beforeAll(async () => {
  pool = await prepararBaseTest();
  clave = await crearClaveDePrueba();
  ana = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL, GRUPO_LABORAL]);
});

afterAll(async () => {
  await pool.end();
});

beforeEach(async () => {
  await pool.query("TRUNCATE gestor.documentos CASCADE");
});

describe("POST /bandeja", () => {
  it("bandeja rechaza no pdf", async () => {
    const respuesta = await subir(ana, Buffer.from("PK\x03\x04 esto es un zip"), "demanda.pdf");

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "El archivo no es un PDF" });
    expect(await documentos()).toEqual([]);
  });

  it("bandeja rechaza un pdf roto", async () => {
    const respuesta = await subir(ana, Buffer.from("%PDF-1.7\nbasura sin estructura"));

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "El archivo no es un PDF" });
    expect(await documentos()).toEqual([]);
  });

  it("bandeja rechaza pdf sin texto", async () => {
    const respuesta = await subir(ana, pdfSinTexto());

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "El PDF no tiene texto" });
    expect(await documentos()).toEqual([]);
  });

  it("bandeja rechaza mas de 10 mb", async () => {
    const contenido = Buffer.concat([Buffer.from("%PDF-1.7\n"), Buffer.alloc(TAMANO_MAXIMO, "0")]);

    const respuesta = await subir(ana, contenido);

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "El archivo supera el máximo de 10 MB" });
    expect(await documentos()).toEqual([]);
  });

  it("bandeja guarda grupos del token", async () => {
    const respuesta = await subir(ana, pdfConTexto(TEXTO_DEMANDA), "../../demanda-nordelia.pdf");

    expect(respuesta.status).toBe(201);
    expect(Object.keys(respuesta.body as object)).toEqual(["documento_id"]);
    const documento = await obtenerDocumento(pool, (respuesta.body as { documento_id: string }).documento_id);
    expect(documento).not.toBeNull();
    expect([...documento!.grupos_permitidos].sort()).toEqual([GRUPO_MERCANTIL, GRUPO_LABORAL].sort());
    expect(documento!.subido_por).toBe(OID_ANA);
    expect(documento!.nombre_archivo).toBe("demanda-nordelia.pdf");
    expect(documento!.numeros_procedimiento).toEqual(["214/2026"]);
    expect(documento!.nifs).toEqual(["B12345674"]);
    expect(documento!.estado).toBe("bandeja");
  });

  it("el nombre llega en UTF-8 y se limpia como en Python", async () => {
    // Python se queda con «demanda-ñ»; quedarse solo con lo que hay tras la última barra daría «».
    const respuesta = await subir(ana, pdfConTexto(TEXTO_DEMANDA), "carpeta/demanda-ñ/");

    expect(respuesta.status).toBe(201);
    const documento = await obtenerDocumento(pool, (respuesta.body as { documento_id: string }).documento_id);
    expect(documento!.nombre_archivo).toBe("demanda-ñ");
  });

  it("los grupos y el oid salen del token aunque el formulario traiga otros", async () => {
    const respuesta = await request(nuevaApp())
      .post("/bandeja")
      .set("Host", HOST_GESTOR)
      .set("Authorization", `Bearer ${ana}`)
      .field("grupos_permitidos", "grupo-del-atacante")
      .field("subido_por", "otra-persona")
      .attach("archivo", pdfConTexto(TEXTO_DEMANDA), { filename: "demanda.pdf", contentType: "application/pdf" });

    expect(respuesta.status).toBe(201);
    const documento = await obtenerDocumento(pool, (respuesta.body as { documento_id: string }).documento_id);
    expect([...documento!.grupos_permitidos].sort()).toEqual([GRUPO_MERCANTIL, GRUPO_LABORAL].sort());
    expect(documento!.subido_por).toBe(OID_ANA);
  });

  it("bandeja sin token 401", async () => {
    const respuesta = await subir(null, pdfConTexto(TEXTO_DEMANDA));

    expect(respuesta.status).toBe(401);
    expect(respuesta.body).toEqual({ detail: "Falta el token de acceso" });
    expect(respuesta.headers["www-authenticate"]).toBe("Bearer");
    expect(await documentos()).toEqual([]);
  });

  it("bandeja con un token no válido 401", async () => {
    const otraAudiencia = await tokenPersona(clave, OID_ANA, [GRUPO_MERCANTIL], { aud: "api://otra-cosa" });

    const respuesta = await subir(otraAudiencia, pdfConTexto(TEXTO_DEMANDA));

    expect(respuesta.status).toBe(401);
    expect(respuesta.body).toEqual({ detail: "Token de acceso no válido" });
    expect(respuesta.headers["www-authenticate"]).toBe('Bearer error="invalid_token"');
    expect(respuesta.text).not.toContain(otraAudiencia);
    expect(await documentos()).toEqual([]);
  });

  it("bandeja no admite token de aplicacion", async () => {
    const respuesta = await subir(await tokenAgente(clave), pdfConTexto(TEXTO_DEMANDA));

    expect(respuesta.status).toBe(403);
    expect(respuesta.body).toEqual({ detail: "Falta el ámbito Documentos.Gestionar" });
    expect(respuesta.headers["www-authenticate"]).toBe('Bearer error="insufficient_scope", scope="Documentos.Gestionar"');
    expect(await documentos()).toEqual([]);
  });

  it("bandeja no admite un token delegado sin el ámbito del gestor", async () => {
    const token = await firmarToken(
      clave,
      claimsEntra({ audiencia: CLIENTE_GESTOR, scp: "Expedientes.Usar", grupos: [GRUPO_MERCANTIL] }),
    );

    const respuesta = await subir(token, pdfConTexto(TEXTO_DEMANDA));

    expect(respuesta.status).toBe(403);
    expect(await documentos()).toEqual([]);
  });

  it("sin Content-Length 411", async () => {
    const servidor = await servir(() => nuevaApp());
    try {
      const respuesta = await enBruto(
        `${servidor.url}/bandeja`,
        { Authorization: `Bearer ${ana}`, "Content-Type": "multipart/form-data; boundary=x", "Transfer-Encoding": "chunked" },
        "--x--\r\n",
      );

      expect(respuesta.estado).toBe(411);
      expect(JSON.parse(respuesta.cuerpo)).toEqual({ detail: "Falta la longitud de la petición" });
    } finally {
      await servidor.cerrar();
    }
  });

  it("corta antes de leer el cuerpo si el Content-Length pasa del máximo", async () => {
    const servidor = await servir(() => nuevaApp());
    try {
      const respuesta = await enBruto(
        `${servidor.url}/bandeja`,
        {
          Authorization: `Bearer ${ana}`,
          "Content-Type": "multipart/form-data; boundary=x",
          "Content-Length": String(TAMANO_MAXIMO + 64 * 1024 + 1),
        },
        "--x\r\n",
      );

      expect(respuesta.estado).toBe(422);
      expect(JSON.parse(respuesta.cuerpo)).toEqual({ detail: "El archivo supera el máximo de 10 MB" });
    } finally {
      await servidor.cerrar();
    }
  });

  it("sin el campo archivo 422", async () => {
    const respuesta = await request(nuevaApp())
      .post("/bandeja")
      .set("Host", HOST_GESTOR)
      .set("Authorization", `Bearer ${ana}`)
      .attach("otro", pdfConTexto(TEXTO_DEMANDA), { filename: "demanda.pdf", contentType: "application/pdf" });

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "Falta el archivo" });
    expect(await documentos()).toEqual([]);
  });

  it("con el archivo como texto y no como fichero 422", async () => {
    const respuesta = await request(nuevaApp())
      .post("/bandeja")
      .set("Host", HOST_GESTOR)
      .set("Authorization", `Bearer ${ana}`)
      .field("archivo", "%PDF-1.4 no es un fichero");

    expect(respuesta.status).toBe(422);
    expect(respuesta.body).toEqual({ detail: "Falta el archivo" });
  });

  it("como mucho un archivo", async () => {
    const respuesta = await request(nuevaApp())
      .post("/bandeja")
      .set("Host", HOST_GESTOR)
      .set("Authorization", `Bearer ${ana}`)
      .attach("archivo", pdfConTexto(TEXTO_DEMANDA), { filename: "a.pdf", contentType: "application/pdf" })
      .attach("archivo", pdfConTexto(TEXTO_DEMANDA), { filename: "b.pdf", contentType: "application/pdf" });

    expect(respuesta.status).toBe(400);
    expect(await documentos()).toEqual([]);
  });

  it("como mucho diez campos", async () => {
    let peticion = request(nuevaApp()).post("/bandeja").set("Host", HOST_GESTOR).set("Authorization", `Bearer ${ana}`);
    for (let indice = 0; indice < 11; indice += 1) peticion = peticion.field(`campo${indice}`, "x");
    const respuesta = await peticion.attach("archivo", pdfConTexto(TEXTO_DEMANDA), {
      filename: "a.pdf",
      contentType: "application/pdf",
    });

    expect(respuesta.status).toBe(400);
    expect(await documentos()).toEqual([]);
  });

  it("un fallo inesperado da 500 sin detalles", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const roto = { query: () => Promise.reject(new Error("se ha caído Postgres en 10.0.0.7")) } as unknown as pg.Pool;

    const respuesta = await subir(ana, pdfConTexto(TEXTO_DEMANDA), "demanda.pdf", nuevaApp(roto));

    expect(respuesta.status).toBe(500);
    expect(respuesta.text).not.toContain("Postgres");
    expect(respuesta.text).not.toContain("214/2026");
    vi.restoreAllMocks();
  });

  it("salud", async () => {
    const respuesta = await request(nuevaApp()).get("/salud").set("Host", HOST_GESTOR);

    expect(respuesta.status).toBe(200);
    expect(respuesta.body).toEqual({ estado: "ok" });
  });
});

describe("nombreSeguro", () => {
  // Los resultados esperados salen de `_nombre_seguro` de Python con estas mismas entradas.
  it.each([
    ["../../demanda-nordelia.pdf", "demanda-nordelia.pdf"],
    ["C:\\docs\\b.pdf", "b.pdf"],
    ["..", ".."],
    [".", "documento.pdf"],
    ["carpeta/", "carpeta"],
    ["", "documento.pdf"],
    ["/", "documento.pdf"],
    ["a/./", "a"],
    ["a\u0000b\u200b\u00a0c.pdf", "abc.pdf"],
    ["  x.pdf  ", "x.pdf"],
    ["señal\u2028.pdf", "señal.pdf"],
    ["\u3000x\u3000", "x"],
  ])("%j da %j", (nombre, esperado) => {
    expect(nombreSeguro(nombre)).toBe(esperado);
  });

  it("sin nombre da el de por defecto", () => {
    expect(nombreSeguro(undefined)).toBe("documento.pdf");
  });

  it("recorta a 255 caracteres, no bytes", () => {
    expect(nombreSeguro(`${"x".repeat(300)}.pdf`)).toBe("x".repeat(255));
    expect(nombreSeguro("ñ".repeat(256))).toBe("ñ".repeat(255));
  });
});

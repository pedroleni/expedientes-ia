import type { Cita } from "../api/esquemas";

type Trozo = { texto: string; cita: boolean };

export function trocear(texto: string, citas: Cita[]): Trozo[] {
  const ordenadas = [...citas]
    .map((c) => ({ inicio: Math.max(0, c.inicio), fin: Math.min(texto.length, c.fin) }))
    .filter((c) => c.fin > c.inicio)
    .sort((a, b) => a.inicio - b.inicio);
  const trozos: Trozo[] = [];
  let pos = 0;
  for (const c of ordenadas) {
    const inicio = Math.max(c.inicio, pos);
    if (c.fin <= inicio) continue;
    if (inicio > pos) trozos.push({ texto: texto.slice(pos, inicio), cita: false });
    trozos.push({ texto: texto.slice(inicio, c.fin), cita: true });
    pos = c.fin;
  }
  if (pos < texto.length) trozos.push({ texto: texto.slice(pos), cita: false });
  return trozos;
}

export function TextoResaltado({ texto, citas }: { texto: string; citas: Cita[] }) {
  return (
    <pre className="texto-documento">
      {trocear(texto, citas).map((t, i) =>
        t.cita ? (
          <mark key={i} className="cita">
            {t.texto}
          </mark>
        ) : (
          <span key={i}>{t.texto}</span>
        ),
      )}
    </pre>
  );
}

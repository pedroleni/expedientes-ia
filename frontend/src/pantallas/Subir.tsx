import { useRef, useState, type DragEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { pedir } from "../api/cliente";
import { esquemaSubida } from "../api/esquemas";

export function Subir({ alSubir }: { alSubir: (id: string) => void }) {
  const entrada = useRef<HTMLInputElement>(null);
  const [encima, setEncima] = useState(false);
  const subida = useMutation({
    mutationFn: (archivo: File) => {
      const datos = new FormData();
      datos.append("archivo", archivo);
      return pedir("/documentos", esquemaSubida, { method: "POST", body: datos });
    },
    onSuccess: (r) => alSubir(r.documento_id),
  });

  function soltar(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setEncima(false);
    const archivo = e.dataTransfer.files[0];
    if (archivo) subida.mutate(archivo);
  }

  return (
    <section>
      <h1>Subir documento</h1>
      <p className="ayuda">Sube un PDF (10 MB como máximo). El agente propondrá el expediente donde archivarlo.</p>
      <div
        className={"zona-subida" + (encima ? " encima" : "")}
        onDragOver={(e) => {
          e.preventDefault();
          setEncima(true);
        }}
        onDragLeave={() => setEncima(false)}
        onDrop={soltar}
      >
        <p>Arrastra aquí un PDF</p>
        <button type="button" className="primario" onClick={() => entrada.current?.click()} disabled={subida.isPending}>
          Elegir archivo
        </button>
        <input
          ref={entrada}
          type="file"
          accept="application/pdf"
          hidden
          aria-label="Archivo PDF"
          onChange={(e) => {
            const archivo = e.target.files?.[0];
            if (archivo) subida.mutate(archivo);
          }}
        />
      </div>
      {subida.isPending && <p>Subiendo…</p>}
      {subida.isError && (
        <p role="alert" className="error">
          {subida.error.message}
        </p>
      )}
    </section>
  );
}

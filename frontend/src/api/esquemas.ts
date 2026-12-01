import { z } from "zod";

export const esquemaYo = z.object({
  oid: z.string(),
  nombre: z.string().nullable(),
  roles: z.array(z.string()),
  grupos: z.array(z.string()),
  scopes: z.array(z.string()),
  aud: z.string(),
  exp: z.number(),
});
export type Yo = z.infer<typeof esquemaYo>;

export const esquemaSubida = z.object({ documento_id: z.string() });

export const ESTADOS = ["procesando", "pendiente_revision", "archivado", "rechazado", "error"] as const;
export const esquemaEstado = z.enum(ESTADOS);
export type Estado = z.infer<typeof esquemaEstado>;

export const PASOS = [
  "subido",
  "leido",
  "candidatos_buscados",
  "propuesta",
  "validado",
  "esperando_revision",
  "decision",
  "archivado",
  "rechazado",
  "error",
] as const;

export const esquemaEvento = z.object({
  paso: z.enum(PASOS),
  actor: z.string(),
  cuando: z.string(),
  detalle: z.record(z.unknown()),
});
export type Evento = z.infer<typeof esquemaEvento>;

export const esquemaCita = z.object({ inicio: z.number().int(), fin: z.number().int() });
export type Cita = z.infer<typeof esquemaCita>;

export const esquemaPropuesta = z.object({
  expediente_id: z.string().nullable(),
  tipo_documento: z.string().nullable(),
  confianza: z.number(),
  motivo: z.string(),
  citas: z.array(esquemaCita),
});
export type Propuesta = z.infer<typeof esquemaPropuesta>;

export const esquemaValidacion = z.object({
  ok: z.boolean(),
  motivos: z.array(z.string()),
});

export const esquemaCandidato = z.object({
  id: z.string(),
  numero_procedimiento: z.string(),
  titulo: z.string(),
  grupo: z.string(),
  puntuacion: z.number(),
});
export type Candidato = z.infer<typeof esquemaCandidato>;

export const esquemaDocumento = z.object({
  documento_id: z.string(),
  nombre_archivo: z.string(),
  estado: esquemaEstado,
  linea_tiempo: z.array(esquemaEvento),
  propuesta: esquemaPropuesta.nullable(),
  validacion: esquemaValidacion.nullable(),
  texto: z.string().nullable(),
  candidatos: z.array(esquemaCandidato),
  puede_decidir: z.boolean(),
});
export type Documento = z.infer<typeof esquemaDocumento>;

export const esquemaPendiente = z.object({
  documento_id: z.string(),
  nombre_archivo: z.string(),
  estado: esquemaEstado,
  expediente_propuesto: z.string().nullable(),
  actualizado: z.string(),
});
export const esquemaPendientes = z.array(esquemaPendiente);
export type Pendiente = z.infer<typeof esquemaPendiente>;

export type Decision = {
  accion: "aprobar" | "corregir" | "rechazar";
  expediente_id?: string;
  tipo_documento?: string;
  comentario?: string;
};

export const MOTIVOS: Record<string, string> = {
  sin_expediente: "No ha encontrado un expediente para este documento",
  expediente_fuera_de_candidatos: "El expediente propuesto no está entre los candidatos",
  procedimiento_ausente: "El documento no indica número de procedimiento",
  procedimiento_no_coincide: "El número de procedimiento no coincide con el del expediente",
  nif_no_coincide: "Los NIF del documento no coinciden con los de las partes",
  cita_no_literal: "Alguna cita no aparece literalmente en el documento",
  confianza_baja: "La confianza está por debajo del umbral",
  posible_inyeccion: "Posible instrucción oculta en el documento",
  error_llm: "El modelo no ha devuelto una propuesta válida",
};

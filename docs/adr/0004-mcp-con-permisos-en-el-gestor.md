# 0004. MCP con los permisos en el gestor

## Estado

Aceptada.

## Contexto

El agente necesita una interfaz para leer documentos, buscar expedientes y, a través de la persona,
archivar. El agente trabaja con texto de documentos que no controla y con la salida de un modelo: puede
equivocarse o ser manipulado. Por eso los permisos no pueden depender de lo que el agente diga ni de que
se comporte bien.

## Decisión

- El gestor expone sus operaciones como un **servidor MCP** (`gestor/servidor_mcp.py`) con cuatro
  herramientas: `leer_documento`, `buscar_expedientes`, `describir_expedientes` y `archivar_documento`.
  El agente las usa con un cliente MCP (`agente/cliente_gestor.py`) que abre una conexión por llamada con
  el token que corresponde.
- **El gestor no se fía de nadie.** Cada petición lleva un token de Entra ID que `VerificadorEntra` valida
  antes de llegar a ninguna herramienta (sin token válido, 401). Los tokens de aplicación solo se aceptan
  si los pidió la API (`azp`).
- Cada herramienta decide con las claims ya validadas: el agente (rol `Documentos.Leer`) puede leer y
  buscar; una persona (ámbito `Documentos.Gestionar`) lee y describe lo de sus grupos y es la única que
  puede archivar.
- **Los grupos de búsqueda no son un argumento.** `buscar_expedientes` filtra por los
  `grupos_permitidos` guardados con el documento, que el gestor tomó del token de quien lo subió
  (`POST /bandeja`). Quien llama solo indica el documento.
- Un permiso denegado devuelve `permiso_denegado` sin datos; a una persona no se le dice si un documento
  existe si no es de sus grupos.

## Esquema

Lo que decide el gestor en cada llamada MCP:

```mermaid
flowchart TD
    llamada["Llamada MCP<br/>con Authorization: Bearer"] --> verificar{"VerificadorEntra<br/>firma, emisor, audiencia,<br/>tenant, caducidad y,<br/>si es de aplicación, azp"}
    verificar -->|"no válido"| e401["401<br/>no llega a ninguna herramienta"]
    verificar -->|"válido"| quien{"¿Quién llama?"}
    quien -->|"token de aplicación<br/>pedido por la API (azp)<br/>con Documentos.Leer"| agente["Agente"]
    quien -->|"token delegado<br/>con Documentos.Gestionar"| persona["Persona"]
    agente -->|"leer, buscar, describir"| grupos_doc["Leer y describir, sin filtro de grupo<br/>Buscar, solo en los grupos<br/>guardados con el documento"]
    agente -->|"archivar"| denegado["permiso_denegado<br/>sin datos"]
    quien -->|"ninguno de los dos"| denegado
    persona -->|"leer, describir, archivar"| grupos_persona{"¿Es de sus grupos?"}
    persona -->|"buscar"| denegado
    grupos_persona -->|"sí"| ok["Resultado de la herramienta"]
    grupos_persona -->|"no (al describir,<br/>se omite sin error)"| denegado
    grupos_doc --> ok
```

## Alternativas consideradas

- **API REST directa del gestor.** Es viable y los permisos serían los mismos, pero el agente tendría que
  conocer rutas y formatos; MCP da herramientas descritas, con esquemas de entrada y salida, que un
  modelo y un cliente estándar entienden.
- **Que el agente aplique los permisos.** Un agente confundido o manipulado por una instrucción oculta
  los aplicaría mal; la comprobación tiene que estar fuera de él, donde está el dato.
- **Pasar los grupos como argumento de la búsqueda.** Quien llama podría pedir los de otro equipo.

## Consecuencias

Positivas:

- Un agente manipulado no puede ver ni archivar fuera de lo que el token y los grupos del documento
  permiten.
- Los permisos se prueban en el gestor (`tests/gestor/test_permisos_mcp.py`), sin el agente.
- Hay una única superficie de herramientas, pequeña y con errores uniformes.

Negativas:

- Cada llamada valida un JWT (con la caché de claves de Entra) y abre una conexión nueva.
- MCP añade una dependencia de protocolo y de SDK frente a un cliente HTTP sencillo.
- Los permisos dependen de que los grupos del documento se fijen bien al subirlo.

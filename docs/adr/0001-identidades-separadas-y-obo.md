# 0001. Identidades separadas y On-Behalf-Of

## Estado

Aceptada.

## Contexto

El sistema tiene dos tipos de actor con necesidades distintas sobre el gestor documental:

- El agente tiene que leer documentos, buscar expedientes y describirlos, sin que haya una persona
  delante.
- Archivar un documento es una escritura con consecuencias jurídicas, y tiene que poder atribuirse a una
  persona concreta y limitarse a lo que esa persona puede tocar.

Un token de client credentials de Entra ID no representa a nadie: lleva en `roles` **todos** los roles de
aplicación que se han concedido a esa aplicación. Si la identidad del agente tuviera, además, un rol de
escritura, cualquier fallo del agente (o una instrucción oculta en un documento) podría archivar con él.

## Decisión

Se separan las identidades:

- **Lectura, con la identidad de aplicación de la API.** El worker pide a Entra un token de client
  credentials para el gestor. Su único rol es `Documentos.Leer` (`ProveedorTokens.token_agente`).
  El gestor lo reconoce como «agente» y le permite `leer_documento`, `buscar_expedientes` y
  `describir_expedientes`; `archivar_documento` le devuelve `permiso_denegado`.
- **Escritura, con On-Behalf-Of de la persona.** Al decidir, la API cambia el token que trae la persona
  por uno OBO con el ámbito delegado `Documentos.Gestionar` (`ProveedorTokens.token_obo`). El gestor solo
  archiva con ese tipo de token, y solo si el grupo del expediente está entre los de la persona y entre
  los del documento. El archivo queda a nombre de su `oid`.
- El rol `Documentos.ArchivarValidado` se define en Entra pero no se asigna a nadie: queda reservado para
  el archivado automático de la hoja de ruta, que tendría una identidad aparte.

## Esquema

```mermaid
flowchart LR
    subgraph agente["Agente: worker"]
        cc["Token de client credentials<br/>roles = Documentos.Leer"]
    end
    subgraph persona["Persona: Ana"]
        obo["Token OBO<br/>scp = Documentos.Gestionar<br/>groups = sus equipos"]
    end

    subgraph gestor["Gestor documental"]
        leer["leer_documento<br/>buscar_expedientes<br/>describir_expedientes"]
        archivar["archivar_documento"]
    end

    cc -->|"permitido"| leer
    cc -.->|"permiso_denegado"| archivar
    obo -->|"leer y describir solo lo de sus grupos<br/>(buscar le está denegado)"| leer
    obo -->|"si el expediente es de sus grupos<br/>y de los del documento"| archivar
```

## Alternativas consideradas

- **Una sola identidad de aplicación con lectura y escritura.** Más simple, pero el agente podría archivar
  sin intervención humana y la auditoría no sabría quién decidió.
- **El agente archiva con su identidad tras la aprobación humana.** La aprobación sería solo un dato de la
  petición; el gestor no podría comprobarla ni aplicar los grupos de la persona.
- **Reenviar el token de la persona tal cual al gestor.** Su audiencia es la API, no el gestor, y el
  gestor lo rechazaría. OBO es el mecanismo previsto para este salto.

## Consecuencias

Positivas:

- Un agente comprometido solo puede leer lo que su identidad permite; no puede escribir.
- Cada archivado lleva la identidad real de quien decidió y se limita a sus grupos.
- Los permisos viven en Entra ID (roles y ámbitos), no en código del agente.

Negativas:

- Hay que configurar dos identidades y sus consentimientos en Entra (lo automatiza `make entra`).
- OBO exige que la API guarde el secreto de cliente y que haga una llamada más a Entra por decisión.
- El archivado no puede ocurrir sin una persona con sesión activa; es deliberado, pero impide
  automatizarlo hasta que exista la identidad de la hoja de ruta.

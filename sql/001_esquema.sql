-- CGT-13 · esquema cgt_torrecontrol dentro de pma_cgt10 (ginebrat, PostgreSQL 16). Lo corre cgt_torrecontrol_owner
-- después de 000_roles.sql.
-- Criterio: el código no sabe de carriles, horarios ni reglas; los lee de aquí.
-- Agregar un carril, una pieza o cambiar un parámetro es un INSERT/UPDATE, no un despliegue.

SET search_path = cgt_torrecontrol;

-- ---------------------------------------------------------------- auditoría de cambios
CREATE OR REPLACE FUNCTION fn_auditar() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.actualizado_en := now();
    NEW.actualizado_por := coalesce(current_setting('cgt_torrecontrol.actor', true), current_user);
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- catálogo de la solución
-- Aplicativo o plataforma que tocan las piezas.
CREATE TABLE recurso (
    codigo          text PRIMARY KEY,                 -- PISA, ETA, GENESYS, TRACE, ECHO, CORREO
    nombre          text NOT NULL,
    tipo_acceso     text NOT NULL CHECK (tipo_acceso IN ('pantalla', 'web', 'api')),
    monosesion      boolean NOT NULL DEFAULT false,
    espera_max_min  int NOT NULL DEFAULT 30,          -- D-08: espera antes de avisar
    activo          boolean NOT NULL DEFAULT true,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Proceso de negocio que corre como carril independiente (inactivas, suspendidas, ...).
CREATE TABLE carril (
    codigo          text PRIMARY KEY,                 -- INACTIVAS, SUSPENDIDAS
    nombre          text NOT NULL,
    zona_horaria    text NOT NULL DEFAULT 'America/Bogota',
    trace_clave     text,                             -- alias del secreto de la clave del espacio
    echo_analisis   text,                             -- segmentAnalysisID de Echo
    activo          boolean NOT NULL DEFAULT true,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Pieza ejecutable: RPA, integración o agente. carril NULL = compartida por todos.
CREATE TABLE pieza (
    codigo          text PRIMARY KEY,                 -- RPA-01, INT-ECHO, ...
    nombre          text NOT NULL,
    tipo            text NOT NULL CHECK (tipo IN ('RPA', 'INT', 'AGENTE')),
    clase           text NOT NULL,                    -- módulo:Clase que la implementa
    carril          text REFERENCES carril,
    etapa           int NOT NULL DEFAULT 1,           -- D-31
    activa          boolean NOT NULL DEFAULT false,   -- nace apagada
    reemplaza       text,                             -- trazabilidad con la especificación
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Usuario de servicio o clave, por alias. El secreto vive en la bóveda o en el entorno.
CREATE TABLE credencial (
    alias           text PRIMARY KEY,                 -- rpa01-pisa
    recurso         text NOT NULL REFERENCES recurso,
    pieza           text REFERENCES pieza,
    descripcion     text,
    vence_el        date,                             -- para avisar antes del vencimiento
    activo          boolean NOT NULL DEFAULT true,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Parámetro con ámbito y vigencia. valor es JSON para admitir listas y objetos.
CREATE TABLE parametro (
    id              bigserial PRIMARY KEY,
    clave           text NOT NULL,                    -- p. ej. horario.corte, echo.polling_seg
    ambito          text NOT NULL DEFAULT 'global' CHECK (ambito IN ('global', 'carril', 'pieza')),
    ambito_codigo   text NOT NULL DEFAULT '',
    valor           jsonb NOT NULL,
    descripcion     text,
    vigente_desde   timestamptz NOT NULL DEFAULT now(),
    vigente_hasta   timestamptz,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);
CREATE INDEX ix_parametro_clave ON parametro (clave, ambito, ambito_codigo);

CREATE VIEW v_parametro_vigente AS
SELECT DISTINCT ON (clave, ambito, ambito_codigo) clave, ambito, ambito_codigo, valor
FROM parametro
WHERE vigente_desde <= now() AND (vigente_hasta IS NULL OR vigente_hasta > now())
ORDER BY clave, ambito, ambito_codigo, vigente_desde DESC;

-- Catálogo genérico (motivos, causas raíz, canales, tipos de orden excluidos, asesores...).
CREATE TABLE catalogo (
    tipo            text NOT NULL,
    codigo          text NOT NULL,
    carril          text NOT NULL DEFAULT '',         -- '' = aplica a todos
    valor           text NOT NULL,
    datos           jsonb NOT NULL DEFAULT '{}',
    orden           int NOT NULL DEFAULT 0,
    activo          boolean NOT NULL DEFAULT true,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text,
    PRIMARY KEY (tipo, codigo, carril)
);

-- Destinatarios del correo de cierre (D-09, 1.5): fuera del código.
CREATE TABLE destinatario (
    carril          text NOT NULL REFERENCES carril,
    tipo_envio      text NOT NULL CHECK (tipo_envio IN ('para', 'cc')),
    correo          text NOT NULL,
    activo          boolean NOT NULL DEFAULT true,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text,
    PRIMARY KEY (carril, tipo_envio, correo)
);

-- ---------------------------------------------------------------- operación
CREATE TABLE ejecucion (
    id              uuid PRIMARY KEY,
    pieza           text NOT NULL REFERENCES pieza,
    carril          text REFERENCES carril,
    fecha_operacion date NOT NULL,
    inicio          timestamptz NOT NULL DEFAULT now(),
    fin             timestamptz,
    estado          text NOT NULL DEFAULT 'corriendo'
                    CHECK (estado IN ('corriendo', 'ok', 'error', 'sin_bd', 'omitida')),
    resumen         jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_ejecucion_pieza ON ejecucion (pieza, fecha_operacion);

-- Log de eventos. Sin contraseñas ni datos personales del cliente final.
CREATE TABLE evento (
    id              bigserial,
    creado_en       timestamptz NOT NULL DEFAULT now(),
    ejecucion_id    uuid,
    pieza           text,
    nivel           text NOT NULL CHECK (nivel IN ('INFO', 'AVISO', 'ERROR')),
    evento          text NOT NULL,                    -- APP_NO_DISPONIBLE, PASO_OK, ...
    paso            text,
    recurso         text,
    referencia      text,                             -- n.º de orden o código de caso
    mensaje         text,
    datos           jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (id, creado_en)
) PARTITION BY RANGE (creado_en);
CREATE TABLE evento_default PARTITION OF evento DEFAULT;

-- Unidad de trabajo: una orden de un carril en un día de auditoría.
CREATE TABLE trabajo (
    id              bigserial PRIMARY KEY,
    carril          text NOT NULL REFERENCES carril,
    fecha_operacion date NOT NULL,
    orden           text NOT NULL,                    -- solo dígitos (2.3)
    estado          text NOT NULL DEFAULT 'pendiente'
                    CHECK (estado IN ('pendiente', 'en_proceso', 'listo', 'excepcion', 'descartado')),
    motivo          text,                             -- excepción o descarte
    datos           jsonb NOT NULL DEFAULT '{}',      -- lo que dejan las piezas (memos, estatus...)
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text,
    UNIQUE (carril, fecha_operacion, orden)
);

-- Idempotencia por paso: si una pieza se cae, retoma desde el último paso hecho.
CREATE TABLE trabajo_paso (
    trabajo_id      bigint NOT NULL REFERENCES trabajo ON DELETE CASCADE,
    paso            text NOT NULL,                    -- I2-04, S2-05, IT-03...
    estado          text NOT NULL CHECK (estado IN ('hecho', 'fallido')),
    intentos        int NOT NULL DEFAULT 1,
    resultado       jsonb NOT NULL DEFAULT '{}',
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text,
    PRIMARY KEY (trabajo_id, paso)
);

-- Insumos recibidos (archivo de inactivas, export de ETA).
CREATE TABLE insumo (
    id              bigserial PRIMARY KEY,
    carril          text NOT NULL REFERENCES carril,
    origen          text NOT NULL,                    -- CORREO, ETA
    nombre          text NOT NULL,
    sha256          text NOT NULL UNIQUE,             -- el mismo archivo no se procesa dos veces
    filas           int,
    estado          text NOT NULL DEFAULT 'recibido' CHECK (estado IN ('recibido', 'valido', 'rechazado')),
    detalle         jsonb NOT NULL DEFAULT '{}',
    recibido_en     timestamptz NOT NULL DEFAULT now()
);

-- Llamada y su paso por Echo. external_id único: evita doble carga y doble cobro (P7).
CREATE TABLE llamada (
    id              bigserial PRIMARY KEY,
    trabajo_id      bigint NOT NULL REFERENCES trabajo ON DELETE CASCADE,
    id_interaccion  text NOT NULL,                    -- del memo de PISA (D-25)
    external_id     text NOT NULL UNIQUE,
    audio           text,                             -- ruta local temporal
    batch_id        text,
    estado          text NOT NULL DEFAULT 'pendiente'
                    CHECK (estado IN ('pendiente', 'descargada', 'bloqueada', 'cargada', 'analizada', 'fallida')),
    resultado       jsonb,
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Caso de Trace por trabajo.
CREATE TABLE caso (
    trabajo_id      bigint PRIMARY KEY REFERENCES trabajo ON DELETE CASCADE,
    codigo          text UNIQUE,                      -- CaseCode
    idempotency_key text NOT NULL UNIQUE,
    estado          text NOT NULL DEFAULT 'creado'
                    CHECK (estado IN ('creado', 'finalizado', 'cerrado_corte', 'corte_fallido')),
    detalle         jsonb NOT NULL DEFAULT '{}',
    actualizado_en  timestamptz NOT NULL DEFAULT now(),
    actualizado_por text
);

-- Préstamo de usuarios de servicio en aplicativos monosesión.
CREATE TABLE sesion (
    alias           text PRIMARY KEY REFERENCES credencial,
    ejecucion_id    uuid NOT NULL,
    pieza           text NOT NULL,
    tomada_en       timestamptz NOT NULL DEFAULT now(),
    latido_en       timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION tomar_sesion(p_alias text, p_ejecucion uuid, p_pieza text, p_vencida_min int DEFAULT 10)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM sesion WHERE alias = p_alias AND latido_en < now() - make_interval(mins => p_vencida_min);
    INSERT INTO sesion (alias, ejecucion_id, pieza) VALUES (p_alias, p_ejecucion, p_pieza)
    ON CONFLICT (alias) DO NOTHING;
    RETURN EXISTS (SELECT 1 FROM sesion WHERE alias = p_alias AND ejecucion_id = p_ejecucion);
END $$;

CREATE OR REPLACE FUNCTION latir_sesion(p_alias text, p_ejecucion uuid) RETURNS void LANGUAGE sql AS $$
    UPDATE sesion SET latido_en = now() WHERE alias = p_alias AND ejecucion_id = p_ejecucion;
$$;

CREATE OR REPLACE FUNCTION liberar_sesion(p_alias text, p_ejecucion uuid) RETURNS void LANGUAGE sql AS $$
    DELETE FROM sesion WHERE alias = p_alias AND ejecucion_id = p_ejecucion;
$$;

-- ---------------------------------------------------------------- triggers de auditoría
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['recurso','carril','pieza','credencial','parametro','catalogo',
                             'destinatario','trabajo','trabajo_paso','llamada','caso'] LOOP
        EXECUTE format('CREATE TRIGGER tg_%1$s_auditar BEFORE INSERT OR UPDATE ON %1$s
                        FOR EACH ROW EXECUTE FUNCTION fn_auditar()', t);
    END LOOP;
END $$;


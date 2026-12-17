-- CGT-13 · permisos sobre cgt_torrecontrol. Lo corre cgt_torrecontrol_owner después de 001 y 002.
-- Igual que en PMA, el rol de las piezas no puede cambiar la configuración: así el robot no
-- modifica sus propias reglas y el "quién la modificó" de cada parámetro significa algo.
SET search_path = cgt_torrecontrol;

GRANT USAGE ON SCHEMA cgt_torrecontrol TO cgt_torrecontrol_app, cgt_torrecontrol_ro;

-- Lectura de todo
GRANT SELECT ON ALL TABLES IN SCHEMA cgt_torrecontrol TO cgt_torrecontrol_app, cgt_torrecontrol_ro;

-- Escritura solo en operación (configuración: recurso, carril, pieza, credencial, parametro,
-- catalogo y destinatario quedan de solo lectura para las piezas)
GRANT INSERT, UPDATE ON ejecucion, evento, trabajo, trabajo_paso, insumo, llamada, caso, sesion
    TO cgt_torrecontrol_app;
GRANT DELETE ON sesion TO cgt_torrecontrol_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA cgt_torrecontrol TO cgt_torrecontrol_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cgt_torrecontrol TO cgt_torrecontrol_app;

-- Lo que se cree en migraciones futuras nace legible para los dos roles
ALTER DEFAULT PRIVILEGES IN SCHEMA cgt_torrecontrol GRANT SELECT ON TABLES TO cgt_torrecontrol_app, cgt_torrecontrol_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA cgt_torrecontrol GRANT USAGE ON SEQUENCES TO cgt_torrecontrol_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA cgt_torrecontrol REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA cgt_torrecontrol GRANT EXECUTE ON FUNCTIONS TO cgt_torrecontrol_app;

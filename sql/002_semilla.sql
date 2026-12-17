-- CGT-13 · datos iniciales. Todas las piezas nacen apagadas (activa = false):
-- se encienden por etapa cuando pasan su criterio de salida (D-31).
SET search_path = cgt_torrecontrol;
SELECT set_config('cgt_torrecontrol.actor', 'semilla', false);

INSERT INTO recurso (codigo, nombre, tipo_acceso, monosesion, espera_max_min) VALUES
    ('PISA',    'PISA (IBM i 5250, HostExplorer)', 'pantalla', true,  30),
    ('ETA',     'Oracle Field Service',            'web',      true,  30),
    ('GENESYS', 'Genesys Cloud',                   'web',      true,   5),
    ('TRACE',   'Veflo Trace API v1',              'api',      false, 30),
    ('ECHO',    'Veflo Echo API externa v1',       'api',      false, 30),
    ('CORREO',  'Buzón Despacho 2 (Microsoft Graph)', 'api',   false, 30)
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO carril (codigo, nombre, trace_clave, echo_analisis) VALUES
    ('INACTIVAS',   'Auditoría de órdenes inactivadas', 'trace-inactivas',   NULL),
    ('SUSPENDIDAS', 'Auditoría de órdenes suspendidas', 'trace-suspendidas', NULL)
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO pieza (codigo, nombre, tipo, clase, carril, etapa, reemplaza) VALUES
    ('INT-ECHO',   'Carga a Echo y resultado',          'INT', 'cgt13.piezas.int_echo:IntEcho',            NULL,          1, 'RPA-I3/S3 (carga)'),
    ('INT-CIERRE', 'Registro, consolidado y cierre',    'INT', 'cgt13.piezas.int_cierre:IntCierre',        NULL,          1, 'RPA-I4, RPA-S4'),
    ('INT-CORTE',  'Corte de las 4:30 p. m. por API',   'INT', 'cgt13.piezas.int_corte:IntCorte',          NULL,          2, 'D-19, D-20'),
    ('INT-CORREO', 'Archivo de inactivas y envíos',     'INT', 'cgt13.piezas.int_correo:IntCorreo',        'INACTIVAS',   3, 'RPA-I1'),
    ('RPA-01',     'Lectura de PISA, inactivas',        'RPA', 'cgt13.piezas.rpa01_pisa:Rpa01',            'INACTIVAS',   1, 'RPA-I2'),
    ('RPA-02',     'ETA y PISA, suspendidas',           'RPA', 'cgt13.piezas.rpa02_eta_pisa:Rpa02',        'SUSPENDIDAS', 3, 'RPA-S1, RPA-S2'),
    ('RPA-03',     'Descarga de llamadas de Genesys',   'RPA', 'cgt13.piezas.rpa03_genesys:Rpa03',         NULL,          3, 'RPA-I3/S3 (descarga)')
ON CONFLICT (codigo) DO NOTHING;

-- 4 usuarios de servicio (D-31) y las claves de API.
INSERT INTO credencial (alias, recurso, pieza, descripcion) VALUES
    ('rpa01-pisa',        'PISA',    'RPA-01', 'Usuario de servicio PISA 1 (DEP-03)'),
    ('rpa02-pisa',        'PISA',    'RPA-02', 'Usuario de servicio PISA 2 (DEP-03)'),
    ('rpa02-eta',         'ETA',     'RPA-02', 'Usuario de servicio ETA (DEP-03)'),
    ('rpa03-genesys',     'GENESYS', 'RPA-03', 'Usuario de servicio Genesys, dos carriles (DEP-03)'),
    ('trace-inactivas',   'TRACE',   NULL,     'Clave de escritura del espacio de inactivas (DEP-06)'),
    ('trace-suspendidas', 'TRACE',   NULL,     'Clave de escritura del espacio de suspendidas (DEP-06)'),
    ('echo',              'ECHO',    'INT-ECHO', 'X-Api-Key de Echo; vence al año (DEP-06)'),
    ('graph',             'CORREO',  'INT-CORREO', 'Aplicación de Microsoft Graph (DEP-10)')
ON CONFLICT (alias) DO NOTHING;

-- Parámetros que la operación cambia con frecuencia. El resto de valores por defecto
-- está en config/defaults.json; una fila aquí lo reemplaza sin desplegar código.
INSERT INTO parametro (clave, ambito, ambito_codigo, valor, descripcion) VALUES
    ('muestra.por_canal', 'carril', 'INACTIVAS',
     '{"CACS":55,"DISTRIBUIDORES":50,"PROYECTOS (POSTVENTA)":25,"FUERZA DE VENTA DIRECTA":25,"TELEMARKETING":25}',
     'Hoja Distribución; meta 180 por día'),
    ('muestra.por_motivo_analista', 'carril', 'SUSPENDIDAS', '20', 'RS-05'),
    ('muestra.motivos_top', 'carril', 'SUSPENDIDAS', '3', 'RS-04');

-- Catálogos de ejemplo. Los completos se cargan desde los archivos Catalogos-Trace (DEP-08).
INSERT INTO catalogo (tipo, codigo, carril, valor) VALUES
    ('tipo_orden_excluido', 'HI', 'INACTIVAS', 'HI'),
    ('tipo_orden_excluido', 'IE', 'INACTIVAS', 'IE'),
    ('tipo_orden_excluido', 'M1', 'INACTIVAS', 'M1'),
    ('tipo_orden_excluido', 'M9', 'INACTIVAS', 'M9'),
    ('tipo_orden_excluido', 'SF', 'INACTIVAS', 'SF'),
    ('tipo_orden_excluido', 'VS', 'INACTIVAS', 'VS')
ON CONFLICT DO NOTHING;

-- Destinatarios: los carga la operación desde la tabla de configuración del cliente.
-- INSERT INTO destinatario (carril, tipo_envio, correo) VALUES ('INACTIVAS', 'para', '...');

-- CGT-13 · roles y esquema dentro de la base existente pma_cgt10 (ginebrat).
-- Lo corre pma_admin (tiene CREATEROLE; no hace falta postgres ni una base nueva).
-- Las contraseñas se pasan como variables de psql y nunca quedan en el repositorio:
--
--   psql -U pma_admin -h ginebrat.atlanticqi.com -d pma_cgt10 -f sql/000_roles.sql `
--        -v clave_owner=... -v clave_app=... -v clave_ro=...
--
-- Después: 001_esquema.sql y 002_semilla.sql con cgt_torrecontrol_owner, y 003_permisos.sql.
-- Aparte, el administrador del servidor agrega los tres roles a pg_hba.conf con las mismas
-- subredes que los roles de PMA (si no, "no pg_hba.conf entry for host").

\set ON_ERROR_STOP on

CREATE ROLE cgt_torrecontrol_owner LOGIN PASSWORD :'clave_owner';   -- dueño: solo migraciones
CREATE ROLE cgt_torrecontrol_app   LOGIN PASSWORD :'clave_app';     -- las piezas
CREATE ROLE cgt_torrecontrol_ro    LOGIN PASSWORD :'clave_ro';      -- tableros y QA

-- pma_admin administra también este proyecto, igual que hace con los roles de PMA.
GRANT cgt_torrecontrol_owner, cgt_torrecontrol_app, cgt_torrecontrol_ro TO pma_admin;

GRANT CONNECT ON DATABASE pma_cgt10 TO cgt_torrecontrol_owner, cgt_torrecontrol_app, cgt_torrecontrol_ro;
CREATE SCHEMA cgt_torrecontrol AUTHORIZATION cgt_torrecontrol_owner;

-- Aislamiento entre proyectos: nadie fuera de estos roles (y pma_admin) usa el esquema.
-- Los roles nuevos no reciben permisos sobre el esquema pma; si pma tuviera USAGE a PUBLIC,
-- revocarlo es decisión de CGT-10.
REVOKE ALL ON SCHEMA cgt_torrecontrol FROM PUBLIC;

-- CGT-13 opera en hora de Colombia (PMA va en hora de Guatemala): se fija por rol.
ALTER ROLE cgt_torrecontrol_owner IN DATABASE pma_cgt10 SET search_path = cgt_torrecontrol;
ALTER ROLE cgt_torrecontrol_app   IN DATABASE pma_cgt10 SET search_path = cgt_torrecontrol;
ALTER ROLE cgt_torrecontrol_ro    IN DATABASE pma_cgt10 SET search_path = cgt_torrecontrol;
ALTER ROLE cgt_torrecontrol_owner IN DATABASE pma_cgt10 SET timezone = 'America/Bogota';
ALTER ROLE cgt_torrecontrol_app   IN DATABASE pma_cgt10 SET timezone = 'America/Bogota';
ALTER ROLE cgt_torrecontrol_ro    IN DATABASE pma_cgt10 SET timezone = 'America/Bogota';

-- Servidor compartido (max_connections = 60): las piezas no se cuelgan ni acaparan conexiones.
ALTER ROLE cgt_torrecontrol_app CONNECTION LIMIT 8;
ALTER ROLE cgt_torrecontrol_app IN DATABASE pma_cgt10 SET statement_timeout = '60s';
ALTER ROLE cgt_torrecontrol_app IN DATABASE pma_cgt10 SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE cgt_torrecontrol_ro  CONNECTION LIMIT 3;
ALTER ROLE cgt_torrecontrol_ro  IN DATABASE pma_cgt10 SET default_transaction_read_only = on;

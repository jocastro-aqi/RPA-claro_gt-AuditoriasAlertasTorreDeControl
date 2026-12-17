# CGT-13 · RPA e integraciones

3 RPA (PISA, ETA, Genesys) y 4 integraciones por API (Trace, Echo, correo), según la especificación técnica v1.2 del 16-dic-2026 (D-04, D-31).

**Criterio de diseño:** el código no sabe de carriles, horarios, menús ni formatos. Todo eso se lee de la configuración:

| Qué | Dónde | Cómo se cambia |
|---|---|---|
| Carriles, piezas, aplicativos, usuarios de servicio | tablas `carril`, `pieza`, `recurso`, `credencial` | INSERT / UPDATE |
| Parámetros (horarios, muestras, valores del corte, Echo…) | `config/defaults.json` + tabla `parametro` | una fila vigente en `parametro` reemplaza el valor por defecto (ámbito global < carril < pieza), sin desplegar |
| Navegación de PISA (anclas, opciones, rutas de lectura) | `config/pisa.json` | una lectura nueva es una ruta nueva |
| Selectores de ETA | `config/eta.json` | se ajustan si Oracle cambia la interfaz |
| Catálogos y destinatarios | tablas `catalogo`, `destinatario` | los mantiene la operación |
| Formato del consolidado | parámetro `cierre.<CARRIL>.columnas` | lista de `{columna, origen}` |
| Secretos | `.env.local` (o bóveda) | nunca en BD ni en código |

## Estructura

```
config/         defaults.json · pisa.json · eta.json · hostexplorer/ (perfil .hep, no se versiona)
sql/            000_roles · 001_esquema · 002_semilla (piezas apagadas, alias, parámetros) · 003_permisos
src/cgt13/
  core/         errores, secretos, configuración en capas, BD, bitácora, arnés de ejecución
  drivers/      pisa · eta · trace_api · echo_api · correo_graph · genesys · http
  piezas/       rpa01_pisa · rpa02_eta_pisa · rpa03_genesys · int_echo · int_corte · int_cierre · int_correo
  cli/          ejecutar · diagnostico_pisa · diagnostico_eta
tests/          pruebas con dobles: no tocan aplicativos, BD ni correo reales
```

## Instalación (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[rpa,dev]"
Copy-Item .env.example .env.local      # completar
.\.venv\Scripts\python -m pytest
```

## Base de datos

No se crea una base nueva: las tablas van en el esquema `cgt_torrecontrol` dentro de `pma_cgt10` (ginebrat, PostgreSQL 16), la misma base de CGT-10. Cada proyecto tiene sus propios roles y no ve el esquema del otro.

| Paso | Script | Lo corre |
|---|---|---|
| 1 | `sql/000_roles.sql`: crea 3 roles (`_owner`, `_app`, `_ro`) y el esquema | `pma_admin`, con las contraseñas como variables de psql |
| 2 | `sql/001_esquema.sql` y `sql/002_semilla.sql` | `cgt_torrecontrol_owner` |
| 3 | `sql/003_permisos.sql`: las piezas no escriben configuración | `cgt_torrecontrol_owner` |
| 4 | Agregar los 3 roles a `pg_hba.conf` (mismas subredes que PMA) | administrador del servidor |

```powershell
psql -U pma_admin -h ginebrat.atlanticqi.com -d pma_cgt10 -f sql/000_roles.sql -v clave_owner=... -v clave_app=... -v clave_ro=...
```

Ginebrat es compartido (`max_connections = 60`, también corre SQL Server): el rol de las piezas tiene límite de 8 conexiones y `statement_timeout = 60s`. CGT-13 usa hora de Colombia; PMA, de Guatemala: cada rol trae la suya.

## Adelantar sin usuarios de servicio

Los diagnósticos no necesitan BD y solo leen:

```powershell
.\.venv\Scripts\cgt13-pisa-diagnostico                                   # conexión TCP
.\.venv\Scripts\cgt13-pisa-diagnostico --login --alias rpa01-pisa --orden 26814106
.\.venv\Scripts\cgt13-eta-diagnostico --login --alias rpa02-eta --exportar
```

Mientras llegan los usuarios de servicio (DEP-03), el alias puede apuntar en `.env.local` a un usuario autorizado para pruebas. ETA y PISA son monosesión: el diagnóstico no cierra una sesión que el usuario tenga abierta en otro equipo.

Estado verificado el 17-dic: ETA responde y su pantalla de inicio de sesión conserva los selectores (`#username`, `#password`, `#sign-in`). PISA no responde desde fuera de la red del cliente: hay que probarlo en la máquina RPA. La ruta `memos_inactivas` tiene la pantalla `busqueda_numero` marcada como por validar: confirmar sus anclas con la primera captura del diagnóstico.

## Ejecución

```powershell
.\.venv\Scripts\cgt13 RPA-01                 # la tarea programada llama así
.\.venv\Scripts\cgt13 INT-CORTE --forzar     # corre aunque la pieza esté apagada (pruebas)
```

Salida: `0` ok · `1` error · `2` sin BD (no toca aplicativos) · `3` pieza apagada.

## Estado por pieza

| Pieza | Etapa | Estado del código | Falta |
|---|---|---|---|
| INT-ECHO | 1 | Carga, polling y resultados por lote | `segmentAnalysisID` de cada carril y llave de Echo (DEP-06) |
| INT-CIERRE | 1 | Consolidado por configuración y envío por Graph | Columnas del consolidado y destinatarios; acceso Graph (DEP-10) |
| RPA-01 | 1 | Inicio de sesión y ruta de memos en PISA | Usuario de servicio; validar la pantalla `busqueda_numero` |
| INT-CORTE | 2 | Completa la Gestión final y cierra caso por caso | Prueba de calibración 9 (DEP-12); confirmar rutas y nombres de campos con la guía de Trace rev. 9 |
| INT-CORREO | 3 | Busca, descarga, deduplica y valida el archivo | Acceso Graph (DEP-10) y remitentes en `correo.remitentes` |
| RPA-02 | 3 | Export de ETA, lectura de PISA y detalle de ETA | Usuarios de servicio; regla de la fila celeste del día (RS-09) en el detalle |
| RPA-03 | 3 | Pendiente | Ruta de descarga en Genesys y usuario (DEP-03, DEP-13) |

Fuera de este repositorio: los agentes AG-I y AG-S. Entregan y reciben trabajo por la tabla `trabajo` (una fila por orden, carril y día) y `llamada`.

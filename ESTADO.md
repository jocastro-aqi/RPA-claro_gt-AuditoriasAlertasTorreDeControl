# CGT-13 · Auditorías y Alertas Torre de Control — Estado del proyecto

**Corte:** 18-dic-2026 · **Repositorio:** `jocastro-aqi/RPA-claro_gt-AuditoriasAlertasTorreDeControl` (rama `main`)

## Resumen

| Frente | Estado |
|---|---|
| Análisis del requerimiento y propuesta de reducción | ✅ Cerrado: aprobado en la especificación v1.2 (16-dic) |
| Documento para la BA (PDF de 4 páginas) | ✅ Entregado · ⚠️ la sección 3 no refleja aún D-28/D-29 |
| Proyecto base `cgt13_rpa` | ✅ Construido, 35 pruebas en verde, subido a GitHub |
| Base de datos (esquema `cgt_torrecontrol` en `pma_cgt10`) | 🟡 Scripts listos, **sin ejecutar** (sin acceso de red a ginebrat) |
| Inicio de sesión PISA / ETA / Genesys | 🟡 Código y diagnósticos listos; ETA verificado sin credenciales; PISA y Genesys sin probar |
| Usuarios de servicio, llaves de Trace/Echo, buzón | 🔴 Pendientes del cliente (DEP-03, DEP-06, DEP-10) |

---

## 1. Lo que se hizo

### 1.1 Análisis y propuesta
- Se analizó la documentación del requerimiento (AS-IS/TO-BE, especificación técnica, guía de aplicaciones, anexos) y la documentación de producto de **Trace** y **Echo**.
- Se propuso reducir los **8 RPA** del requerimiento a **3 RPA + integraciones por API**: todo lo que toca Trace, Echo y el correo se hace por API, sin bot.
- Se redactó el documento de justificación para la BA en tono técnico, con cronograma de ejecución, y se exportó a PDF. Tras varias iteraciones quedó en 4 páginas:
  1. Conclusión
  2. Arquitectura propuesta
  3. Funcionamiento de las integraciones
  4. Pendientes para iniciar el desarrollo (bloqueantes y no bloqueantes)
- La BA actualizó la especificación (**v1.2, 16-dic**) aprobando la propuesta (D-31, Anexo N).

### 1.2 Arquitectura aprobada

| Pieza | Tipo | Función | Etapa |
|---|---|---|---|
| INT-ECHO | API | Sube llamadas a Echo y devuelve el análisis al agente **antes** de crear el caso (D-29) | 1 |
| INT-CIERRE | API | Consolidado del día y correo de cierre | 1 |
| RPA-01 | RPA | PISA, carril inactivas (memos) | 1 |
| INT-CORTE | API | Completa la «Gestión final» en Trace y cierra por límite de productividad (D-28) | 2 (sujeto a la prueba de calibración 9, DEP-12) |
| RPA-02 | RPA | Export de ETA + lectura de PISA y ETA, carril suspendidas | 3 |
| RPA-03 | RPA | Descarga de audios de Genesys para ambos carriles | 3 |
| INT-CORREO | API | Baja y valida el archivo de inactivas del buzón | 3 (DEP-10) |
| AG-I / AG-S | Agentes | Fuera de este repositorio; se conectan por las tablas `trabajo` y `llamada` | — |

Inconsistencias de la especificación v1.2 reportadas para aclarar con la BA:
1. El Anexo N dice «cuatro etapas» pero lista tres.
2. RPA-02 y RPA-03 están en la etapa 3, pero la Fase 3 los necesita.
3. 5.7 I3-02 todavía referencia Q-15.
4. S3-02 muestra el panel «ID DE CONVERSACIÓN» pero filtra por «ID DE CLIENTE».

### 1.3 Proyecto `cgt13_rpa`
Se armó a partir de lo útil de `GUIA_BASE_NUEVO_RPA.md`: núcleo, inicio de sesión de PISA y ETA, patrón de API de Trace, errores y reintentos. Se omitió lo propio de CGT-10 (quejas, SFTP, Trace web, BD de PMA).

**Criterio:** orientado a producto. El código no conoce carriles, horarios, menús ni formatos; los lee de configuración.

| Capa | Dónde |
|---|---|
| Carriles, piezas, aplicativos, alias de usuarios | Tablas `carril`, `pieza`, `recurso`, `credencial` |
| Parámetros (horarios, muestras, valores del corte, Echo, consolidado) | `config/defaults.json` y tabla `parametro` (global < carril < pieza, con vigencia) |
| Navegación de PISA | `config/pisa.json` (anclas y rutas declarativas) |
| Selectores de ETA | `config/eta.json` |
| Secretos | `.env.local` o bóveda; nunca en BD ni en el repositorio |

**Contenido:**
- `core/`: errores tipificados (técnicos se reintentan, de credencial nunca), secretos enmascarados, configuración en capas, acceso a BD, bitácora (JSONL local + tabla `evento`), arnés de ejecución con préstamo de sesión.
- `drivers/`:
  - `pisa`: HostExplorer COM, teclas que modifican la orden bloqueadas (F4, F5, F9, F20), motor de rutas.
  - `eta`: Playwright/Edge, respeta la monosesión, export y detalle.
  - `trace_api`: crear caso idempotente, completar paso con token de concurrencia.
  - `echo_api`: carga, polling y resultados.
  - `correo_graph`: buscar, descargar adjuntos y enviar.
  - `genesys`: Playwright por el portal Okta (MFA con TOTP o manual), interacción por URL o filtro, descarga del MP3, «no» para asesores de Guatemala; alternativa por API si TI la habilita.
- `piezas/`: las 7 piezas de la tabla anterior. Todas nacen **apagadas** y se encienden por etapa.
- `cli/`: `cgt13 <PIEZA>` para la tarea programada; `cgt13-pisa-diagnostico`, `cgt13-eta-diagnostico` y `cgt13-genesys-diagnostico` para probar inicio de sesión en solo lectura, sin BD.
- `tests/`: 35 pruebas con dobles (terminal de PISA, transporte HTTP, BD falsa).

### 1.4 Base de datos
- **Decisión:** no se crea base nueva. Las tablas van en el esquema **`cgt_torrecontrol`** dentro de **`pma_cgt10`** en ginebrat (PostgreSQL 16), con roles propios aislados de PMA.
- **Scripts:**

| Script | Qué hace | Lo corre |
|---|---|---|
| `sql/000_roles.sql` | Esquema y roles `cgt_torrecontrol_owner`, `_app`, `_ro`; hora de Colombia; límite de 8 conexiones y 60 s por consulta para las piezas | `pma_admin` (contraseñas como variables de psql) |
| `sql/001_esquema.sql` | 15 tablas, vista de parámetros vigentes, auditoría y funciones de sesión | `cgt_torrecontrol_owner` |
| `sql/002_semilla.sql` | Recursos, 2 carriles, 7 piezas apagadas, alias, parámetros, catálogo | `cgt_torrecontrol_owner` |
| `sql/003_permisos.sql` | Las piezas solo escriben operación, nunca configuración | `cgt_torrecontrol_owner` |

### 1.5 Repositorio
- Git en `cgt13_rpa/`, rama `main`, subido a GitHub.
- `.gitignore` excluye secretos (`.env*`), el perfil `.hep`, `runtime/` (bitácoras, evidencias, insumos) y documentos del cliente (pdf, xlsx, pptx).
- Los documentos de la BA y el manual de ginebrat quedan fuera del repositorio.

---

## 2. Verificado

| Qué | Resultado |
|---|---|
| Pruebas automáticas | 35/35 en verde |
| Importación de todos los módulos y JSON de configuración | OK |
| Conexión a ETA desde el equipo de desarrollo | OK |
| Selectores de la pantalla de inicio de sesión de ETA (`#username`, `#password`, `#sign-in`) | Vigentes (sin credenciales) |
| Conexión a PISA (172.20.5.100:23) | ❌ No llega: red interna del cliente |
| Conexión a ginebrat (5432) | ❌ No llega: solo 192.168.11.0/24 y 172.29.5.0/24 |

**No verificado:** los scripts SQL contra una base real, el inicio de sesión real en PISA y ETA, y las llamadas reales a Trace, Echo y Graph.

---

## 3. Pendientes

### Del cliente o la BA (bloquean)

| Ref. | Pendiente | Bloquea |
|---|---|---|
| DEP-03 | 4 usuarios de servicio: PISA ×2, ETA ×1, Genesys ×1 | RPA-01, RPA-02, RPA-03 |
| DEP-06 | Espacios y llaves de API de Trace; workspace, llave y `segmentAnalysisID` de Echo | INT-ECHO, INT-CORTE, INT-CIERRE |
| DEP-10 | Buzón y permisos de Microsoft Graph | INT-CORREO, envío de INT-CIERRE |
| DEP-12 | Prueba de calibración 9 | Encender INT-CORTE |
| DEP-13 | Volumen y tiempo de descarga de Genesys; API de Genesys Cloud (si se habilita, RPA-03 pasa a modo API) | RPA-03 |
| Q-75 | Límite del desplegable de asesores en Trace (416) | Formularios de Trace |
| — | Columnas del consolidado y destinatarios por carril | INT-CIERRE |

### Del equipo (infraestructura)
- Correr los scripts SQL en ginebrat desde la red autorizada (orden en el README).
- Agregar los 3 roles nuevos a `pg_hba.conf` (administrador del servidor).
- Si falla `CREATE SCHEMA`: el dueño de `pma_cgt10` debe dar CREATE a `pma_admin`.
- Crear el perfil `.hep` propio del robot, sin Auto Sign On, en la máquina RPA.

### De desarrollo
- **RPA-03:** con el usuario, confirmar URL del portal, región, selectores de la descarga y la vista de una llamada sin permiso (`config/genesys.json`, `por_validar`).
- **PISA:** validar las anclas de la pantalla `busqueda_numero` con la primera captura real.
- **ETA:** implementar la regla de la fila celeste del día en el detalle (RS-09).
- **Trace:** confirmar rutas y nombres de campos contra la guía de integración rev. 9.
- **Documento de la BA:** actualizar la sección 3 al flujo aprobado (Echo antes de crear el caso; una sola Gestión final).

---

## 4. Próximos pasos sugeridos
1. Ejecutar los scripts de BD en ginebrat y probar `cgt13 RPA-01 --forzar` contra la base.
2. Con un usuario autorizado para pruebas, correr `cgt13-pisa-diagnostico --login` en la máquina RPA, `cgt13-eta-diagnostico --login` y `cgt13-genesys-diagnostico --login --mfa manual`.
3. Con las llaves de Echo y Trace, probar INT-ECHO e INT-CIERRE (etapa 1).
4. Encender las piezas por etapa a medida que pasan su criterio de salida.

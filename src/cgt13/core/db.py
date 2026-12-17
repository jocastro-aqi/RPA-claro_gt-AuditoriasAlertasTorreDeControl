"""Conexión a PostgreSQL (pma_cgt10 en ginebrat, esquema cgt_torrecontrol) y acceso a sus tablas."""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass

from .errors import BdNoDisponible, ConfiguracionFaltante

# Las piezas solo entran con el rol de aplicación de este proyecto: ni el superusuario,
# ni el dueño del esquema, ni ningún rol de PMA (comparten servidor y base).
ROLES_PROHIBIDOS = {"postgres", "cgt_torrecontrol_owner", "pma_admin", "pma_owner", "pma_app", "pma_ro"}


@dataclass(frozen=True)
class ParametrosBd:
    host: str
    puerto: int
    base: str
    usuario: str
    esquema: str = "cgt_torrecontrol"
    zona_horaria: str = "America/Bogota"
    sslmode: str = "prefer"
    connect_timeout: int = 10

    @classmethod
    def desde_entorno(cls) -> "ParametrosBd":
        e = os.environ.get
        esquema = e("CGT13_DB_SCHEMA", "cgt_torrecontrol")
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", esquema):
            raise ConfiguracionFaltante(f"Nombre de esquema inválido: {esquema}")
        return cls(e("CGT13_DB_HOST", "ginebrat.atlanticqi.com"), int(e("CGT13_DB_PORT", "5432")),
                   e("CGT13_DB_NAME", "pma_cgt10"), e("CGT13_DB_USER", "cgt_torrecontrol_app"),
                   esquema, e("CGT13_DB_TIMEZONE", "America/Bogota"), e("CGT13_DB_SSLMODE", "prefer"))


class BaseDatos:
    def __init__(self, params: ParametrosBd, pieza: str):
        if params.usuario in ROLES_PROHIBIDOS:
            raise ConfiguracionFaltante(f"Las piezas entran con el rol de aplicación, no con {params.usuario}")
        self.params, self.pieza, self._conn = params, pieza, None

    def conectar(self):
        if self._conn is not None and not self._conn.closed:
            return self._conn
        clave = os.environ.get("CGT13_DB_PASSWORD", "")
        if not clave:
            raise ConfiguracionFaltante("Falta CGT13_DB_PASSWORD")
        try:
            import psycopg
            self._conn = psycopg.connect(
                host=self.params.host, port=self.params.puerto, dbname=self.params.base,
                user=self.params.usuario, password=clave,
                sslmode=self.params.sslmode, connect_timeout=self.params.connect_timeout,
                application_name=f"cgt13:{self.pieza}",
                options=f"-c search_path={self.params.esquema} -c timezone={self.params.zona_horaria}")
            with self._conn.cursor() as cur:            # identifica a la pieza en la auditoría
                cur.execute("SELECT set_config('cgt_torrecontrol.actor', %s, false)", (self.pieza,))
            self._conn.commit()
        except ImportError:
            raise ConfiguracionFaltante("Falta psycopg: pip install -e .") from None
        except Exception as exc:
            raise BdNoDisponible(f"No se pudo conectar a la BD: {type(exc).__name__}") from None
        return self._conn

    @contextmanager
    def transaccion(self):
        conn = self.conectar()
        with conn.transaction():
            yield conn

    def consultar(self, sql: str, params=()) -> list[tuple]:
        with self.transaccion() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []

    def ejecutar(self, sql: str, params=()) -> None:
        with self.transaccion() as conn, conn.cursor() as cur:
            cur.execute(sql, params)

    def cerrar(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None


class Repositorio:
    """Consultas comunes a todas las piezas. Las propias de cada pieza van en la pieza."""

    def __init__(self, db: BaseDatos):
        self.db = db

    # --- configuración
    def parametros(self):
        return self.db.consultar("SELECT clave, ambito, ambito_codigo, valor FROM v_parametro_vigente")

    def pieza(self, codigo: str) -> dict | None:
        filas = self.db.consultar(
            "SELECT codigo, clase, carril, activa, etapa FROM pieza WHERE codigo = %s", (codigo,))
        if not filas:
            return None
        c, clase, carril, activa, etapa = filas[0]
        return {"codigo": c, "clase": clase, "carril": carril, "activa": activa, "etapa": etapa}

    def carriles(self) -> list[dict]:
        filas = self.db.consultar(
            "SELECT codigo, zona_horaria, trace_clave, echo_analisis FROM carril WHERE activo ORDER BY codigo")
        return [dict(zip(("codigo", "zona_horaria", "trace_clave", "echo_analisis"), f)) for f in filas]

    def alias_credencial(self, pieza: str, recurso: str) -> str | None:
        filas = self.db.consultar(
            "SELECT alias FROM credencial WHERE pieza = %s AND recurso = %s AND activo ORDER BY alias LIMIT 1",
            (pieza, recurso))
        return filas[0][0] if filas else None

    def catalogo(self, tipo: str, carril: str = "") -> dict[str, str]:
        filas = self.db.consultar(
            "SELECT codigo, valor FROM catalogo WHERE tipo = %s AND carril IN ('', %s) AND activo ORDER BY orden, codigo",
            (tipo, carril))
        return dict(filas)

    def destinatarios(self, carril: str) -> dict[str, list[str]]:
        filas = self.db.consultar(
            "SELECT tipo_envio, correo FROM destinatario WHERE carril = %s AND activo ORDER BY correo", (carril,))
        salida = {"para": [], "cc": []}
        for tipo, correo in filas:
            salida[tipo].append(correo)
        return salida

    # --- ejecución
    def abrir_ejecucion(self, id_ejecucion, pieza, carril, fecha) -> None:
        self.db.ejecutar(
            "INSERT INTO ejecucion (id, pieza, carril, fecha_operacion) VALUES (%s, %s, %s, %s)",
            (id_ejecucion, pieza, carril, fecha))

    def cerrar_ejecucion(self, id_ejecucion, estado: str, resumen: dict) -> None:
        self.db.ejecutar(
            "UPDATE ejecucion SET fin = now(), estado = %s, resumen = %s WHERE id = %s",
            (estado, json.dumps(resumen, ensure_ascii=False, default=str), id_ejecucion))

    def registrar_evento(self, fila: dict) -> None:
        self.db.ejecutar(
            "INSERT INTO evento (ejecucion_id, pieza, nivel, evento, paso, recurso, referencia, mensaje, datos) "
            "VALUES (%(ejecucion_id)s, %(pieza)s, %(nivel)s, %(evento)s, %(paso)s, %(recurso)s, "
            "%(referencia)s, %(mensaje)s, %(datos)s)",
            {**fila, "datos": json.dumps(fila.get("datos") or {}, ensure_ascii=False, default=str)})

    # --- trabajo
    def trabajos(self, carril: str, fecha, estados=("pendiente", "en_proceso"), sin_paso: str | None = None):
        sql = ("SELECT t.id, t.orden, t.datos FROM trabajo t WHERE t.carril = %s AND t.fecha_operacion = %s "
               "AND t.estado = ANY(%s)")
        params = [carril, fecha, list(estados)]
        if sin_paso:
            sql += (" AND NOT EXISTS (SELECT 1 FROM trabajo_paso p WHERE p.trabajo_id = t.id "
                    "AND p.paso = %s AND p.estado = 'hecho')")
            params.append(sin_paso)
        return self.db.consultar(sql + " ORDER BY t.id", params)

    def marcar_paso(self, trabajo_id: int, paso: str, estado: str, resultado: dict | None = None) -> None:
        self.db.ejecutar(
            "INSERT INTO trabajo_paso (trabajo_id, paso, estado, resultado) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (trabajo_id, paso) DO UPDATE SET estado = EXCLUDED.estado, "
            "intentos = trabajo_paso.intentos + 1, resultado = EXCLUDED.resultado",
            (trabajo_id, paso, estado, json.dumps(resultado or {}, ensure_ascii=False, default=str)))

    def fusionar_datos(self, trabajo_id: int, datos: dict, estado: str | None = None, motivo: str | None = None):
        self.db.ejecutar(
            "UPDATE trabajo SET datos = datos || %s::jsonb, estado = coalesce(%s, estado), "
            "motivo = coalesce(%s, motivo) WHERE id = %s",
            (json.dumps(datos, ensure_ascii=False, default=str), estado, motivo, trabajo_id))

    # --- monosesión
    def tomar_sesion(self, alias, id_ejecucion, pieza) -> bool:
        return bool(self.db.consultar("SELECT tomar_sesion(%s, %s, %s)", (alias, id_ejecucion, pieza))[0][0])

    def latir_sesion(self, alias, id_ejecucion) -> None:
        self.db.consultar("SELECT latir_sesion(%s, %s)", (alias, id_ejecucion))

    def liberar_sesion(self, alias, id_ejecucion) -> None:
        self.db.consultar("SELECT liberar_sesion(%s, %s)", (alias, id_ejecucion))

"""INT-CORREO · baja del buzón de Despacho 2 el archivo de inactivas y valida su estructura (I1-01 a I1-03).

Sin reglas de negocio: solo estructura. El mismo archivo (sha256) no se procesa dos veces.
El envío de los correos de cierre lo hace INT-CIERRE con el mismo cliente de Graph.
"""
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone

from ..core.bitacora import carpeta_runtime
from ..core.errors import ExcepcionNegocio
from .base import Pieza


def validar_estructura(contenido: bytes, columnas: list[str], estatus_valido: str | None) -> int:
    """Lee la primera hoja del Excel, verifica columnas y estatus. Devuelve la cantidad de filas."""
    from openpyxl import load_workbook
    hoja = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True).worksheets[0]
    filas = hoja.iter_rows(values_only=True)
    encabezado = [str(c).strip() if c is not None else "" for c in next(filas, ())]
    faltan = [c for c in columnas if c not in encabezado]
    if faltan:
        raise ExcepcionNegocio("COLUMNAS_FALTANTES", f"Faltan columnas: {', '.join(faltan)}")
    i_estatus = encabezado.index("ESTATUS") if "ESTATUS" in encabezado else None
    total = 0
    for fila in filas:
        if not any(fila):
            continue
        total += 1
        if estatus_valido and i_estatus is not None and str(fila[i_estatus]).strip() != estatus_valido:
            raise ExcepcionNegocio("ESTATUS_INVALIDO", f"Fila {total + 1} con ESTATUS distinto de '{estatus_valido}'")
    return total


class IntCorreo(Pieza):
    paso = "I1-03"

    def ejecutar(self) -> None:
        carril = self.ctx.carril or "INACTIVAS"
        correo = self.correo()
        cfg_insumo = self.cfg.obtener(f"insumo.{carril}")
        desde = (datetime.now(timezone.utc) - timedelta(days=int(self.cfg.obtener("correo.dias_busqueda", 3))))
        mensajes = correo.buscar(asunto_regex=self.cfg.obtener("correo.asunto_regex"),
                                 remitentes=self.cfg.obtener("correo.remitentes"),
                                 desde_iso=desde.strftime("%Y-%m-%dT%H:%M:%SZ"))
        for m in mensajes:
            for nombre, contenido in correo.adjuntos(m["id"]):
                if not nombre.lower().endswith((".xlsx", ".xlsm")):
                    continue
                sha = hashlib.sha256(contenido).hexdigest()
                if self.ctx.repo.db.consultar("SELECT 1 FROM insumo WHERE sha256 = %s", (sha,)):
                    continue
                destino = carpeta_runtime("insumos", carril.lower()) / f"{datetime.now():%Y%m%d_%H%M%S}_{nombre}"
                destino.write_bytes(contenido)
                try:
                    filas = validar_estructura(contenido, cfg_insumo["columnas_requeridas"],
                                               cfg_insumo.get("estatus_valido"))
                    estado, detalle = "valido", {}
                except ExcepcionNegocio as exc:
                    filas, estado, detalle = None, "rechazado", {"motivo": exc.motivo, "mensaje": exc.mensaje}
                    self.log.aviso("INSUMO_RECHAZADO", exc.mensaje, paso=self.paso, referencia=nombre)
                self.ctx.repo.db.ejecutar(
                    "INSERT INTO insumo (carril, origen, nombre, sha256, filas, estado, detalle) "
                    "VALUES (%s, 'CORREO', %s, %s, %s, %s, %s::jsonb)",
                    (carril, str(destino), sha, filas, estado, json.dumps(detalle, ensure_ascii=False)))
                self.ctx.resumen["procesados"] += 1

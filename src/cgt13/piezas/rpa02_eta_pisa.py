"""RPA-02 · suspendidas: exportación de ETA (S1) y lectura de PISA y ETA (S2), en secuencia.

La pieza decide qué hacer por el estado del día: si no hay export válido de hoy, exporta y se
detiene (AG-S depura y reparte); si ya hay reparto, lee las órdenes repartidas.
"""
import hashlib
from datetime import datetime

from ..core.bitacora import carpeta_runtime
from .base import Pieza


class Rpa02(Pieza):
    paso = "S2-06"

    def ejecutar(self) -> None:
        carril = self.ctx.carril or "SUSPENDIDAS"
        repo = self.ctx.repo
        hay_export = repo.db.consultar(
            "SELECT 1 FROM insumo WHERE carril = %s AND origen = 'ETA' AND estado = 'valido' "
            "AND recibido_en::date = %s LIMIT 1", (carril, self.ctx.fecha))
        if not hay_export:
            self.exportar(carril)
            return
        if repo.trabajos(carril, self.ctx.fecha, sin_paso=self.paso):
            self.leer(carril)

    def exportar(self, carril: str) -> None:
        """S1-01 a S1-03."""
        eta = self.eta()
        cfg = self.cfg.obtener("eta.export")
        destino = carpeta_runtime("eta") / f"suspendidas_{self.ctx.fecha:%Y%m%d}_{datetime.now():%H%M%S}.csv"
        export = eta.exportar(destino, filtro=cfg["filtro"], dias_atras=int(cfg.get("dias_atras", 1)),
                              columnas=cfg.get("columnas"), estado=cfg.get("estado"))
        sha = hashlib.sha256(destino.read_bytes()).hexdigest()
        self.ctx.repo.db.ejecutar(
            "INSERT INTO insumo (carril, origen, nombre, sha256, filas, estado) VALUES (%s, 'ETA', %s, %s, %s, 'valido') "
            "ON CONFLICT (sha256) DO NOTHING", (carril, destino.name, sha, len(export.filas)))
        self.ctx.resumen["export_filas"] = len(export.filas)
        self.log.info("EXPORT_ETA", f"{len(export.filas)} filas", paso="S1-02", recurso="ETA")

    def leer(self, carril: str) -> None:
        """S2-01 a S2-07: PISA (estatus, opciones 17, 11, 14 y 10) y detalle de ETA."""
        pisa = self.pisa()
        eta = self.eta()
        ruta = self.cfg.obtener(f"rutas_pisa.{self.ctx.pieza}", "lectura_suspendidas")

        def procesar(_id, orden, _datos):
            lectura = pisa.ejecutar_ruta(ruta, orden)
            return {"pisa_estado": lectura.estado, "pisa_campos": lectura.campos,
                    "pisa_pantallas": lectura.pantallas, "pisa_memos": lectura.paginas.get("memos", []),
                    "eta_detalle": eta.detalle_actividad(orden)}

        self.por_cada_trabajo(carril, procesar, al_fallar_pantalla=lambda: pisa.ir_a_menu("RECUPERAR"))

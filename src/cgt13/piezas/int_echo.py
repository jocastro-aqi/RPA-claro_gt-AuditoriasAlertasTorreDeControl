"""INT-ECHO · sube a Echo las llamadas descargadas y deja el resultado para el agente (D-29).

No escribe en Trace: el agente incluye el resultado al crear el caso. Un lote por carril y
corrida; el external_id es único en cgt13.llamada para no cargar dos veces (P7).
"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..core.errors import ConfiguracionFaltante
from ..drivers.echo_api import Audio
from ..drivers.http import campo
from .base import Pieza


class IntEcho(Pieza):
    paso = "I3-06"

    def ejecutar(self) -> None:
        echo = self.echo()
        echo.yo()
        cfg = self.cfg.obtener("echo")
        for carril in self.carriles():
            if not carril["echo_analisis"]:
                raise ConfiguracionFaltante(f"El carril {carril['codigo']} no tiene segmentAnalysisID de Echo")
            pendientes = self.ctx.repo.db.consultar(
                "SELECT l.id, l.external_id, l.audio, l.resultado FROM llamada l JOIN trabajo t ON t.id = l.trabajo_id "
                "WHERE t.carril = %s AND t.fecha_operacion = %s AND l.estado = 'descargada' AND l.batch_id IS NULL",
                (carril["codigo"], self.ctx.fecha))
            if not pendientes:
                continue
            zona = ZoneInfo(carril["zona_horaria"])
            audios = []
            for _id, external_id, ruta, meta in pendientes:
                meta = meta or {}
                audios.append(Audio(Path(ruta), float(meta["duracion_seg"]),
                                    datetime.fromisoformat(meta["fecha_llamada"]).astimezone(zona),
                                    external_id, cfg["content_type"]))
            batch = echo.cargar(carril["echo_analisis"], audios, idioma_id=cfg.get("idioma_id"),
                                origen_fecha=cfg["origen_fecha"])
            ids = [p[0] for p in pendientes]
            self.ctx.repo.db.ejecutar("UPDATE llamada SET batch_id = %s, estado = 'cargada' WHERE id = ANY(%s)",
                                      (batch, ids))
            self.log.info("ECHO_LOTE_CARGADO", f"{len(ids)} llamadas", referencia=batch, recurso="ECHO")
            estado = echo.esperar(batch, cada_seg=float(cfg["polling_seg"]), max_min=float(cfg["polling_max_min"]))
            resultados = {campo(r, "externalId"): r for r in echo.resultados(batch)}
            for id_llamada, external_id, *_ in pendientes:
                r = resultados.get(external_id)
                self.ctx.repo.db.ejecutar(
                    "UPDATE llamada SET estado = %s, resultado = coalesce(resultado, '{}'::jsonb) || %s::jsonb "
                    "WHERE id = %s",
                    ("analizada" if r else "fallida", json.dumps({"echo": r} if r else {}, ensure_ascii=False),
                     id_llamada))
            self.ctx.resumen[f"echo_{carril['codigo'].lower()}"] = {
                "lote": batch, "estado": campo(estado, "statusAnalysis"), "con_resultado": len(resultados)}

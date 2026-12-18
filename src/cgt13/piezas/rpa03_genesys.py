"""RPA-03 · descarga de grabaciones de Genesys para los dos carriles (I3-02/I3-03, S3-02/S3-03).

Entrada: filas de `llamada` en estado 'pendiente' que deja el agente (AG-I / AG-S) con el ID de la
interacción sacado del memo de PISA (D-25; en suspendidas el «ID DE CLIENTE», D-15) y, en
`resultado.fecha_llamada`, el día de la llamada. Un solo usuario atiende los dos carriles en
secuencia (5.7). Salida: el MP3 en runtime/genesys y la fila en 'descargada' para INT-ECHO.
Asesor de Guatemala o grabación inexistente: 'bloqueada' con llamada = «no» (D-07, RS-11).
El robot no escribe en Genesys ni en Trace.
"""
from __future__ import annotations

import json
import time
from datetime import date

from ..core.bitacora import carpeta_runtime
from ..core.errors import AppNoDisponible, LlamadaNoDisponible, PantallaInesperada
from .base import Pieza


class Rpa03(Pieza):
    paso = "I3-03"

    def pendientes(self) -> list[tuple]:
        sql = ("SELECT l.id, l.trabajo_id, l.id_interaccion, l.resultado, t.carril, t.orden "
               "FROM llamada l JOIN trabajo t ON t.id = l.trabajo_id "
               "WHERE l.estado = 'pendiente' AND t.fecha_operacion = %s")
        params: list = [self.ctx.fecha]
        if self.ctx.carril:
            sql += " AND t.carril = %s"
            params.append(self.ctx.carril)
        return self.ctx.repo.db.consultar(sql + " ORDER BY l.id", tuple(params))

    def ejecutar(self) -> None:
        filas = self.pendientes()
        if not filas:
            self.log.info("SIN_LLAMADAS", "No hay llamadas pendientes de descarga", paso=self.paso)
            return
        genesys = self._abrir_genesys()
        pasos = self.cfg.obtener("genesys.paso_por_carril")
        db, repo = self.ctx.repo.db, self.ctx.repo
        for id_llamada, trabajo_id, ident, meta, carril, orden in filas:
            meta = meta or {}
            paso = pasos.get(carril, self.paso)
            fecha = date.fromisoformat(meta["fecha_llamada"][:10]) if meta.get("fecha_llamada") else None
            try:
                g = genesys.descargar(ident, carpeta_runtime("genesys", carril.lower()), fecha)
                datos = {"duracion_seg": g.duracion_seg, "archivo": g.ruta.name, "genesys": g.detalle}
                db.ejecutar("UPDATE llamada SET estado = 'descargada', audio = %s, "
                            "resultado = coalesce(resultado, '{}'::jsonb) || %s::jsonb WHERE id = %s",
                            (str(g.ruta), json.dumps(datos, ensure_ascii=False), id_llamada))
                repo.marcar_paso(trabajo_id, paso, "hecho", {"duracion_seg": g.duracion_seg})
                self.ctx.resumen["procesados"] += 1
            except LlamadaNoDisponible as exc:
                db.ejecutar("UPDATE llamada SET estado = 'bloqueada', "
                            "resultado = coalesce(resultado, '{}'::jsonb) || %s::jsonb WHERE id = %s",
                            (json.dumps({"llamada": "no", "motivo": exc.motivo}), id_llamada))
                repo.marcar_paso(trabajo_id, paso, "hecho", {"llamada": "no", "motivo": exc.motivo})
                self.log.aviso(exc.evento, exc.mensaje, paso=paso, referencia=orden, evidencia=exc.evidencia)
                self.ctx.resumen.setdefault("sin_llamada", 0)
                self.ctx.resumen["sin_llamada"] += 1
            except PantallaInesperada as exc:
                if exc.corta_ciclo:
                    raise
                db.ejecutar("UPDATE llamada SET estado = 'fallida' WHERE id = %s", (id_llamada,))
                repo.marcar_paso(trabajo_id, paso, "fallido", {"motivo": exc.evento, "evidencia": exc.evidencia})
                self.log.aviso(exc.evento, exc.mensaje, paso=paso, referencia=orden, evidencia=exc.evidencia)
                self.ctx.resumen["excepciones"] += 1
            self.ctx.latir()

    def _abrir_genesys(self):
        """Si Genesys no responde: espera los minutos configurados (5, BA 14-dic), reintenta una vez y,
        si sigue caído, corta para que se escale al supervisor de despacho en turno."""
        try:
            return self.genesys()
        except AppNoDisponible as exc:
            espera = float(self.cfg.obtener("genesys.espera_falla_min", 5))
            self.log.aviso("GENESYS_NO_RESPONDE", f"Se reintenta en {espera:g} min", recurso="GENESYS")
            time.sleep(espera * 60)
            try:
                return self.genesys()
            except AppNoDisponible:
                self.log.error("ESCALAR_SUPERVISOR", "Genesys sigue sin responder: escalar al supervisor de "
                               "despacho en turno", recurso="GENESYS")
                raise exc from None

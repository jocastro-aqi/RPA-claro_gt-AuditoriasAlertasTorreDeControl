"""INT-CIERRE · consolidado del día y correo de cierre (5.8, 6.5). Compartida por los carriles.

Las columnas del consolidado, el asunto y la hoja salen de configuración (cierre.<CARRIL>), así
un formato nuevo es un cambio de parámetro. Origen de cada columna:
  "orden"               n.º de orden del trabajo
  "caso:<Campo>"        campo del caso en Trace (CaseCode, Status, ClosedAt...)
  "respuesta:<Pregunta>" respuesta de un formulario del caso
  "dato:<clave>"        valor que dejaron las piezas en trabajo.datos
"""
from __future__ import annotations

import io
import json

from ..core.errors import ConfiguracionFaltante
from ..drivers.http import campo
from .base import Pieza

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]


def respuesta(caso: dict, pregunta: str):
    for form in campo(caso, "Forms", defecto=[]) or []:
        for f in campo(form, "Fields", "Answers", defecto=[]) or []:
            if (campo(f, "Question", "Name") or "").strip().lower() == pregunta.strip().lower():
                return campo(f, "Answer", "Value")
    return None


def valor_columna(origen: str, orden: str, caso: dict, datos: dict):
    tipo, _, nombre = origen.partition(":")
    if tipo == "orden":
        return orden
    if tipo == "caso":
        return campo(caso, nombre)
    if tipo == "respuesta":
        return respuesta(caso, nombre)
    if tipo == "dato":
        return datos.get(nombre)
    raise ConfiguracionFaltante(f"Origen de columna desconocido: {origen}")


def libro(columnas: list[dict], filas: list[list], hoja: str) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = hoja[:31]
    ws.append([c["columna"] for c in columnas])
    for f in filas:
        ws.append(f)
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


class IntCierre(Pieza):
    paso = "I4-03"

    def ejecutar(self) -> None:
        correo = self.correo()
        for carril in self.carriles():
            cfg = self.cfg.obtener(f"cierre.{carril['codigo']}", None)
            if not cfg or not cfg.get("columnas"):
                raise ConfiguracionFaltante(f"Falta cierre.{carril['codigo']}.columnas (formato del consolidado)")
            trace = self.trace(carril)
            casos = self.ctx.repo.db.consultar(
                "SELECT t.orden, t.datos, c.codigo FROM caso c JOIN trabajo t ON t.id = c.trabajo_id "
                "WHERE t.carril = %s AND t.fecha_operacion = %s AND c.codigo IS NOT NULL ORDER BY t.id",
                (carril["codigo"], self.ctx.fecha))
            filas = []
            for orden, datos, codigo in casos:
                caso = trace.caso(codigo) or {}
                filas.append([valor_columna(c["origen"], orden, caso, datos or {}) for c in cfg["columnas"]])
            fecha = self.ctx.fecha
            variables = {"fecha": f"{fecha:%d-%m-%Y}", "mes": MESES[fecha.month - 1]}
            nombre = cfg.get("archivo", "Consolidado_{fecha}.xlsx").format(**variables)
            destinos = self.ctx.repo.destinatarios(carril["codigo"])
            if not destinos["para"]:
                raise ConfiguracionFaltante(f"El carril {carril['codigo']} no tiene destinatarios (tabla destinatario)")
            correo.enviar_correo(para=destinos["para"], cc=destinos["cc"],
                                 asunto=cfg["asunto"].format(**variables),
                                 html=cfg.get("cuerpo_html", "<p>Consolidado adjunto: {filas} órdenes.</p>")
                                 .format(filas=len(filas), **variables),
                                 adjuntos=[(nombre, libro(cfg["columnas"], filas, cfg.get("hoja", "Consolidado")))])
            self.ctx.resumen[f"cierre_{carril['codigo'].lower()}"] = {"filas": len(filas)}
            self.log.info("CIERRE_ENVIADO", json.dumps({"carril": carril["codigo"], "filas": len(filas)}),
                          paso=self.paso)

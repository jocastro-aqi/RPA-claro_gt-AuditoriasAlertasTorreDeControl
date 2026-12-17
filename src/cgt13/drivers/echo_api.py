"""Veflo Echo, API externa v1 (sección 9 de la guía: recorrido típico de un RPA).

upload → PUT a la URL prefirmada → complete → polling de status → insights por batchId.
El rechazo de un lote es total; 429 significa que el plan se quedó sin minutos.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..core.errors import ApiFallida, AuthRechazada, ConfiguracionFaltante, CuotaAgotada
from ..core.secrets import Secreto
from .http import ClienteHttp, campo


@dataclass(frozen=True)
class Audio:
    ruta: Path
    duracion_seg: float
    fecha_llamada: datetime          # con zona horaria
    external_id: str
    content_type: str = "audio/mpeg"


class EchoApi(ClienteHttp):
    def __init__(self, url_base: str, clave: Secreto, **kw):
        if not url_base:
            raise ConfiguracionFaltante("Falta CGT13_ECHO_URL")
        super().__init__(url_base, recurso="ECHO", **kw)
        self._clave = clave

    def cabeceras(self) -> dict:
        return {"X-Api-Key": self._clave.revelar()}

    def _datos(self, r, operacion: str):
        sobre = r.json() if r.cuerpo else {}
        if 200 <= r.estado < 300:
            return campo(sobre, "data", defecto=sobre)
        mensaje = campo(sobre, "message", defecto="") if isinstance(sobre, dict) else ""
        if r.estado == 401:
            raise AuthRechazada(f"Echo rechazó la llave: {mensaje}", recurso="ECHO")
        if r.estado == 429:
            raise CuotaAgotada("PLAN_MINUTES_EXCEEDED", f"Echo sin minutos en el ciclo: {mensaje}", recurso="ECHO")
        if r.estado == 409:
            raise ConfiguracionFaltante(f"Echo: capacidad no incluida en el plan ({mensaje})")
        raise ApiFallida(f"Echo respondió HTTP {r.estado} en {operacion}: {mensaje}", estado_http=r.estado,
                         recurso="ECHO")

    def yo(self) -> dict:
        return self._datos(self.enviar("GET", "/Integration/me"), "me")

    def cargar(self, analisis_id: str, audios: list[Audio], *, idioma_id: int | None = None,
               origen_fecha: str = "metadata") -> str:
        """Un lote con todos los audios. Devuelve el batchId."""
        if any(a.fecha_llamada.tzinfo is None for a in audios):
            raise ValueError("callDateTime debe llevar zona horaria")
        cuerpo = {"segmentAnalysisID": analisis_id, "files": [{
            "fileName": a.ruta.name, "size": a.ruta.stat().st_size, "contentType": a.content_type,
            "durationSeconds": round(a.duracion_seg, 2), "callDateTime": a.fecha_llamada.isoformat(),
            "callDateTimeOrigin": origen_fecha, "externalId": a.external_id[:100]} for a in audios]}
        if idioma_id is not None:
            cuerpo["languageID"] = idioma_id
        datos = self._datos(self.enviar("POST", "/Integration/upload", json_cuerpo=cuerpo, reintentar_429=False),
                            "upload")
        batch = campo(datos, "batchId")
        urls = {campo(u, "fileName"): campo(u, "url") for u in campo(datos, "urls", defecto=[])}
        estados = []
        for a in audios:
            r = self._t("PUT", urls[a.ruta.name], {"Content-Type": a.content_type}, a.ruta.read_bytes(), self.timeout)
            estados.append({"fileName": a.ruta.name, "status": "success" if 200 <= r.estado < 300 else "failed"})
        self._datos(self.enviar("POST", f"/Integration/batch/{batch}/complete", json_cuerpo=estados), "complete")
        return batch

    def estado(self, batch_id: str) -> dict:
        return self._datos(self.enviar("GET", f"/Integration/batch/{batch_id}/status"), "status")

    def esperar(self, batch_id: str, *, cada_seg: float, max_min: float, reloj=time.monotonic) -> dict:
        """Polling hasta Completed o Failed (no hay webhook)."""
        limite = reloj() + max_min * 60
        while True:
            e = self.estado(batch_id)
            if campo(e, "statusAnalysis") in ("Completed", "Failed"):
                return e
            if reloj() >= limite:
                raise ApiFallida(f"El lote {batch_id} no terminó en {max_min} min", recurso="ECHO")
            self._dormir(cada_seg)

    def resultados(self, batch_id: str, *, dias: int = 2) -> list[dict]:
        """/insights por batchId. from/to son obligatorios: se usa una ventana alrededor de hoy."""
        ahora = datetime.now(timezone.utc)
        consulta = {"batchId": batch_id, "from": (ahora - timedelta(days=dias)).isoformat(),
                    "to": (ahora + timedelta(hours=1)).isoformat(), "limit": 1000}
        datos = self._datos(self.enviar("GET", "/Integration/insights", consulta=consulta), "insights")
        return list(campo(datos, "items", defecto=[]) or [])

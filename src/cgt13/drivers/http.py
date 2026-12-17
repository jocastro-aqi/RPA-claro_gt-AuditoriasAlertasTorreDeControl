"""Transporte HTTP mínimo (urllib). Se inyecta un doble en las pruebas."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass

from ..core.errors import ApiFallida

AGENTE = "cgt13-rpa"


@dataclass
class Respuesta:
    estado: int
    cabeceras: dict
    cuerpo: bytes

    def json(self):
        return json.loads(self.cuerpo or b"{}")


def transporte_urllib(metodo: str, url: str, cabeceras: dict, cuerpo: bytes | None, timeout: float) -> Respuesta:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers={"User-Agent": AGENTE, **cabeceras})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Respuesta(r.status, dict(r.headers), r.read())
    except urllib.error.HTTPError as exc:
        return Respuesta(exc.code, dict(exc.headers or {}), exc.read() or b"")


class ClienteHttp:
    def __init__(self, url_base: str, *, recurso: str, timeout: float = 30.0, transporte=None, dormir=time.sleep,
                 max_429: int = 3, max_espera_429: float = 30.0):
        self.url_base = url_base.rstrip("/")
        self.recurso, self.timeout = recurso, timeout
        self._t, self._dormir = transporte or transporte_urllib, dormir
        self.max_429, self.max_espera_429 = max_429, max_espera_429

    def cabeceras(self) -> dict:
        return {}

    def url(self, ruta: str, consulta: dict | None = None) -> str:
        q = urllib.parse.urlencode({k: v for k, v in (consulta or {}).items() if v is not None})
        destino = ruta if ruta.startswith("http") else f"{self.url_base}{ruta}"
        return destino + (f"?{q}" if q else "")

    def enviar(self, metodo: str, ruta: str, *, consulta=None, json_cuerpo=None, cuerpo: bytes | None = None,
               tipo: str | None = None, extra: dict | None = None, reintentar_429: bool = True) -> Respuesta:
        cab = {"Accept": "application/json", **self.cabeceras(), **(extra or {})}
        if json_cuerpo is not None:
            cuerpo, tipo = json.dumps(json_cuerpo, ensure_ascii=False).encode("utf-8"), "application/json"
        if tipo:
            cab["Content-Type"] = tipo
        for intento in range(self.max_429 + 1):
            try:
                r = self._t(metodo, self.url(ruta, consulta), cab, cuerpo, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise ApiFallida(f"{self.recurso} no respondió: {type(exc).__name__}", recurso=self.recurso) from None
            if r.estado == 429 and reintentar_429 and intento < self.max_429:
                self._dormir(min(float(r.cabeceras.get("Retry-After") or 5), self.max_espera_429))
                continue
            return r
        return r


def multipart(campos: dict[str, str]) -> tuple[bytes, str]:
    limite = uuid.uuid4().hex
    partes = []
    for k, v in campos.items():
        partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n')
    partes.append(f"--{limite}--\r\n")
    return "".join(partes).encode("utf-8"), f"multipart/form-data; boundary={limite}"


def campo(d, *nombres, defecto=None):
    """Lee un campo sin distinguir mayúsculas: las API mezclan estilos (CaseCode, caseCode)."""
    if not isinstance(d, dict):
        return defecto
    minus = {str(k).lower(): v for k, v in d.items()}
    for n in nombres:
        if n.lower() in minus:
            return minus[n.lower()]
    return defecto

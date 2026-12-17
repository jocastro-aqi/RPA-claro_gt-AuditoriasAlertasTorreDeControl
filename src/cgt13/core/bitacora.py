"""Bitácora: JSONL local siempre (también sin BD) y tabla cgt13.evento cuando hay BD.

Nunca recibe contraseñas ni datos personales: solo alias, n.º de orden y códigos de caso.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .config import ruta_proyecto


def carpeta_runtime(*partes: str) -> Path:
    base = ruta_proyecto(os.environ.get("CGT13_RUNTIME_DIR", "runtime"))
    ruta = base.joinpath(*partes)
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


class Bitacora:
    def __init__(self, pieza: str, id_ejecucion: str, repositorio=None):
        self.pieza, self.id_ejecucion, self.repo = pieza, id_ejecucion, repositorio
        self._archivo = carpeta_runtime("logs") / f"{datetime.now():%Y-%m-%d}_{pieza}.jsonl"

    def registrar(self, nivel: str, evento: str, mensaje: str = "", *, paso: str = "", recurso: str = "",
                  referencia: str = "", **datos) -> None:
        fila = {"ejecucion_id": self.id_ejecucion, "pieza": self.pieza, "nivel": nivel, "evento": evento,
                "paso": paso, "recurso": recurso, "referencia": referencia, "mensaje": mensaje, "datos": datos}
        with self._archivo.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **fila},
                               ensure_ascii=False, default=str) + "\n")
        if self.repo is not None:
            try:
                self.repo.registrar_evento(fila)
            except Exception:
                pass                                   # el JSONL ya la tiene

    def info(self, evento, mensaje="", **kw):
        self.registrar("INFO", evento, mensaje, **kw)

    def aviso(self, evento, mensaje="", **kw):
        self.registrar("AVISO", evento, mensaje, **kw)

    def error(self, evento, mensaje="", **kw):
        self.registrar("ERROR", evento, mensaje, **kw)


def guardar_evidencia(pieza: str, nombre: str, *, texto: str | None = None, png: bytes | None = None) -> str:
    """Guarda lo que mostraba la pantalla al fallar. Queda en runtime/evidencias/AAAA-MM-DD."""
    carpeta = carpeta_runtime("evidencias", f"{datetime.now():%Y-%m-%d}")
    base = carpeta / f"{datetime.now():%H%M%S}_{pieza}_{nombre}"
    if texto is not None:
        base.with_suffix(".txt").write_text(texto, encoding="utf-8")
    if png is not None:
        base.with_suffix(".png").write_bytes(png)
    return str(base)

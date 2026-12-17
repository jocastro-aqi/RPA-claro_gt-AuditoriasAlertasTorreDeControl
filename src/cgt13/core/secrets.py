"""Secretos y credenciales. Las contraseñas nunca se imprimen ni van al log."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import SecretoNoDisponible

PREFIJO = "CGT13_SECRET_"


class Secreto:
    __slots__ = ("_valor",)

    def __init__(self, valor: str):
        self._valor = valor

    def revelar(self) -> str:
        return self._valor

    def __repr__(self) -> str:
        return "Secreto(****)"

    __str__ = __repr__


@dataclass(frozen=True)
class Credencial:
    alias: str            # lo único que va al log
    usuario: str
    contrasena: Secreto


def cargar_env_local(ruta: Path) -> None:
    """KEY=VALUE de .env.local sin pisar variables ya definidas (tolera BOM)."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            os.environ.setdefault(k.strip(), v.split(" #", 1)[0].strip())


def _clave(alias: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", alias.upper())


class SecretosEntorno:
    """CGT13_SECRET_<ALIAS>_USER / _PASSWORD / _KEY. Reemplazable por un cliente de bóveda
    con la misma interfaz (credencial, clave)."""

    def __init__(self, entorno: dict | None = None):
        self._env = entorno if entorno is not None else os.environ

    def _leer(self, nombre: str) -> str:
        valor = self._env.get(nombre, "")
        if not valor:
            raise SecretoNoDisponible(f"Secreto no configurado: {nombre}")
        return valor

    def credencial(self, alias: str) -> Credencial:
        base = PREFIJO + _clave(alias)
        return Credencial(alias, self._leer(f"{base}_USER"), Secreto(self._leer(f"{base}_PASSWORD")))

    def clave(self, alias: str, sufijo: str = "KEY") -> Secreto:
        return Secreto(self._leer(f"{PREFIJO}{_clave(alias)}_{sufijo}"))

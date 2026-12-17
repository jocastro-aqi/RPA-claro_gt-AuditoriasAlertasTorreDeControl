"""Configuración en capas: config/defaults.json < parámetros de BD (global < carril < pieza).

Una clave con puntos ('trace.corte.valor_resultado') navega el árbol. Una fila de BD con esa
clave reemplaza el valor sin desplegar código.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from .errors import ConfiguracionFaltante

RAIZ = Path(__file__).resolve().parents[3]          # carpeta cgt13_rpa
_FALTA = object()
_ORDEN_AMBITO = {"global": 0, "carril": 1, "pieza": 2}


def ruta_proyecto(relativa: str | Path) -> Path:
    p = Path(relativa)
    return p if p.is_absolute() else RAIZ / p


def leer_json(relativa: str | Path) -> dict:
    ruta = ruta_proyecto(relativa)
    if not ruta.exists():
        raise ConfiguracionFaltante(f"No existe el archivo de configuración {ruta}")
    return json.loads(ruta.read_text(encoding="utf-8"))


def _poner(arbol: dict, clave: str, valor) -> None:
    partes = clave.split(".")
    nodo = arbol
    for p in partes[:-1]:
        if not isinstance(nodo.get(p), dict):
            nodo[p] = {}
        nodo = nodo[p]
    nodo[partes[-1]] = valor


class Config:
    def __init__(self, arbol: dict, *, pieza: str = "", carril: str = ""):
        self._arbol, self.pieza, self.carril = arbol, pieza, carril

    @classmethod
    def cargar(cls, filas_bd=(), *, pieza: str = "", carril: str = "",
               archivo: str | Path = "config/defaults.json") -> "Config":
        """filas_bd: iterable de (clave, ambito, ambito_codigo, valor) de v_parametro_vigente."""
        arbol = copy.deepcopy(leer_json(archivo))
        aplicables = [f for f in filas_bd
                      if f[1] == "global"
                      or (f[1] == "carril" and f[2] == carril)
                      or (f[1] == "pieza" and f[2] == pieza)]
        for clave, ambito, _, valor in sorted(aplicables, key=lambda f: _ORDEN_AMBITO[f[1]]):
            _poner(arbol, clave, json.loads(valor) if isinstance(valor, str) else valor)
        return cls(arbol, pieza=pieza, carril=carril)

    def obtener(self, clave: str, defecto=_FALTA):
        nodo = self._arbol
        for p in clave.split("."):
            if not isinstance(nodo, dict) or p not in nodo:
                if defecto is _FALTA:
                    raise ConfiguracionFaltante(f"Falta el parámetro {clave}")
                return defecto
            nodo = nodo[p]
        return nodo

    def para(self, *, pieza: str | None = None, carril: str | None = None) -> "Config":
        return Config(self._arbol, pieza=pieza or self.pieza, carril=carril or self.carril)


def entorno(nombre: str, defecto: str | None = None) -> str:
    valor = os.environ.get(nombre, defecto)
    if valor in (None, ""):
        raise ConfiguracionFaltante(f"Falta la variable de entorno {nombre}")
    return valor

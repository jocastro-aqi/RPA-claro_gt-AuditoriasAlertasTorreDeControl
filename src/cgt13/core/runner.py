"""Arnés común: BD → configuración → ¿pieza activa? → ejecutar → limpiezas siempre.

Códigos de salida: 0 ok · 1 error · 2 sin BD (no se toca ningún aplicativo) · 3 pieza apagada.
"""
from __future__ import annotations

import importlib
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .bitacora import Bitacora
from .config import Config
from .db import BaseDatos, ParametrosBd, Repositorio
from .errors import BdNoDisponible, Cgt13Error, ConfiguracionFaltante, SesionTomada
from .secrets import SecretosEntorno


class Contexto:
    """Lo que recibe cada pieza: configuración, repositorio, secretos, bitácora y limpiezas."""

    def __init__(self, *, pieza: str, carril: str | None, config: Config, repo, secretos, bitacora,
                 fecha_operacion: date, id_ejecucion: str):
        self.pieza, self.carril, self.config = pieza, carril, config
        self.repo, self.secretos, self.log = repo, secretos, bitacora
        self.fecha, self.id_ejecucion = fecha_operacion, id_ejecucion
        self._limpiezas: list = []
        self._prestados: list[str] = []
        self.resumen: dict = {"procesados": 0, "excepciones": 0}

    def latir(self) -> None:
        if self.repo is None:
            return
        for alias in self._prestados:
            try:
                self.repo.latir_sesion(alias, self.id_ejecucion)
            except Exception:
                pass

    def al_terminar(self, fn) -> None:
        self._limpiezas.append(fn)

    def limpiar(self) -> None:
        while self._limpiezas:
            try:
                self._limpiezas.pop()()
            except Exception as exc:                 # una limpieza fallida no tapa el resultado
                self.log.aviso("LIMPIEZA_FALLIDA", type(exc).__name__)

    def credencial(self, recurso: str):
        """Usuario de servicio de esta pieza en un aplicativo. En monosesión lo toma en préstamo."""
        alias = (self.repo.alias_credencial(self.pieza, recurso) if self.repo else None) \
            or self.config.obtener(f"credenciales.{self.pieza}.{recurso}")
        cred = self.secretos.credencial(alias)
        if self.repo is not None:
            if not self.repo.tomar_sesion(alias, self.id_ejecucion, self.pieza):
                raise SesionTomada(f"{alias} está en uso por otra pieza", recurso=recurso)
            self._prestados.append(alias)
            self.al_terminar(lambda: self.repo.liberar_sesion(alias, self.id_ejecucion))
        return cred


def cargar_clase(ruta: str):
    modulo, _, clase = ruta.partition(":")
    return getattr(importlib.import_module(modulo), clase)


def ejecutar(codigo_pieza: str, *, carril: str | None = None, fecha: date | None = None,
             forzar: bool = False, secretos=None) -> int:
    id_ejecucion = str(uuid.uuid4())
    secretos = secretos or SecretosEntorno()
    log = Bitacora(codigo_pieza, id_ejecucion)
    try:
        db = BaseDatos(ParametrosBd.desde_entorno(), codigo_pieza)
        repo = Repositorio(db)
        meta = repo.pieza(codigo_pieza)
        filas = repo.parametros()
    except (BdNoDisponible, ConfiguracionFaltante) as exc:
        log.error(exc.evento, exc.mensaje)
        return 2
    if meta is None:
        log.error("PIEZA_DESCONOCIDA", codigo_pieza)
        return 1
    carril = carril or meta["carril"]
    config = Config.cargar(filas, pieza=codigo_pieza, carril=carril or "")
    zona = ZoneInfo(config.obtener("operacion.zona_horaria"))
    fecha = fecha or datetime.now(zona).date()
    log = Bitacora(codigo_pieza, id_ejecucion, repo)
    if not meta["activa"] and not forzar:
        log.info("PIEZA_APAGADA", f"{codigo_pieza} está apagada (etapa {meta['etapa']})")
        return 3

    repo.abrir_ejecucion(id_ejecucion, codigo_pieza, carril, fecha)
    ctx = Contexto(pieza=codigo_pieza, carril=carril, config=config, repo=repo, secretos=secretos,
                   bitacora=log, fecha_operacion=fecha, id_ejecucion=id_ejecucion)
    estado, codigo = "ok", 0
    try:
        cargar_clase(meta["clase"])(ctx).ejecutar()
    except Cgt13Error as exc:
        log.error(exc.evento, exc.mensaje, paso=exc.paso, recurso=exc.recurso, evidencia=exc.evidencia)
        estado, codigo = "error", 1
    except Exception as exc:
        log.error("ERROR_NO_CONTROLADO", f"{type(exc).__name__}: {exc}")
        estado, codigo = "error", 1
    finally:
        ctx.limpiar()
        try:
            repo.cerrar_ejecucion(id_ejecucion, estado, ctx.resumen)
        finally:
            db.cerrar()
    return codigo

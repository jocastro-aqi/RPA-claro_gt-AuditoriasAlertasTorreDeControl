"""Base de las piezas: fábricas de drivers y el ciclo estándar por orden."""
from __future__ import annotations

import os

from ..core.bitacora import guardar_evidencia
from ..core.errors import ExcepcionNegocio, PantallaInesperada
from ..core.reintentos import con_reintentos


class Pieza:
    paso = ""                       # código del paso que marca cada trabajo terminado

    def __init__(self, ctx):
        self.ctx, self.cfg, self.log = ctx, ctx.config, ctx.log

    def ejecutar(self) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------------ fábricas
    def evidencia(self, nombre, **kw) -> str:
        return guardar_evidencia(self.ctx.pieza, nombre, **kw)

    def reintentar(self, fn):
        return con_reintentos(fn, veces=int(self.cfg.obtener("reintentos.veces")),
                              espera_base=float(self.cfg.obtener("reintentos.espera_base_seg")),
                              al_reintentar=lambda n, e: self.log.aviso("REINTENTO", e.mensaje, recurso=e.recurso,
                                                                        intento=n))

    def pisa(self):
        """Abre PISA con el usuario de servicio de la pieza y registra el cierre."""
        from ..drivers.pisa import driver_desde_config
        cred = self.ctx.credencial("PISA")
        pisa = driver_desde_config(self.cfg, guardar_evidencia=self.evidencia,
                                   al_aviso_vencimiento=lambda d: self.log.aviso(
                                       "CONTRASENA_POR_VENCER", f"{cred.alias} vence en {d} días", recurso="PISA"))
        self.ctx.al_terminar(pisa.cerrar_sesion)
        self.reintentar(lambda: pisa.iniciar_sesion(cred))
        return pisa

    def eta(self):
        from ..core.config import entorno
        from ..drivers.eta import driver_desde_config
        cred = self.ctx.credencial("ETA")
        eta = driver_desde_config(self.cfg, entorno("CGT13_ETA_URL"), guardar_evidencia=self.evidencia)
        self.ctx.al_terminar(eta.cerrar_sesion)
        self.reintentar(lambda: eta.iniciar_sesion(cred))
        return eta

    def genesys(self):
        """Genesys por interfaz (usuario de servicio en préstamo) o por API, según genesys.modo."""
        from ..drivers.genesys import driver_desde_config
        modo_ui = self.cfg.obtener("genesys.modo") == "ui"
        cred = self.ctx.credencial("GENESYS") if modo_ui else None
        alias = cred.alias if cred else "genesys-api"
        g = driver_desde_config(self.cfg, self.ctx.secretos, alias, url_portal=os.environ.get("CGT13_GENESYS_URL", ""),
                                region=os.environ.get("CGT13_GENESYS_REGION", ""), guardar_evidencia=self.evidencia)
        self.ctx.al_terminar(g.cerrar_sesion)
        self.reintentar(lambda: g.iniciar_sesion(cred))
        return g

    def trace(self, carril: dict):
        from ..drivers.trace_api import TraceApi
        return TraceApi(os.environ.get("CGT13_TRACE_URL", ""), self.ctx.secretos.clave(carril["trace_clave"]),
                        self.cfg.obtener("trace.rutas"), timeout=float(self.cfg.obtener("trace.timeout_seg")),
                        max_429=int(self.cfg.obtener("trace.max_reintentos_429")),
                        max_espera_429=float(self.cfg.obtener("trace.max_espera_429_seg")))

    def echo(self):
        from ..drivers.echo_api import EchoApi
        return EchoApi(os.environ.get("CGT13_ECHO_URL", ""), self.ctx.secretos.clave("echo"),
                       timeout=float(self.cfg.obtener("echo.timeout_seg")))

    def correo(self):
        from ..drivers.correo_graph import CorreoGraph
        s = self.ctx.secretos
        return CorreoGraph(self.cfg.obtener("correo.graph_url"), self.cfg.obtener("correo.buzon"),
                           tenant=s.clave("graph", "TENANT"), cliente=s.clave("graph", "CLIENT_ID"),
                           secreto=s.clave("graph", "CLIENT_SECRET"))

    def carriles(self) -> list[dict]:
        todos = self.ctx.repo.carriles()
        return [c for c in todos if not self.ctx.carril or c["codigo"] == self.ctx.carril]

    # ------------------------------------------------------------------ ciclo por orden
    def por_cada_trabajo(self, carril: str, procesar, *, al_fallar_pantalla=None) -> None:
        """Ejecuta procesar(trabajo_id, orden, datos) -> dict para cada trabajo sin el paso hecho.
        Excepción de negocio o pantalla: la orden pasa a excepción y sigue la siguiente.
        Errores que cortan el ciclo (sin red, credencial, sesión tomada): se propagan."""
        repo = self.ctx.repo
        for trabajo_id, orden, datos in repo.trabajos(carril, self.ctx.fecha, sin_paso=self.paso):
            try:
                resultado = procesar(trabajo_id, orden, datos or {})
                repo.fusionar_datos(trabajo_id, resultado, estado="en_proceso")
                repo.marcar_paso(trabajo_id, self.paso, "hecho", {"claves": sorted(resultado)})
                self.ctx.resumen["procesados"] += 1
            except (ExcepcionNegocio, PantallaInesperada) as exc:
                if exc.corta_ciclo:
                    raise
                motivo = getattr(exc, "motivo", exc.evento)
                repo.marcar_paso(trabajo_id, self.paso, "fallido", {"motivo": motivo, "evidencia": exc.evidencia})
                repo.fusionar_datos(trabajo_id, {}, estado="excepcion", motivo=exc.mensaje)
                self.log.aviso(exc.evento, exc.mensaje, paso=self.paso, referencia=orden, evidencia=exc.evidencia)
                self.ctx.resumen["excepciones"] += 1
                if al_fallar_pantalla:
                    al_fallar_pantalla()
            self.ctx.latir()                         # mantiene el préstamo del usuario de servicio

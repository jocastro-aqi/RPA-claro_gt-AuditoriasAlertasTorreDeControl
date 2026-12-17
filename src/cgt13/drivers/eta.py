"""ETA (Oracle Field Service) con Playwright sobre Edge. Solo lectura.

Monosesión: si el usuario ya tiene sesión, ETA muestra "Se ha superado el número máximo de
sesiones" y el robot NO suprime la otra sesión salvo configuración expresa.
Selectores, textos y botones prohibidos en config/eta.json.
"""
from __future__ import annotations

import csv
import functools
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..core.config import leer_json
from ..core.errors import (AppNoDisponible, AuthRechazada, CambioContrasenaRequerido, Cgt13Error,
                           PantallaInesperada, SesionTomada)
from ..core.reintentos import hay_conexion
from ..core.secrets import Credencial
from ..core.texto import contiene_alguna, normalizar, solo_digitos


def clasificar_login(texto_pagina: str, marcadores: dict, cred: Credencial) -> None:
    texto = normalizar(texto_pagina)
    recurso = f"ETA · {cred.alias}"
    if contiene_alguna(texto, marcadores["auth_rechazada"]):
        raise AuthRechazada(f"ETA rechazó a {cred.alias}", recurso=recurso)
    if contiene_alguna(texto, marcadores["cambio_requerido"]):
        raise CambioContrasenaRequerido(f"ETA exige cambiar la contraseña de {cred.alias}", recurso=recurso)
    if contiene_alguna(texto, marcadores["sesion_tomada"]):
        raise SesionTomada(f"{cred.alias} ya tiene una sesión abierta en ETA", recurso=recurso)


@dataclass(frozen=True)
class ExportEta:
    ruta: Path
    columnas: list[str]
    filas: list[dict]


def leer_export(ruta: Path, columnas_esperadas: int | None = None, estado: str | None = None) -> ExportEta:
    """CSV de ETA (UTF-8 con BOM). Valida cantidad de columnas y, si se pide, el estado de todas las filas."""
    with ruta.open(encoding="utf-8-sig", newline="") as f:
        lector = csv.DictReader(f)
        filas = list(lector)
        columnas = lector.fieldnames or []
    if columnas_esperadas and len(columnas) != columnas_esperadas:
        raise PantallaInesperada(f"El export de ETA trae {len(columnas)} columnas y se esperaban {columnas_esperadas}",
                                 recurso="ETA")
    if estado:
        col = next((c for c in columnas if normalizar(c) == "ESTADO"), None)
        otras = [f for f in filas if col and normalizar(f[col]) != normalizar(estado)]
        if col is None or otras:
            raise PantallaInesperada(f"El export de ETA trae filas que no están en estado {estado}", recurso="ETA")
    return ExportEta(ruta, columnas, filas)


def _controlado(metodo):
    """Convierte fallas de Playwright en errores propios, con captura de pantalla."""
    @functools.wraps(metodo)
    def envoltura(self, *a, **kw):
        try:
            return metodo(self, *a, **kw)
        except Cgt13Error:
            raise
        except Exception as exc:
            if not self._hay_red():
                raise AppNoDisponible("Sin conexión con ETA", recurso="ETA") from None
            raise PantallaInesperada(f"ETA: {type(exc).__name__} en {metodo.__name__}", recurso="ETA",
                                     evidencia=self._evidencia(metodo.__name__)) from None
    return envoltura


class EtaDriver:
    def __init__(self, url_base: str, definicion: dict | None = None, *, carpeta_descargas: Path | None = None,
                 headless: bool = False, canal: str = "msedge", timeout_ms: int = 60_000,
                 suprimir_sesion_antigua: bool = False, guardar_evidencia=None):
        self.url_base = url_base.rstrip("/") + "/"
        self.d = definicion or leer_json("config/eta.json")
        self.sel = self.d["selectores"]
        self.carpeta_descargas = Path(carpeta_descargas or "runtime/eta")
        self.headless, self.canal, self.timeout_ms = headless, canal, timeout_ms
        self.suprimir_sesion_antigua, self.guardar_evidencia = suprimir_sesion_antigua, guardar_evidencia
        self.abierta = False
        self._pw = self._nav = self._ctx = self.page = None

    # ------------------------------------------------------------------ utilidades
    def _hay_red(self) -> bool:
        u = urlparse(self.url_base)
        return hay_conexion(u.hostname or "", u.port or 443)

    def _evidencia(self, nombre: str) -> str:
        if not (self.guardar_evidencia and self.page):
            return ""
        try:
            return self.guardar_evidencia(f"eta_{nombre}", png=self.page.screenshot(full_page=True))
        except Exception:
            return ""

    def _texto(self) -> str:
        return self.page.locator("body").inner_text()

    def _en_consola(self) -> bool:
        return self.page.title().startswith(self.d["titulo_consola"])

    def _clic(self, locator) -> None:
        """Clic de solo lectura: rechaza los botones de la lista prohibida."""
        etiqueta = normalizar(f"{locator.get_attribute('aria-label') or ''} {locator.inner_text() or ''}")
        if any(normalizar(b) == etiqueta.strip() for b in self.d["botones_prohibidos"]):
            raise PantallaInesperada(f"Clic bloqueado en un botón que modifica ETA: {etiqueta}", recurso="ETA")
        locator.click()

    # ------------------------------------------------------------------ sesión
    @_controlado
    def iniciar_sesion(self, cred: Credencial) -> None:
        if not self._hay_red():
            raise AppNoDisponible("Sin conexión con ETA", recurso="ETA")
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._nav = self._pw.chromium.launch(channel=self.canal, headless=self.headless)
        self._ctx = self._nav.new_context(accept_downloads=True, locale="es-GT",
                                          viewport={"width": 1400, "height": 900})
        self._ctx.set_default_timeout(self.timeout_ms)
        self.page = self._ctx.new_page()
        self.abierta = True
        self.page.goto(self.url_base, wait_until="domcontentloaded")
        self.page.wait_for_selector(self.sel["usuario"], state="visible")
        self._enviar_credenciales(cred)
        if not self._en_consola() and contiene_alguna(normalizar(self._texto()),
                                                      self.d["marcadores_login"]["sesion_tomada"]):
            if not self.suprimir_sesion_antigua:
                raise SesionTomada(f"{cred.alias} ya tiene una sesión abierta en ETA", recurso="ETA")
            self.page.check(self.sel["suprimir_sesion"], force=True)
            self._enviar_credenciales(cred)
        if not self._en_consola():
            clasificar_login(self._texto(), self.d["marcadores_login"], cred)
            raise PantallaInesperada("ETA no mostró la Consola de despacho tras el inicio de sesión", recurso="ETA",
                                     evidencia=self._evidencia("login"))

    def _enviar_credenciales(self, cred: Credencial) -> None:
        self.page.fill(self.sel["usuario"], cred.usuario)
        self.page.fill(self.sel["clave"], cred.contrasena.revelar())
        self.page.click(self.sel["iniciar"])
        todos = [m for lista in self.d["marcadores_login"].values() for m in lista]
        limite = time.monotonic() + self.timeout_ms / 1000
        while time.monotonic() < limite:
            if self._en_consola() or contiene_alguna(normalizar(self._texto()), todos):
                return
            time.sleep(0.5)

    def cerrar_sesion(self) -> None:
        """Menú de usuario → Cerrar sesión. Siempre cierra el navegador."""
        if not self.abierta:
            return
        try:
            menu = self.page.locator(self.sel["menu_usuario"]).locator("visible=true")
            if menu.count():
                menu.first.click()
                self.page.locator(self.sel["cerrar_sesion"]).filter(
                    has_text=re.compile(r"^\s*Cerrar sesi[oó]n\s*$")).first.click()
                self.page.wait_for_selector(self.sel["usuario"], state="visible", timeout=30_000)
        except Exception:
            pass
        finally:
            for cerrar in (lambda: self._ctx.close(), lambda: self._nav.close(), lambda: self._pw.stop()):
                try:
                    cerrar()
                except Exception:
                    pass
            self._pw = self._nav = self._ctx = self.page = None
            self.abierta = False

    # ------------------------------------------------------------------ export (S1-02)
    @_controlado
    def exportar(self, destino: Path, *, filtro: str, dias_atras: int = 1, columnas: int | None = None,
                 estado: str | None = None) -> ExportEta:
        """Vista → filtro + 'Todos los datos de hijos' → Aplicar → fecha → Acciones → Exportar."""
        if not self._en_consola():
            self.page.locator(self.sel["nav_consola"]).first.click()
        for _ in range(dias_atras):
            self.page.locator(self.sel["dia_anterior"]).locator("visible=true").first.click()
        self.page.locator(self.sel["vista"]).locator("visible=true").first.click()
        dialogo = self.page.locator(self.sel["vista_dialogo"])
        dialogo.locator(self.sel["vista_filtro_abrir"]).first.click()
        self.page.locator(self.sel["vista_opciones"]).filter(has_text=filtro).first.click()
        hijos = dialogo.locator(self.sel["vista_hijos"]).first
        if not hijos.is_checked():
            hijos.check(force=True)
        dialogo.locator(self.sel["vista_aplicar"]).first.click()
        self.page.wait_for_load_state("networkidle")
        self._clic(self.page.locator(self.sel["acciones"]).locator("visible=true").first)
        destino.parent.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download(timeout=self.timeout_ms) as descarga:
            self._clic(self.page.locator(self.sel["exportar"]).locator("visible=true").first)
        descarga.value.save_as(str(destino))
        self.page.keyboard.press("Escape")
        return leer_export(destino, columnas, estado)

    # ------------------------------------------------------------------ detalle (S2-06)
    @_controlado
    def detalle_actividad(self, numero_orden: str, campos: list[str] | None = None) -> dict[str, str]:
        """Busca la orden (sin prefijo PISAOS) y lee del detalle los campos con etiqueta.

        Pendiente de validar con captura: elegir la fila celeste del día auditado (RS-09)
        cuando la búsqueda devuelve varias actividades de la misma orden.
        """
        numero = solo_digitos(numero_orden)
        self.page.keyboard.press("Escape")
        caja = self.page.locator(self.sel["buscar_texto"]).locator("visible=true")
        if not caja.count():
            self.page.locator(self.sel["buscar_abrir"]).first.click()
            caja = self.page.locator(self.sel["buscar_texto"]).locator("visible=true")
        caja.first.fill(numero)
        caja.first.press("Enter")
        resultado = self.page.locator(self.sel["resultado"]).filter(has_text=numero).first
        resultado.wait_for(state="visible")
        resultado.click()
        self.page.wait_for_function(f"document.title.startsWith({self.d['titulo_detalle']!r})")
        texto = self._texto()
        salida = {}
        for etiqueta in campos or self.d["campos_detalle"]:
            m = re.search(rf"{re.escape(etiqueta)}\s*\n\s*(.+)", texto)
            if m:
                salida[etiqueta] = m.group(1).strip()
        self.page.go_back()
        return salida


def driver_desde_config(config, url: str, **kw) -> EtaDriver:
    from ..core.bitacora import carpeta_runtime
    return EtaDriver(url, leer_json(config.obtener("eta.archivo_selectores")),
                     carpeta_descargas=carpeta_runtime("eta"),
                     headless=bool(config.obtener("eta.headless")), canal=config.obtener("eta.canal"),
                     timeout_ms=int(config.obtener("eta.timeout_ms")),
                     suprimir_sesion_antigua=bool(config.obtener("eta.suprimir_sesion_antigua")), **kw)

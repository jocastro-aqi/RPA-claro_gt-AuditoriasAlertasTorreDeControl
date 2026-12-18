"""Genesys Cloud (RPA-03): buscar la grabación de una interacción y bajarla en MP3. Solo lectura.

Dos implementaciones con la misma interfaz (iniciar_sesion / descargar / cerrar_sesion):
  GenesysUi   Playwright sobre Edge. Entra por el portal Okta (usuario -> «Contraseña» -> clave ->
              Google Authenticator) y descarga desde «Información de grabación» (Guía 4.2, 15-dic).
  GenesysApi  OAuth client credentials + batch de grabaciones. Si TI la habilita, RPA-03 deja de
              ser RPA (DEP-13); se elige con genesys.modo = "api" sin tocar las piezas.

Llamada de un asesor de Guatemala o grabación inexistente -> LlamadaNoDisponible (el campo es «no»).
Selectores y textos en config/genesys.json.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import re
import struct
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlparse

from ..core.config import leer_json
from ..core.errors import (AppNoDisponible, ApiFallida, AuthRechazada, CambioContrasenaRequerido, Cgt13Error,
                           ConfiguracionFaltante, CuentaBloqueada, LlamadaNoDisponible, MfaRequerido,
                           PantallaInesperada)
from ..core.reintentos import hay_conexion
from ..core.secrets import Credencial, Secreto
from ..core.texto import contiene_alguna, normalizar
from .http import ClienteHttp, campo

RECURSO = "GENESYS"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


# ---------------------------------------------------------------------- utilidades puras
def id_interaccion(valor: str) -> str:
    """Acepta el ID suelto o el enlace de Genesys que viene en el memo de PISA."""
    m = UUID.search(valor or "")
    if not m:
        raise LlamadaNoDisponible("SIN_ID_LLAMADA", f"No hay un ID de interacción válido en «{(valor or '')[:60]}»")
    return m.group(0).lower()


def id_desde_memo(memo: str, etiqueta: str) -> str | None:
    """Primer ID de interacción que sigue a la etiqueta en el memo («ID DE CLIENTE:» en suspendidas, D-15).
    Devuelve None si el memo no la trae (RS-11: el campo de llamada es «no»)."""
    texto = memo or ""
    i = normalizar(texto).find(normalizar(etiqueta))
    if i < 0:
        return None
    m = UUID.search(texto, i)
    return m.group(0).lower() if m else None


def totp(semilla_base32: str, instante: float | None = None, digitos: int = 6, periodo: int = 30) -> str:
    """Código de Google Authenticator (RFC 6238) a partir de la semilla que el dueño de la cuenta enrola."""
    limpia = semilla_base32.replace(" ", "").upper()
    clave = base64.b32decode(limpia + "=" * (-len(limpia) % 8))
    contador = int((time.time() if instante is None else instante) // periodo)
    h = hmac.new(clave, struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    codigo = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digitos)
    return str(codigo).zfill(digitos)


_KBPS = {1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],     # MPEG-1 capa III
         2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]}       # MPEG-2/2.5 capa III


def duracion_mp3(datos: bytes) -> float:
    """Duración aproximada de un MP3 de tasa constante (lo que exporta Genesys). Echo la pide al cargar."""
    i = 0
    if datos[:3] == b"ID3" and len(datos) > 10:
        i = 10 + ((datos[6] & 0x7F) << 21 | (datos[7] & 0x7F) << 14 | (datos[8] & 0x7F) << 7 | (datos[9] & 0x7F))
    while i + 4 <= len(datos):
        if datos[i] == 0xFF and (datos[i + 1] & 0xE0) == 0xE0:
            version = (datos[i + 1] >> 3) & 0x03                  # 3 = MPEG-1
            indice = (datos[i + 2] >> 4) & 0x0F
            kbps = _KBPS[1 if version == 3 else 2][indice] if 0 < indice < 15 else 0
            if kbps:
                return round((len(datos) - i) * 8 / (kbps * 1000), 1)
        i += 1
    raise PantallaInesperada("El archivo bajado de Genesys no es un MP3 válido", recurso=RECURSO)


@dataclass
class Grabacion:
    id_interaccion: str
    ruta: Path
    duracion_seg: float
    detalle: dict = field(default_factory=dict)


def clasificar_pantalla(titulo: str, pantallas: dict) -> str:
    """usuario | metodo | clave | mfa | '' (el orden importa: el título de la clave también dice «iniciar sesión»)."""
    t = normalizar(titulo)
    for nombre in ("mfa", "clave", "metodo", "usuario"):
        if t and contiene_alguna(t, pantallas[nombre]):
            return nombre
    return ""


def clasificar_rechazo(texto: str, marcadores: dict, alias: str) -> None:
    t = normalizar(texto)
    if contiene_alguna(t, marcadores["bloqueado"]):
        raise CuentaBloqueada(f"Okta bloqueó la cuenta {alias}", recurso=RECURSO)
    if contiene_alguna(t, marcadores["cambio_requerido"]):
        raise CambioContrasenaRequerido(f"Okta exige cambiar la contraseña de {alias}", recurso=RECURSO)
    if contiene_alguna(t, marcadores["auth_rechazada"]):
        raise AuthRechazada(f"Okta rechazó a {alias}", recurso=RECURSO)


# ---------------------------------------------------------------------- interfaz web
def _controlado(metodo):
    @functools.wraps(metodo)
    def envoltura(self, *a, **kw):
        try:
            return metodo(self, *a, **kw)
        except Cgt13Error:
            raise
        except Exception as exc:
            if not self._hay_red():
                raise AppNoDisponible("Sin conexión con Genesys", recurso=RECURSO) from None
            raise PantallaInesperada(f"Genesys: {type(exc).__name__} en {metodo.__name__}", recurso=RECURSO,
                                     evidencia=self._evidencia(metodo.__name__)) from None
    return envoltura


class GenesysUi:
    def __init__(self, url_portal: str, region: str, definicion: dict | None = None, *, headless: bool = False,
                 canal: str = "msedge", timeout_ms: int = 60_000, mfa: str = "totp", semilla_totp: Secreto | None = None,
                 mfa_manual_seg: int = 180, estado_sesion: Path | None = None, guardar_evidencia=None):
        self.url_portal, self.region = url_portal, region
        self.d = definicion or leer_json("config/genesys.json")
        self.headless, self.canal, self.timeout_ms = headless, canal, timeout_ms
        self.mfa, self.semilla_totp, self.mfa_manual_seg = mfa, semilla_totp, mfa_manual_seg
        self.estado_sesion, self.guardar_evidencia = estado_sesion, guardar_evidencia
        self.abierta = False
        self._pw = self._nav = self._ctx = self.page = None

    # ------------------------------------------------------------------ utilidades
    def _hay_red(self) -> bool:
        u = urlparse(self.url_portal)
        return hay_conexion(u.hostname or "", u.port or 443)

    def _evidencia(self, nombre: str) -> str:
        if not (self.guardar_evidencia and self.page):
            return ""
        try:
            return self.guardar_evidencia(f"genesys_{nombre}", png=self.page.screenshot(full_page=True))
        except Exception:
            return ""

    def _texto(self) -> str:
        return self.page.locator("body").inner_text()

    def _titulo(self) -> str:
        for sel in self.d["login"]["titulos"]:
            loc = self.page.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    t = (loc.inner_text(timeout=1500) or "").strip()
                    if t:
                        return t
            except Exception:
                continue
        return self.page.title()                     # la página de Genesys solo lo dice en el título

    def _dentro(self) -> bool:
        return any(h in self.page.url.lower() for h in self.d["login"]["dentro"])

    def _boton(self, nombres: list[str], contenedor=None) -> bool:
        base = contenedor or self.page
        for n in nombres:
            loc = base.get_by_role("button", name=n)
            if loc.count():
                etiqueta = normalizar(n)
                if any(normalizar(b) == etiqueta for b in self.d["botones_prohibidos"]):
                    raise PantallaInesperada(f"Clic bloqueado en un botón que modifica Genesys: {n}", recurso=RECURSO)
                loc.first.click(timeout=5000)
                return True
        return False

    # ------------------------------------------------------------------ sesión
    def _abrir_navegador(self) -> None:
        if not self._hay_red():
            raise AppNoDisponible("Sin conexión con el portal de Genesys", recurso=RECURSO)
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._nav = self._pw.chromium.launch(channel=self.canal, headless=self.headless)
        opciones = {"accept_downloads": True, "locale": "es-CO", "timezone_id": "America/Bogota",
                    "viewport": {"width": 1400, "height": 900}}
        if self.estado_sesion and self.estado_sesion.exists():
            opciones["storage_state"] = str(self.estado_sesion)        # evita repetir el MFA mientras dure
        self._ctx = self._nav.new_context(**opciones)
        self._ctx.set_default_timeout(self.timeout_ms)
        self.page = self._ctx.new_page()
        self.abierta = True
        self.page.goto(self.url_portal, wait_until="domcontentloaded")

    def _guardar_sesion(self) -> None:
        if self.estado_sesion:
            self.estado_sesion.parent.mkdir(parents=True, exist_ok=True)
            self._ctx.storage_state(path=str(self.estado_sesion))

    @_controlado
    def iniciar_sesion_asistido(self, espera_seg: int = 300) -> None:
        """Solo diagnóstico: abre el portal visible y espera a que una persona escriba usuario,
        contraseña y código. El robot no llena nada; al entrar guarda la sesión."""
        self.headless = False
        self._abrir_navegador()
        limite = time.monotonic() + espera_seg
        while time.monotonic() < limite:
            paginas = [p for p in self._ctx.pages if not p.is_closed()]
            if not paginas:                          # la persona cerró la ventana
                raise PantallaInesperada("Se cerró la ventana de Genesys antes de terminar el inicio de sesión",
                                         recurso=RECURSO)
            for pagina in paginas:                   # el SSO puede seguir en otra pestaña
                if any(h in pagina.url.lower() for h in self.d["login"]["dentro"]):
                    self.page = pagina
                    self.page.wait_for_load_state("domcontentloaded")
                    self._guardar_sesion()
                    return
            self.page = paginas[-1]
            time.sleep(1)
        raise PantallaInesperada(f"No se completó el inicio de sesión en {espera_seg} s", recurso=RECURSO,
                                 evidencia=self._evidencia("login_asistido"))

    @_controlado
    def iniciar_sesion(self, cred: Credencial) -> None:
        self._abrir_navegador()
        lg = self.d["login"]
        hechos: set[str] = set()
        limite = time.monotonic() + self.timeout_ms / 1000 + (self.mfa_manual_seg if self.mfa == "manual" else 0)
        while time.monotonic() < limite:
            if self._dentro():
                self._guardar_sesion()
                return
            clasificar_rechazo(self._texto(), lg["marcadores"], cred.alias)
            titulo = self._titulo()
            paso = clasificar_pantalla(titulo, lg["pantallas"])
            if paso and paso in hechos and paso != "mfa":
                clasificar_rechazo(self._texto(), lg["marcadores"], cred.alias)
                raise AuthRechazada(f"Okta volvió a pedir «{paso}» a {cred.alias}", recurso=RECURSO,
                                    evidencia=self._evidencia("login"))
            if paso == "usuario":
                self.page.locator(lg["usuario"]).first.fill(cred.usuario)
                clave = self.page.locator(lg["clave"]).locator("visible=true")
                if clave.count():                    # página propia de Genesys: correo y clave juntos
                    clave.first.fill(cred.contrasena.revelar())
                    if not self._boton(lg["botones"]["iniciar"]):
                        clave.first.press("Enter")
                    hechos.add("clave")
                else:                                # Okta por pasos
                    self._boton(lg["botones"]["siguiente"])
            elif paso == "metodo":
                self._elegir_clave()
            elif paso == "clave":
                self.page.locator(lg["clave"]).first.fill(cred.contrasena.revelar())
                self._boton(lg["botones"]["verificar"])
            elif paso == "mfa" and "mfa" not in hechos:
                self._resolver_mfa(cred)
            else:
                self.page.wait_for_timeout(800)
                continue
            hechos.add(paso)
            self._esperar_cambio(titulo, 15 if paso != "mfa" or self.mfa != "manual" else self.mfa_manual_seg)
        raise PantallaInesperada("Genesys no abrió tras el inicio de sesión", recurso=RECURSO,
                                 evidencia=self._evidencia("login"))

    def _esperar_cambio(self, titulo_anterior: str, segundos: float) -> None:
        """Okta cambia de pantalla sin recargar: espera a que cambie el título antes de reclasificar."""
        limite = time.monotonic() + segundos
        while time.monotonic() < limite and not self._dentro() and self._titulo() == titulo_anterior:
            self.page.wait_for_timeout(500)

    def _elegir_clave(self) -> None:
        b = self.d["login"]["botones"]
        for etiqueta in b["metodo_clave"]:
            fila = self.page.get_by_text(etiqueta, exact=False).first
            if fila.count():
                contenedor = fila.locator("xpath=ancestor::*[.//button or .//a][1]")
                if self._boton(b["seleccionar"], contenedor):
                    return
        raise PantallaInesperada("Okta no ofrece el método «Contraseña»", recurso=RECURSO,
                                 evidencia=self._evidencia("metodo"))

    def _resolver_mfa(self, cred: Credencial) -> None:
        lg = self.d["login"]
        if self.mfa == "totp" and self.semilla_totp:
            self.page.locator(lg["codigo_mfa"]).first.fill(totp(self.semilla_totp.revelar()))
            self._boton(lg["botones"]["verificar"])
            return
        if self.mfa == "manual" and not self.headless:
            print(f"Escriba el código de Google Authenticator en el navegador y pulse Verificar "
                  f"({self.mfa_manual_seg} s)")
            return                                   # el ciclo de iniciar_sesion espera a que salga de la pantalla
        raise MfaRequerido(f"Okta pide Google Authenticator para {cred.alias} y no hay semilla TOTP configurada",
                           recurso=RECURSO)

    def cerrar_sesion(self) -> None:
        if not self.abierta:
            return
        for cerrar in (lambda: self._ctx.close(), lambda: self._nav.close(), lambda: self._pw.stop()):
            try:
                cerrar()
            except Exception:
                pass
        self._pw = self._nav = self._ctx = self.page = None
        self.abierta = False

    # ------------------------------------------------------------------ búsqueda y descarga
    @_controlado
    def descargar(self, id_o_enlace: str, carpeta: Path, fecha_llamada: date | None = None) -> Grabacion:
        """I3-02/S3-02 abre la interacción; I3-03/S3-03 baja el MP3 desde «Información de grabación»."""
        ident = id_interaccion(id_o_enlace)
        b = self.d["busqueda"]
        if b["modo"] == "url":
            self.page.goto(b["url_interaccion"].format(region=self.region, id=ident), wait_until="domcontentloaded")
        else:
            self._buscar_por_filtro(ident, fecha_llamada)
        self.page.wait_for_load_state("networkidle")
        if contiene_alguna(normalizar(self._texto()), b["sin_datos"]):
            raise LlamadaNoDisponible("LLAMADA_NO_ENCONTRADA", f"Genesys no muestra la interacción {ident}")
        return self._bajar_audio(ident, carpeta)

    def _buscar_por_filtro(self, ident: str, fecha_llamada: date | None) -> None:
        if fecha_llamada is None:
            raise LlamadaNoDisponible("SIN_FECHA_LLAMADA", "La búsqueda por filtro necesita el día de la llamada")
        b = self.d["busqueda"]
        self.page.goto(b["url_interacciones"].format(region=self.region), wait_until="domcontentloaded")
        f = b["fecha"]                                # el rango tiene que cubrir el día de la llamada
        self.page.locator(f["abrir"]).first.click()
        self.page.get_by_text(f["modo_dia"], exact=True).first.click()
        entrada = self.page.locator(f["entrada"]).first
        entrada.fill(fecha_llamada.strftime(f["formato"]))
        entrada.press("Enter")
        self._boton(f["aplicar"])
        fl = b["filtro"]
        self.page.locator(fl["abrir"]).first.click()
        self.page.locator(fl["buscar"]).first.fill("ID")
        self.page.get_by_text(fl["opcion"], exact=False).first.click()
        valor = self.page.locator(fl["valor"]).last
        valor.fill(ident)
        valor.press("Enter")
        self.page.wait_for_load_state("networkidle")
        if contiene_alguna(normalizar(self._texto()), b["sin_datos"]):
            raise LlamadaNoDisponible("LLAMADA_NO_ENCONTRADA", f"Sin resultados para {ident} el {fecha_llamada}")
        self.page.locator(fl["fila"]).first.click()

    def _bajar_audio(self, ident: str, carpeta: Path) -> Grabacion:
        dsc = self.d["descarga"]
        seccion = None
        for titulo in dsc["seccion"]:
            loc = self.page.get_by_text(titulo, exact=False)
            if loc.count():
                seccion = loc.first
                break
        texto = normalizar(self._texto())
        if seccion is None or contiene_alguna(texto, dsc["sin_permiso"]):
            # Asesor de Guatemala: la herramienta no deja ver ni bajar la grabación (D-07, RS-11).
            raise LlamadaNoDisponible("SIN_PERMISO_GRABACION", f"La grabación de {ident} no se puede bajar",
                                      evidencia=self._evidencia("sin_permiso"))
        seccion.scroll_into_view_if_needed()
        bloque = seccion.locator("xpath=ancestor::*[.//button][1]")
        formato = bloque.locator(dsc["formato"])
        if formato.count():
            formato.first.select_option(label=dsc["formato_valor"])
        carpeta.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download(timeout=self.timeout_ms) as descarga:
            if not self._boton(dsc["boton"], bloque):
                raise LlamadaNoDisponible("SIN_PERMISO_GRABACION", f"No hay botón de descarga para {ident}",
                                          evidencia=self._evidencia("sin_boton"))
        destino = carpeta / f"{ident}.mp3"
        descarga.value.save_as(str(destino))
        detalle = {}
        cuerpo = self._texto()
        for etiqueta in dsc["campos_detalle"]:
            m = re.search(rf"{re.escape(etiqueta)}\s*\n\s*(.+)", cuerpo)
            if m:
                detalle[etiqueta] = m.group(1).strip()
        return Grabacion(ident, destino, duracion_mp3(destino.read_bytes()), detalle)


# ---------------------------------------------------------------------- API (si TI la habilita)
class GenesysApi:
    """Client credentials -> POST /api/v2/recording/batchrequests -> polling -> resultUrl firmado."""

    def __init__(self, region: str, cliente: Secreto, secreto: Secreto, *, timeout: float = 60.0,
                 polling_seg: float = 5.0, polling_max_seg: float = 600.0, transporte=None, dormir=time.sleep):
        self.login = ClienteHttp(f"https://login.{region}", recurso=RECURSO, timeout=timeout, transporte=transporte,
                                 dormir=dormir)
        self.api = ClienteHttp(f"https://api.{region}", recurso=RECURSO, timeout=timeout, transporte=transporte,
                               dormir=dormir)
        self._cliente, self._secreto = cliente, secreto
        self.polling_seg, self.polling_max_seg, self._dormir = polling_seg, polling_max_seg, dormir
        self.archivos = ClienteHttp("", recurso=RECURSO, timeout=timeout, transporte=transporte, dormir=dormir)
        self._token, self._vence = "", 0.0
        self.api.cabeceras = lambda: {"Authorization": f"Bearer {self._token}"}

    def iniciar_sesion(self, _cred=None) -> None:
        basico = base64.b64encode(f"{self._cliente.revelar()}:{self._secreto.revelar()}".encode()).decode()
        r = self.login.enviar("POST", "/oauth/token", cuerpo=urlencode({"grant_type": "client_credentials"}).encode(),
                              tipo="application/x-www-form-urlencoded", extra={"Authorization": f"Basic {basico}"})
        if r.estado in (400, 401):
            raise AuthRechazada("Genesys rechazó el cliente OAuth", recurso=RECURSO)
        self._validar(r, "token")
        datos = r.json()
        self._token = datos["access_token"]
        self._vence = time.monotonic() + int(datos.get("expires_in", 86400)) - 60

    def _validar(self, r, que: str) -> None:
        if r.estado == 403:
            raise ConfiguracionFaltante(f"El cliente OAuth de Genesys no tiene permiso para {que}", recurso=RECURSO)
        if r.estado >= 300:
            raise ApiFallida(f"Genesys respondió {r.estado} en {que}", estado_http=r.estado, recurso=RECURSO)

    def descargar(self, id_o_enlace: str, carpeta: Path, fecha_llamada: date | None = None) -> Grabacion:
        ident = id_interaccion(id_o_enlace)
        if time.monotonic() >= self._vence:
            self.iniciar_sesion()
        r = self.api.enviar("POST", "/api/v2/recording/batchrequests",
                            json_cuerpo={"batchDownloadRequestList": [{"conversationId": ident}]})
        self._validar(r, "pedir la grabación")
        trabajo = r.json()["id"]
        limite = time.monotonic() + self.polling_max_seg
        while True:
            r = self.api.enviar("GET", f"/api/v2/recording/batchrequests/{trabajo}")
            self._validar(r, "consultar la grabación")
            datos = r.json()
            if campo(datos, "expectedResultCount", defecto=1) <= campo(datos, "resultCount", defecto=0):
                break
            if time.monotonic() >= limite:
                raise ApiFallida(f"Genesys no terminó la grabación de {ident}", recurso=RECURSO)
            self._dormir(self.polling_seg)
        resultados = [x for x in campo(datos, "results", defecto=[]) if campo(x, "resultUrl")]
        if not resultados:
            motivo = next((campo(x, "errorMsg") for x in campo(datos, "results", defecto=[])), "") or "sin grabación"
            raise LlamadaNoDisponible("SIN_PERMISO_GRABACION" if "permission" in str(motivo).lower()
                                      else "LLAMADA_NO_ENCONTRADA", f"Genesys: {motivo} ({ident})")
        audio = self.archivos.enviar("GET", campo(resultados[0], "resultUrl"))   # URL firmada, sin token
        self._validar(audio, "bajar la grabación")
        carpeta.mkdir(parents=True, exist_ok=True)
        destino = carpeta / f"{ident}.mp3"
        destino.write_bytes(audio.cuerpo)
        return Grabacion(ident, destino, duracion_mp3(audio.cuerpo),
                         {"recordingId": campo(resultados[0], "recordingId")})

    def cerrar_sesion(self) -> None:
        self._token = ""


# ---------------------------------------------------------------------- fábrica
def driver_desde_config(config, secretos, alias: str, *, url_portal: str, region: str, guardar_evidencia=None,
                        mfa: str | None = None):
    from ..core.bitacora import carpeta_runtime
    g = config.obtener("genesys")
    if not region:
        raise ConfiguracionFaltante("Falta CGT13_GENESYS_REGION (p. ej. mypurecloud.com; confirmar con TI)")
    if g["modo"] == "api":
        a = g["api"]
        return GenesysApi(region, secretos.clave("genesys-api", "CLIENT_ID"),
                          secretos.clave("genesys-api", "CLIENT_SECRET"), timeout=float(a["timeout_seg"]),
                          polling_seg=float(a["polling_seg"]), polling_max_seg=float(a["polling_max_seg"]))
    if not url_portal:
        raise ConfiguracionFaltante("Falta CGT13_GENESYS_URL (portal de inicio de sesión)")
    mfa = mfa or g["mfa"]
    semilla = None
    if mfa == "totp":
        try:
            semilla = secretos.clave(alias, "TOTP")
        except ConfiguracionFaltante:
            semilla = None                            # sin semilla: MfaRequerido si Okta la pide
    return GenesysUi(url_portal, region, leer_json(g["archivo_selectores"]), headless=bool(g["headless"]),
                     canal=g["canal"], timeout_ms=int(g["timeout_ms"]), mfa=mfa, semilla_totp=semilla,
                     mfa_manual_seg=int(g["mfa_manual_seg"]),
                     estado_sesion=carpeta_runtime("genesys") / f"sesion_{alias}.json" if g["recordar_sesion"] else None,
                     guardar_evidencia=guardar_evidencia)

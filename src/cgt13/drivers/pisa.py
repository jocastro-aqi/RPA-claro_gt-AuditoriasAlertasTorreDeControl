"""PISA (IBM i 5250) por HostExplorer 11 vía COM.

Reglas: se lee el texto de la pantalla y se envían teclas (sin OCR ni mouse); cada pantalla se
reconoce por anclas antes de actuar; el robot nunca cambia la contraseña ni usa teclas que
modifican la orden; al terminar siempre sale con la opción configurada y cierra la terminal.

La navegación (menús, opciones, anclas) está en config/pisa.json: una lectura nueva es una
ruta nueva en ese archivo, no código nuevo.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import leer_json, ruta_proyecto
from ..core.errors import (AppNoDisponible, AuthRechazada, CambioContrasenaRequerido, ConfiguracionFaltante,
                           DatoNoExiste, PantallaInesperada, SesionTomada)
from ..core.reintentos import hay_conexion
from ..core.secrets import Credencial
from ..core.texto import contiene_alguna, contiene_todas, normalizar

TECLAS = {
    "ENTER": "Enter", "TAB": "Tab", "RESET": "Reset", "ERASE_EOF": "Erase-EOF",
    "AVPAG": "Roll-Up", "REPAG": "Roll-Down",
    **{f"F{i}": f"Pf{i}" for i in range(1, 25)},
}
# Teclas que cambian la orden (Anexo F.1): nunca se envían aunque una ruta las pida.
TECLAS_PROHIBIDAS = {"F4", "F5", "F9", "F20"}


@dataclass(frozen=True)
class CampoEntrada:
    fila: int
    columna: int
    largo: int
    oculto: bool              # oculto = contraseña


class HostExplorerTerminal:
    """Envoltorio mínimo del objeto COM. Se reemplaza por un doble en las pruebas."""

    def __init__(self, perfil: str | Path, *, host: str, puerto: int, timeout_conexion: float = 20.0):
        self.perfil, self.host, self.puerto = ruta_proyecto(perfil), host, int(puerto)
        self.timeout_conexion = timeout_conexion
        self._he = self._sesion = None
        self._abrio_instancia = False

    @classmethod
    def desde_entorno(cls) -> "HostExplorerTerminal":
        return cls(os.environ.get("CGT13_PISA_PERFIL", r"config\hostexplorer\pisa_cgt13.hep"),
                   host=os.environ.get("CGT13_PISA_HOST", ""), puerto=int(os.environ.get("CGT13_PISA_PUERTO", "23")))

    def abrir(self) -> None:
        if self._sesion is not None:
            return
        if not self.host:
            raise ConfiguracionFaltante("Falta CGT13_PISA_HOST")
        if not self.perfil.exists():
            raise ConfiguracionFaltante(f"No existe el perfil de HostExplorer {self.perfil}")
        if re.search(r"(?im)^\s*Auto Sign On\s*=\s*1\s*$", self.perfil.read_text(encoding="latin-1")):
            raise ConfiguracionFaltante("El perfil tiene inicio de sesión automático: no se usa")
        if not hay_conexion(self.host, self.puerto):
            raise AppNoDisponible(f"Sin conexión con PISA {self.host}:{self.puerto}", recurso="PISA")
        import win32com.client
        he = win32com.client.Dispatch("HostExplorer")
        self._he, self._abrio_instancia = he, int(he.Hosts.Count) == 0
        self._sesion = he.Hosts.Item(he.StartSession(str(self.perfil)))
        cfg = self._sesion.Cfg5250
        if (str(cfg.Host).strip(), int(cfg.TCPPort)) != (self.host, self.puerto):
            self.cerrar()
            raise ConfiguracionFaltante("El perfil de HostExplorer apunta a otro destino")
        limite = time.monotonic() + self.timeout_conexion
        while not (bool(self._sesion.IsConnected) and self.texto().strip()):
            if time.monotonic() >= limite:
                self.cerrar()
                raise AppNoDisponible("PISA no respondió", recurso="PISA")
            time.sleep(0.2)

    def cerrar(self) -> None:
        sesion, he = self._sesion, self._he
        self._sesion = self._he = None
        if sesion is not None:
            for metodo in ("Disconnect", "Close"):
                try:
                    getattr(sesion, metodo)()
                except Exception:
                    pass
        if he is not None and self._abrio_instancia:      # solo si no había otras sesiones
            limite = time.monotonic() + 5
            while int(he.Hosts.Count) > 0 and time.monotonic() < limite:
                time.sleep(0.25)
            if int(he.Hosts.Count) == 0:
                he.ExitAll()

    def texto(self) -> str:
        """Pantalla completa, filas separadas por \\n. Los campos ocultos salen en blanco."""
        s = self._sesion
        crudo = list(str(s.Text).replace("\x00", " "))
        for i in range(int(s.Fields.Count)):
            f = s.Fields.Item(i)
            if bool(f.IsHidden):
                for p in range(max(int(f.Pos), 0), min(int(f.Pos) + int(f.Length), len(crudo))):
                    crudo[p] = " "
        cols = int(s.Columns) or 80
        plano = "".join(crudo)
        return "\n".join(plano[i:i + cols] for i in range(0, len(plano), cols))

    def campos_entrada(self) -> list[CampoEntrada]:
        s = self._sesion
        cols = int(s.Columns) or 80
        salida = []
        for i in range(int(s.Fields.Count)):
            f = s.Fields.Item(i)
            if not bool(f.IsProtected):
                pos = int(f.Pos)
                salida.append(CampoEntrada(pos // cols + 1, pos % cols + 1, int(f.Length), bool(f.IsHidden)))
        return salida

    def escribir_en(self, fila: int, columna: int, texto: str) -> None:
        if any(c in texto for c in "\r\n\t"):
            raise ValueError("Sin saltos de línea ni tabuladores")
        self._sesion.CursorRC(fila, columna)
        self._sesion.RunCmd("Erase-EOF")
        self._sesion.Keys(texto.replace("@", "@@"))

    def tecla(self, nombre: str) -> None:
        self._sesion.RunCmd(TECLAS[nombre])

    def esperar_listo(self, timeout: float) -> None:
        """Teclado desbloqueado (sin 'X' en la OIA) y host quieto."""
        limite = time.monotonic() + timeout
        while True:
            oia = " ".join(str(self._sesion.OIA).split())
            if not oia.startswith("X") and bool(self._sesion.WaitHostQuiet(300, 2000)):
                return
            if time.monotonic() >= limite:
                raise AppNoDisponible("PISA no liberó el teclado", recurso="PISA")
            time.sleep(0.2)


@dataclass
class LecturaPisa:
    orden: str
    estado: str = ""
    pantallas: dict[str, str] = field(default_factory=dict)     # nombre -> texto crudo
    paginas: dict[str, list[str]] = field(default_factory=dict) # nombre -> páginas leídas
    campos: dict[str, str] = field(default_factory=dict)        # extraídos por regex


class PisaDriver:
    def __init__(self, terminal, definicion: dict | None = None, *, timeout: float = 20.0, intervalo: float = 0.5,
                 al_aviso_vencimiento=None, guardar_evidencia=None, dormir=time.sleep, reloj=time.monotonic):
        self.t = terminal
        self.d = definicion or leer_json("config/pisa.json")
        self.timeout, self.intervalo = timeout, intervalo
        self.al_aviso_vencimiento, self.guardar_evidencia = al_aviso_vencimiento, guardar_evidencia
        self._dormir, self._reloj = dormir, reloj
        self.abierta = False

    # ------------------------------------------------------------------ reconocimiento
    def pantalla(self) -> str:
        return normalizar(self.t.texto())

    def es(self, nombre: str, texto: str | None = None) -> bool:
        return contiene_todas(self.pantalla() if texto is None else texto, self.d["pantallas"][nombre])

    def esperar(self, *nombres: str, paso: str = "", extras: dict | None = None) -> str:
        """Espera una de las pantallas (todas sus anclas) o un marcador (cualquiera de sus textos)."""
        limite = self._reloj() + self.timeout
        while True:
            texto = self.pantalla()
            for nombre in nombres:
                if self.es(nombre, texto):
                    return nombre
            for nombre, textos in (extras or {}).items():
                if contiene_alguna(texto, textos):
                    return nombre
            if self._reloj() >= limite:
                raise self._inesperada(f"No apareció {' / '.join(nombres)}", paso)
            self._dormir(self.intervalo)

    def _inesperada(self, mensaje: str, paso: str = "", cls=PantallaInesperada):
        evidencia = ""
        if self.guardar_evidencia:
            try:
                evidencia = self.guardar_evidencia(f"pisa_{paso or 'pantalla'}", texto=self.t.texto())
            except Exception:
                pass
        return cls(mensaje, recurso="PISA", paso=paso, evidencia=evidencia)

    # ------------------------------------------------------------------ sesión
    def iniciar_sesion(self, cred: Credencial) -> None:
        self.t.abrir()
        self.abierta = True
        self.esperar("inicio_sesion", paso="LOGIN-1")
        self._escribir_credenciales(cred)
        self.t.tecla("ENTER")
        marcadores = self.d["marcadores_login"]
        r = self.esperar("info_inicio_sesion", "menu_principal", "cambio_contrasena", paso="LOGIN-2", extras=marcadores)
        self._clasificar_login(r, cred)
        if r == "info_inicio_sesion":
            m = re.search(r"CADUCA\w*\s+EN\s+(\d+)\s+DIA", self.pantalla())
            if m and self.al_aviso_vencimiento:
                self.al_aviso_vencimiento(int(m.group(1)))
            self.t.tecla("ENTER")                                # nunca F9 ni F3
            r = self.esperar("menu_principal", "cambio_contrasena", paso="LOGIN-3", extras=marcadores)
            self._clasificar_login(r, cred)

    def _escribir_credenciales(self, cred: Credencial) -> None:
        """Cada valor a las coordenadas de su campo: con Tab la contraseña caería en otro campo."""
        campos = self.t.campos_entrada()
        usuario = next((c for c in campos if not c.oculto), None)
        clave = next((c for c in campos if c.oculto), None)
        if usuario is None or clave is None:
            raise self._inesperada("No se reconocen los campos de usuario y contraseña", "LOGIN-1")
        self.t.escribir_en(usuario.fila, usuario.columna, cred.usuario)
        self.t.escribir_en(clave.fila, clave.columna, cred.contrasena.revelar())
        linea = self.t.texto().splitlines()[usuario.fila - 1]
        leido = linea[usuario.columna - 1: usuario.columna - 1 + usuario.largo].strip()
        if leido.upper() != cred.usuario.strip().upper():
            raise self._inesperada("El usuario escrito no coincide con el leído", "LOGIN-1")

    def _clasificar_login(self, resultado: str, cred: Credencial) -> None:
        recurso = f"PISA · {cred.alias}"
        if resultado in {"auth_rechazada", "usuario_inhabilitado"}:
            raise AuthRechazada(f"PISA rechazó a {cred.alias}", recurso=recurso)
        if resultado in {"cambio_requerido", "cambio_contrasena"}:
            raise CambioContrasenaRequerido(f"PISA exige cambiar la contraseña de {cred.alias}", recurso=recurso)
        if resultado == "sesion_tomada":
            raise SesionTomada(f"{cred.alias} ya tiene una sesión abierta en PISA", recurso=recurso)

    def cerrar_sesion(self) -> None:
        """Mejor esfuerzo: vuelve al menú y sale. Siempre cierra la terminal."""
        if not self.abierta:
            return
        try:
            self.ir_a_menu("CIERRE")
            self._opcion(self.d.get("salir_aplicativo", "99"))
        except Exception:
            pass
        finally:
            self.t.cerrar()
            self.abierta = False

    # ------------------------------------------------------------------ navegación
    def _tecla(self, nombre: str) -> None:
        nombre = nombre.upper().replace(" ", "")
        if nombre in TECLAS_PROHIBIDAS or nombre not in TECLAS:
            raise ValueError(f"Tecla no permitida: {nombre}")
        self.t.tecla(nombre)
        self.t.esperar_listo(self.timeout)

    def _campo(self, numero: int, valor: str) -> None:
        campos = [c for c in self.t.campos_entrada() if not c.oculto]
        if len(campos) < numero:
            raise self._inesperada(f"La pantalla no tiene el campo de entrada {numero}")
        c = campos[numero - 1]
        self.t.escribir_en(c.fila, c.columna, valor)

    def _opcion(self, valor: str) -> None:
        self._campo(1, valor)
        self._tecla("ENTER")

    def ir_a_menu(self, paso: str = "") -> None:
        """Vuelve al menú principal por el camino conocido. Ante lo desconocido se detiene."""
        salidas = self.d["salidas"]
        for _ in range(len(salidas) + 3):
            texto = self.pantalla()
            if self.es("menu_principal", texto):
                return
            salida = next((s for s in salidas if self.es(s["pantalla"], texto)), None)
            if salida is None:
                raise self._inesperada("No se reconoce la pantalla para volver al menú", paso)
            self.t.tecla("RESET")
            if "tecla" in salida:
                self._tecla(salida["tecla"])
            else:
                self._opcion(salida["opcion"])
        raise self._inesperada("No se pudo volver al menú principal", paso)

    # ------------------------------------------------------------------ motor de rutas
    def ejecutar_ruta(self, nombre: str, orden: str, lectura: LecturaPisa | None = None) -> LecturaPisa:
        if not re.fullmatch(r"\d{6,12}", orden):
            raise ValueError(f"Número de orden inválido: {orden}")
        pasos = self.d["rutas"].get(nombre)
        if pasos is None:
            raise ConfiguracionFaltante(f"No existe la ruta de PISA '{nombre}' en config/pisa.json")
        lectura = lectura or LecturaPisa(orden)
        ultima = ""
        for i, p in enumerate(pasos, 1):
            paso = f"{nombre}-{i}"
            sustituir = lambda v: str(v).replace("{orden}", orden)     # noqa: E731
            if "ruta" in p:
                self.ejecutar_ruta(p["ruta"], orden, lectura)
                continue
            if p.get("ir_a_menu"):
                self.ir_a_menu(paso)
            if "opcion" in p:
                self._opcion(sustituir(p["opcion"]))
            if "campo" in p:
                self._campo(int(p["campo"]), sustituir(p["valor"]))
            if "tecla" in p:
                self._tecla(p["tecla"])
            if "espera" in p:
                extras = self.d.get(p["marcadores"], {}) if p.get("marcadores") else None
                r = self.esperar(*p["espera"], paso=paso, extras=extras)
                if r == "bloqueada":
                    raise self._inesperada(f"La orden {orden} está bloqueada por otro usuario", paso)
                if r == "no_existe":
                    raise self._inesperada(f"PISA no encuentra la orden {orden}", paso, cls=DatoNoExiste)
            if "leer" in p:
                ultima = self.t.texto()
                lectura.pantallas[p["leer"]] = ultima
            if "leer_paginas" in p:
                lectura.paginas[p.get("guardar", "paginas")] = self._leer_paginas(p["leer_paginas"], orden, paso)
            if "estado_orden" in p:
                lectura.estado = self.estado_orden(normalizar(lectura.pantallas[p["estado_orden"]]), orden, paso)
            if "extraer" in p:
                fuente = normalizar(lectura.pantallas.get(p["extraer"]["fuente"], ultima))
                for campo, patron in p["extraer"]["campos"].items():
                    m = re.search(patron, fuente)
                    if m:
                        lectura.campos[campo] = m.group(1).strip()
        return lectura

    def estado_orden(self, texto: str, orden: str, paso: str = "") -> str:
        for regla in self.d["estados_orden"]:
            if contiene_alguna(texto, regla["anclas"]):
                return regla["estado"]
        raise self._inesperada(f"No se reconoce el estado de la orden {orden}", paso)

    def _leer_paginas(self, cfg: dict, orden: str, paso: str) -> list[str]:
        """Avanza página a página hasta un ancla de fin, N páginas vacías o una página repetida."""
        avanza, maximo = cfg.get("avanza", "ENTER"), int(cfg.get("max", 300))
        fin = cfg.get("fin_anclas") or []
        vacias_fin = int(cfg.get("paginas_vacias_fin", 0))
        encabezado = normalizar(str(cfg.get("encabezado_debe_contener", "")).replace("{orden}", orden))
        paginas, anterior, vacias = [], None, 0
        for _ in range(maximo):
            texto = self.t.texto()
            lineas = texto.splitlines()
            if encabezado and encabezado not in normalizar(lineas[0] if lineas else ""):
                raise self._inesperada(f"La página mostrada no es de la orden {orden}", paso)
            if texto == anterior:
                break
            contenido = "\n".join(l.rstrip() for l in lineas[1:-1]).strip("\n")
            if contenido.strip():
                vacias = 0
                paginas.append(texto)
            else:
                vacias += 1
                if vacias_fin and vacias >= vacias_fin:
                    break
            if fin and contiene_alguna(normalizar(texto), fin):
                break
            anterior = texto
            self._tecla(avanza)
        else:
            raise self._inesperada(f"Se alcanzó el máximo de {maximo} páginas", paso)
        return paginas


def driver_desde_config(config, **kw) -> PisaDriver:
    definicion = leer_json(config.obtener("pisa.archivo_pantallas"))
    return PisaDriver(HostExplorerTerminal.desde_entorno(), definicion,
                      timeout=float(config.obtener("pisa.timeout_seg")),
                      intervalo=float(config.obtener("pisa.intervalo_seg")), **kw)

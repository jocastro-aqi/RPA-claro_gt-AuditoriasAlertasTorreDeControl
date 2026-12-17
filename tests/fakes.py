"""Dobles de prueba: terminal de PISA guionada y transporte HTTP en memoria."""
from __future__ import annotations

import json

from cgt13.drivers.http import Respuesta
from cgt13.drivers.pisa import CampoEntrada

USUARIO = CampoEntrada(6, 53, 10, False)
CLAVE = CampoEntrada(7, 53, 10, True)
OPCION = CampoEntrada(20, 7, 4, False)


def pantalla(*lineas: str) -> str:
    filas = list(lineas) + [""] * (24 - len(lineas))
    return "\n".join(f.ljust(80)[:80] for f in filas)


INICIO = pantalla("", "                    Inicio de Sesión", "", "", "",
                  "                                       Usuario . . . . . .", "  Contraseña")
MENU = pantalla("MENU DE JEFE DE CENTRO        PISAPTA02A", "3. ORDEN DE SERVICIO", "99. Salir",
                "SELECCIONE UNA OPCION")


class TerminalFalsa:
    """Cada pantalla tiene sus campos y un mapa acción -> pantalla siguiente.
    Acción: ('tecla', 'ENTER') o ('opcion', '3') (valor del campo 1 + Enter)."""

    def __init__(self, pantallas: dict, transiciones: dict, inicial: str = "inicio", campos: dict | None = None):
        self.pantallas, self.transiciones = pantallas, transiciones
        self.campos = campos or {}
        self.actual = inicial
        self.escrito: dict[tuple, str] = {}
        self.teclas: list[str] = []
        self.abierta = self.cerrada = False

    def abrir(self):
        self.abierta = True

    def cerrar(self):
        self.cerrada = True

    def texto(self) -> str:
        texto = self.pantallas[self.actual]
        if self.actual == "inicio" and (6, 53) in self.escrito:   # eco del usuario escrito
            lineas = texto.splitlines()
            lineas[5] = lineas[5][:52] + self.escrito[(6, 53)].ljust(10) + lineas[5][62:]
            texto = "\n".join(lineas)
        return texto

    def campos_entrada(self):
        return self.campos.get(self.actual, [OPCION])

    def escribir_en(self, fila, columna, texto):
        self.escrito[(fila, columna)] = texto

    def tecla(self, nombre):
        self.teclas.append(nombre)
        if nombre == "RESET":
            return
        valor = self.escrito.get((OPCION.fila, OPCION.columna), "") if nombre == "ENTER" else ""
        for clave in ((self.actual, "opcion", valor), (self.actual, "tecla", nombre)):
            if clave in self.transiciones:
                destino = self.transiciones[clave]
                self.actual = destino() if callable(destino) else destino
                self.escrito.pop((OPCION.fila, OPCION.columna), None)
                return

    def esperar_listo(self, timeout):
        pass


class TransporteFalso:
    """Responde según (método, fragmento de URL). Guarda las peticiones."""

    def __init__(self, respuestas: list[tuple[str, str, int, object]]):
        self.respuestas = list(respuestas)
        self.peticiones: list[tuple] = []

    def __call__(self, metodo, url, cabeceras, cuerpo, timeout):
        self.peticiones.append((metodo, url, cabeceras, cuerpo))
        for i, (m, fragmento, estado, datos) in enumerate(self.respuestas):
            if m == metodo and fragmento in url:
                self.respuestas.pop(i)
                cuerpo_resp = datos if isinstance(datos, bytes) else json.dumps(datos).encode()
                return Respuesta(estado, {}, cuerpo_resp)
        raise AssertionError(f"Petición no esperada: {metodo} {url}")

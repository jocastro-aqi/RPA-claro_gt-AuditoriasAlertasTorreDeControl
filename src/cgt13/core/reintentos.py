"""Reintentos con espera creciente. Solo para errores técnicos."""
import socket
import time

from .errors import Cgt13Error


def con_reintentos(fn, *, veces: int = 2, espera_base: float = 5.0, dormir=time.sleep, al_reintentar=None):
    """Reintenta Cgt13Error reintentables con espera base·2^n. Credenciales y negocio se propagan."""
    intento = 0
    while True:
        try:
            return fn()
        except Cgt13Error as exc:
            if not exc.reintentable or intento >= veces:
                raise
            intento += 1
            if al_reintentar:
                al_reintentar(intento, exc)
            dormir(espera_base * (2 ** (intento - 1)))


def hay_conexion(host: str, puerto: int, timeout: float = 5.0) -> bool:
    """Distingue 'sin red' de 'la pantalla cambió' antes de reportar."""
    try:
        with socket.create_connection((host, int(puerto)), timeout=timeout):
            return True
    except OSError:
        return False

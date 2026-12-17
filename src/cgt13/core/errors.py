"""Jerarquía de errores. La familia decide si se reintenta y si se corta el ciclo."""


class Cgt13Error(Exception):
    evento = "ERROR_NO_CONTROLADO"
    reintentable = False
    corta_ciclo = False

    def __init__(self, mensaje: str, *, recurso: str = "", paso: str = "", evidencia: str = ""):
        super().__init__(mensaje)
        self.mensaje, self.recurso, self.paso, self.evidencia = mensaje, recurso, paso, evidencia


class ConfiguracionFaltante(Cgt13Error):
    evento = "CONFIGURACION_FALTANTE"
    corta_ciclo = True


class SecretoNoDisponible(ConfiguracionFaltante):
    evento = "SECRETO_NO_DISPONIBLE"


# --- técnicos: se reintentan -------------------------------------------------------------
class ErrorTecnico(Cgt13Error):
    reintentable = True


class AppNoDisponible(ErrorTecnico):
    evento = "APP_NO_DISPONIBLE"
    corta_ciclo = True


class SesionTomada(ErrorTecnico):
    evento = "SESION_TOMADA"
    corta_ciclo = True


class PantallaInesperada(ErrorTecnico):
    evento = "PANTALLA_INESPERADA"          # afecta solo a la orden en curso


class DatoNoExiste(PantallaInesperada):
    reintentable = False


class ApiFallida(ErrorTecnico):
    evento = "API_FALLIDA"
    corta_ciclo = True

    def __init__(self, mensaje: str, *, estado_http: int = 0, razon: str = "", **kw):
        super().__init__(mensaje, **kw)
        self.estado_http, self.razon = estado_http, razon


class ConflictoVersion(ApiFallida):
    """409 por token de versión: otro guardó entre la lectura y la escritura."""
    evento = "API_CONFLICTO_VERSION"
    corta_ciclo = False


class BdNoDisponible(ErrorTecnico):
    evento = "BD_NO_DISPONIBLE"
    corta_ciclo = True


# --- credenciales: nunca se reintentan (evita bloquear la cuenta) -----------------------
class ErrorCredencial(Cgt13Error):
    corta_ciclo = True


class AuthRechazada(ErrorCredencial):
    evento = "APP_AUTH_RECHAZADA"


class CambioContrasenaRequerido(ErrorCredencial):
    evento = "APP_CAMBIO_CONTRASENA_REQUERIDO"


# --- negocio: la orden pasa a excepción para el supervisor ------------------------------
class ExcepcionNegocio(Cgt13Error):
    evento = "EXCEPCION_NEGOCIO"

    def __init__(self, motivo: str, mensaje: str = "", **kw):
        super().__init__(mensaje or motivo, **kw)
        self.motivo = motivo


class CuotaAgotada(ExcepcionNegocio):
    """Echo 429 PLAN_MINUTES_EXCEEDED: se detienen las cargas, el caso sigue sin resultado."""
    evento = "ECHO_SIN_MINUTOS"
    corta_ciclo = True

"""Diagnóstico de Genesys en solo lectura. No necesita BD.

  cgt13-genesys-diagnostico                               # solo conexión con el portal
  cgt13-genesys-diagnostico --login --mfa manual          # usted escribe el código de Google Authenticator
  cgt13-genesys-diagnostico --login --id <ID o enlace del memo> [--fecha AAAA-MM-DD]

El MFA nunca se salta: en 'manual' lo escribe la persona en el navegador; en 'totp' el robot lo
calcula con la semilla que el dueño de la cuenta enroló (CGT13_SECRET_<ALIAS>_TOTP).
"""
import argparse
import os
import sys
from datetime import date
from urllib.parse import urlparse

from ..core.bitacora import carpeta_runtime, guardar_evidencia
from ..core.config import Config, ruta_proyecto
from ..core.errors import Cgt13Error
from ..core.reintentos import hay_conexion
from ..core.secrets import SecretosEntorno, cargar_env_local


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cgt13-genesys-diagnostico")
    p.add_argument("--login", action="store_true")
    p.add_argument("--asistido", action="store_true",
                   help="usted escribe usuario, contraseña y código en el navegador; el robot no llena nada")
    p.add_argument("--espera", type=int, default=300, help="segundos para el inicio de sesión asistido")
    p.add_argument("--alias", default="rpa03-genesys")
    p.add_argument("--mfa", choices=["manual", "totp"], help="reemplaza genesys.mfa solo para esta prueba")
    p.add_argument("--modo", choices=["url", "filtro"], help="reemplaza la búsqueda configurada")
    p.add_argument("--id", help="ID de la interacción o enlace de Genesys del memo")
    p.add_argument("--fecha", type=date.fromisoformat, help="día de la llamada (necesario con --modo filtro)")
    a = p.parse_args(argv)
    cargar_env_local(ruta_proyecto(".env.local"))

    url = os.environ.get("CGT13_GENESYS_URL", "")
    u = urlparse(url)
    conecta = bool(url) and hay_conexion(u.hostname or "", u.port or 443)
    print(f"Conexión con el portal de Genesys {u.hostname}: {'OK' if conecta else 'SIN CONEXIÓN'}")
    if not a.login or not conecta:
        return 0 if conecta else 1

    from ..drivers.genesys import driver_desde_config
    config = Config.cargar()
    secretos = SecretosEntorno()
    g = driver_desde_config(config, secretos, a.alias, url_portal=url,
                            region=os.environ.get("CGT13_GENESYS_REGION", ""),
                            guardar_evidencia=lambda n, **kw: guardar_evidencia("DIAG-GENESYS", n, **kw), mfa=a.mfa)
    if a.modo and hasattr(g, "d"):
        g.d["busqueda"]["modo"] = a.modo
    try:
        if a.asistido:
            print(f"Escriba usuario, contraseña y código en la ventana de Genesys ({a.espera} s)...", flush=True)
            g.iniciar_sesion_asistido(a.espera)
        else:
            cred = secretos.credencial(a.alias) if config.obtener("genesys.modo") == "ui" else None
            g.iniciar_sesion(cred)
        print(f"Inicio de sesión OK: Genesys Cloud abierto ({g.page.url.split('#')[0] if hasattr(g, 'page') else 'API'})",
              flush=True)
        if hasattr(g, "_evidencia"):
            print(f"Captura de la aplicación: {g._evidencia('dentro')}", flush=True)
        if a.id:
            grab = g.descargar(a.id, carpeta_runtime("genesys", "diagnostico"), a.fecha)
            print(f"Descarga OK: {grab.ruta} · {grab.duracion_seg:g} s · {grab.detalle}")
        return 0
    except Cgt13Error as exc:
        print(f"{exc.evento}: {exc.mensaje}" + (f" · evidencia: {exc.evidencia}" if exc.evidencia else ""))
        return 1
    finally:
        g.cerrar_sesion()
        print("Sesión cerrada")


if __name__ == "__main__":
    sys.exit(main())

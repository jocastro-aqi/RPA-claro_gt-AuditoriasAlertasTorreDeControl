"""Diagnóstico de ETA en solo lectura. No necesita BD.

  cgt13-eta-diagnostico                           # solo conexión
  cgt13-eta-diagnostico --login --alias rpa02-eta [--headless]
  cgt13-eta-diagnostico --login --exportar        # descarga el export de suspendidas del día anterior
  cgt13-eta-diagnostico --login --orden 26814106  # lee el detalle de la actividad

ETA es monosesión: si el usuario tiene otra sesión abierta, el diagnóstico se detiene sin cerrarla.
"""
import argparse
import os
import sys
from datetime import datetime
from urllib.parse import urlparse

from ..core.bitacora import carpeta_runtime, guardar_evidencia
from ..core.config import Config, ruta_proyecto
from ..core.errors import Cgt13Error
from ..core.reintentos import hay_conexion
from ..core.secrets import SecretosEntorno, cargar_env_local


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cgt13-eta-diagnostico")
    p.add_argument("--login", action="store_true")
    p.add_argument("--alias", default="rpa02-eta")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--exportar", action="store_true")
    p.add_argument("--orden")
    a = p.parse_args(argv)
    cargar_env_local(ruta_proyecto(".env.local"))

    url = os.environ.get("CGT13_ETA_URL", "")
    u = urlparse(url)
    conecta = bool(url) and hay_conexion(u.hostname or "", u.port or 443)
    print(f"Conexión con ETA {u.hostname}: {'OK' if conecta else 'SIN CONEXIÓN'}")
    if not a.login or not conecta:
        return 0 if conecta else 1

    from ..drivers.eta import driver_desde_config
    config = Config.cargar()
    eta = driver_desde_config(config, url, guardar_evidencia=lambda n, **kw: guardar_evidencia("DIAG-ETA", n, **kw))
    eta.headless = a.headless or eta.headless
    try:
        cred = SecretosEntorno().credencial(a.alias)
        eta.iniciar_sesion(cred)
        print(f"Inicio de sesión OK con {cred.alias}: Consola de despacho")
        if a.exportar:
            cfg = config.obtener("eta.export")
            destino = carpeta_runtime("eta") / f"diagnostico_{datetime.now():%Y%m%d_%H%M%S}.csv"
            export = eta.exportar(destino, filtro=cfg["filtro"], dias_atras=int(cfg.get("dias_atras", 1)),
                                  columnas=cfg.get("columnas"), estado=cfg.get("estado"))
            print(f"Export OK: {len(export.filas)} filas, {len(export.columnas)} columnas → {destino}")
        if a.orden:
            detalle = eta.detalle_actividad(a.orden)
            print(f"Detalle de {a.orden}: campos leídos {sorted(detalle)}")
        return 0
    except Cgt13Error as exc:
        print(f"{exc.evento}: {exc.mensaje}" + (f" · evidencia: {exc.evidencia}" if exc.evidencia else ""))
        return 1
    finally:
        eta.cerrar_sesion()
        print("Sesión cerrada")


if __name__ == "__main__":
    sys.exit(main())

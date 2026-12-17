"""Diagnóstico de PISA en solo lectura. No necesita BD.

  cgt13-pisa-diagnostico                          # solo conexión TCP, sin credenciales
  cgt13-pisa-diagnostico --login --alias rpa01-pisa
  cgt13-pisa-diagnostico --login --orden 26814106 --ruta abrir_orden [--mostrar]

Mientras no haya usuarios de servicio se puede usar un alias con un usuario personal autorizado
(CGT13_SECRET_<ALIAS>_USER/_PASSWORD en .env.local). Nunca escribe en PISA.
"""
import argparse
import os
import sys

from ..core.bitacora import guardar_evidencia
from ..core.config import Config, ruta_proyecto
from ..core.errors import Cgt13Error
from ..core.reintentos import hay_conexion
from ..core.secrets import SecretosEntorno, cargar_env_local


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cgt13-pisa-diagnostico")
    p.add_argument("--login", action="store_true", help="inicia sesión y vuelve a cerrar")
    p.add_argument("--alias", default="rpa01-pisa")
    p.add_argument("--orden", help="n.º de orden para probar una ruta")
    p.add_argument("--ruta", default="abrir_orden", help="ruta de config/pisa.json")
    p.add_argument("--mostrar", action="store_true", help="imprime las pantallas leídas (contienen datos del cliente)")
    a = p.parse_args(argv)
    cargar_env_local(ruta_proyecto(".env.local"))

    host, puerto = os.environ.get("CGT13_PISA_HOST", ""), int(os.environ.get("CGT13_PISA_PUERTO", "23"))
    conecta = bool(host) and hay_conexion(host, puerto)
    print(f"Conexión TCP con PISA {host}:{puerto}: {'OK' if conecta else 'SIN CONEXIÓN'}")
    if not a.login or not conecta:
        return 0 if conecta else 1

    from ..drivers.pisa import driver_desde_config
    config = Config.cargar()
    pisa = driver_desde_config(config, guardar_evidencia=lambda n, **kw: guardar_evidencia("DIAG-PISA", n, **kw),
                               al_aviso_vencimiento=lambda d: print(f"Aviso: la contraseña vence en {d} días"))
    try:
        cred = SecretosEntorno().credencial(a.alias)
        pisa.iniciar_sesion(cred)
        print(f"Inicio de sesión OK con {cred.alias}: menú principal reconocido")
        if a.orden:
            lectura = pisa.ejecutar_ruta(a.ruta, a.orden)
            print(f"Ruta {a.ruta}: estado={lectura.estado or '-'} pantallas={list(lectura.pantallas)} "
                  f"páginas={ {k: len(v) for k, v in lectura.paginas.items()} } campos={lectura.campos}")
            if a.mostrar:
                for nombre, texto in lectura.pantallas.items():
                    print(f"\n--- {nombre} ---\n{texto}")
        return 0
    except Cgt13Error as exc:
        print(f"{exc.evento}: {exc.mensaje}" + (f" · evidencia: {exc.evidencia}" if exc.evidencia else ""))
        return 1
    finally:
        pisa.cerrar_sesion()
        print("Sesión cerrada")


if __name__ == "__main__":
    sys.exit(main())

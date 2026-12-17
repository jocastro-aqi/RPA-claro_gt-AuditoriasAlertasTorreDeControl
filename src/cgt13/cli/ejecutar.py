"""cgt13 <PIEZA> [--carril X] [--fecha AAAA-MM-DD] [--forzar]  · lo usa la tarea programada."""
import argparse
import sys
from datetime import date

from ..core.config import ruta_proyecto
from ..core.runner import ejecutar
from ..core.secrets import cargar_env_local


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cgt13", description="Ejecuta una pieza de CGT-13 por su código")
    p.add_argument("pieza", help="RPA-01, RPA-02, RPA-03, INT-ECHO, INT-CORTE, INT-CIERRE, INT-CORREO")
    p.add_argument("--carril")
    p.add_argument("--fecha", type=date.fromisoformat, help="fecha de operación (por defecto hoy, hora Colombia)")
    p.add_argument("--forzar", action="store_true", help="corre aunque la pieza esté apagada (pruebas)")
    a = p.parse_args(argv)
    cargar_env_local(ruta_proyecto(".env.local"))
    return ejecutar(a.pieza.upper(), carril=a.carril, fecha=a.fecha, forzar=a.forzar)


if __name__ == "__main__":
    sys.exit(main())

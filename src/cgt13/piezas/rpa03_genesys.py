"""RPA-03 · descarga de grabaciones de Genesys para los dos carriles (I3-01 a I3-03, S3-01 a S3-03).

Una sola cola: toma de cgt13.llamada las pendientes de cualquier carril en orden de llegada.
Pendiente del driver de Genesys (ver drivers/genesys.py).
"""
from ..drivers.genesys import GenesysDriver
from .base import Pieza


class Rpa03(Pieza):
    paso = "I3-03"

    def ejecutar(self) -> None:
        GenesysDriver()

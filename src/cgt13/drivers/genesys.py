"""Genesys Cloud (RPA-03). Pendiente: la guía base no trae inicio de sesión ni descarga de Genesys y
las capturas del 10-dic no muestran cómo se baja el audio (Anexo F.4). Si TI habilita la API de
Genesys Cloud (DEP-13), este driver se reemplaza por un cliente de API y RPA-03 desaparece.
"""
from ..core.errors import ConfiguracionFaltante


class GenesysDriver:
    def __init__(self, *_, **__):
        raise ConfiguracionFaltante(
            "Driver de Genesys pendiente: faltan la ruta de descarga del audio y el usuario de servicio (DEP-03, DEP-13)")

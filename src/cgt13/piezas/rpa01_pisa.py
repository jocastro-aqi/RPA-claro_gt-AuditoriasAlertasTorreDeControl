"""RPA-01 · lectura de memos en PISA, carril de inactivas (I2-01 a I2-05).

Entrada: trabajos del día que dejó AG-I. Salida: memos de cada orden en trabajo.datos.
La navegación es la ruta 'memos_inactivas' de config/pisa.json.
"""
from .base import Pieza


class Rpa01(Pieza):
    paso = "I2-04"
    ruta = "memos_inactivas"

    def ejecutar(self) -> None:
        pisa = self.pisa()
        carril = self.ctx.carril or "INACTIVAS"

        def procesar(_id, orden, _datos):
            lectura = pisa.ejecutar_ruta(self.cfg.obtener(f"rutas_pisa.{self.ctx.pieza}", self.ruta), orden)
            return {"pisa_memos": lectura.paginas.get("memos", [])}

        self.por_cada_trabajo(carril, procesar, al_fallar_pantalla=lambda: pisa.ir_a_menu("RECUPERAR"))

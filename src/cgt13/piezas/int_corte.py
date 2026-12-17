"""INT-CORTE · corte de las 4:30 p. m. por API (4.14, D-20, D-28). Etapa 2: depende de la prueba de
calibración 9. Si falla, la pieza se deja apagada y el corte vuelve a la pantalla (D-19).

IT-01 lista los casos abiertos del día · IT-02/IT-03 escribe el resultado y completa la Gestión
final (último paso: el caso se cierra) · IT-04 registra cerrados y fallidos.
"""
from ..core.errors import ApiFallida
from .base import Pieza


class IntCorte(Pieza):
    paso = "IT-03"

    def ejecutar(self) -> None:
        corte = self.cfg.obtener("trace.corte")
        for carril in self.carriles():
            trace = self.trace(carril)
            abiertos = self.ctx.repo.db.consultar(
                "SELECT c.trabajo_id, c.codigo FROM caso c JOIN trabajo t ON t.id = c.trabajo_id "
                "WHERE t.carril = %s AND t.fecha_operacion = %s AND c.estado = 'creado' AND c.codigo IS NOT NULL",
                (carril["codigo"], self.ctx.fecha))
            cerrados = fallidos = 0
            for trabajo_id, codigo in abiertos:
                try:
                    trace.completar_paso(codigo, {corte["pregunta_resultado"]: corte["valor_resultado"]},
                                         respuesta_gestion=corte["valor_gestion"], campo_gestion=corte["campo_gestion"])
                    estado, cerrados = "cerrado_corte", cerrados + 1
                except ApiFallida as exc:
                    if exc.estado_http in (0, 401, 403) or exc.estado_http >= 500:
                        raise                       # sin servicio o sin permiso: corta, no sigue caso por caso
                    # 409 caso ya cerrado o escalamiento que bloquea: queda al supervisor (2.7)
                    estado, fallidos = "corte_fallido", fallidos + 1
                    self.log.aviso("CORTE_FALLIDO", exc.mensaje, paso=self.paso, referencia=codigo, razon=exc.razon)
                self.ctx.repo.db.ejecutar("UPDATE caso SET estado = %s WHERE trabajo_id = %s", (estado, trabajo_id))
                self.ctx.repo.marcar_paso(trabajo_id, self.paso, "hecho" if estado == "cerrado_corte" else "fallido")
            self.ctx.resumen[f"corte_{carril['codigo'].lower()}"] = {"cerrados": cerrados, "fallidos": fallidos}
            self.log.info("CORTE_RESUMEN", f"{carril['codigo']}: {cerrados} cerrados, {fallidos} fallidos",
                          paso="IT-04")

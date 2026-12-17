"""Veflo Trace Integration API v1. Una clave de escritura por espacio (D-18).

Reglas del producto que respeta este cliente:
- La actualización reemplaza todas las respuestas del formulario destino: se lee y se reenvía completo.
- Control de concurrencia por token de versión: un 409 se relee y se reintenta una vez.
- Cerrar sigue las reglas de pantalla: 409 si un escalamiento bloquea el cierre.
Las rutas son configurables (trace.rutas) para alinearlas con la guía rev. 9 sin tocar código.
"""
from __future__ import annotations

import urllib.parse

from ..core.errors import ApiFallida, AuthRechazada, ConfiguracionFaltante, ConflictoVersion
from ..core.secrets import Secreto
from .http import ClienteHttp, campo, multipart


class TraceApi(ClienteHttp):
    def __init__(self, url_base: str, clave: Secreto, rutas: dict, **kw):
        if not url_base:
            raise ConfiguracionFaltante("Falta CGT13_TRACE_URL")
        super().__init__(url_base.rstrip("/") + "/api/v1", recurso="TRACE", **kw)
        self._clave, self.rutas = clave, rutas

    def cabeceras(self) -> dict:
        return {"X-Api-Key": self._clave.revelar()}

    def _ruta(self, nombre: str, **valores) -> str:
        ruta = self.rutas[nombre]
        for k, v in valores.items():
            ruta = ruta.replace("{" + k + "}", urllib.parse.quote(str(v), safe=""))
        return ruta

    def _validar(self, r, operacion: str):
        datos = r.json() if r.cuerpo else {}
        if 200 <= r.estado < 300:
            return datos
        razon = campo(datos, "reason", "code", defecto="") if isinstance(datos, dict) else ""
        if r.estado == 401:
            raise AuthRechazada(f"Trace rechazó la clave de API ({razon})", recurso="TRACE")
        if r.estado == 403:
            raise ConfiguracionFaltante(f"Clave de Trace sin permiso o sin espacio activo ({razon})")
        if r.estado == 409 and "concurr" in str(razon).lower():
            raise ConflictoVersion(f"Trace: conflicto de versión en {operacion}", estado_http=409, razon=razon,
                                   recurso="TRACE")
        raise ApiFallida(f"Trace respondió HTTP {r.estado} {razon} en {operacion}", estado_http=r.estado,
                         razon=str(razon), recurso="TRACE")

    # ------------------------------------------------------------------ lectura
    def formulario(self) -> dict:
        return self._validar(self.enviar("GET", self._ruta("formulario")), "formulario")

    def caso(self, codigo: str, con_formularios: bool = True) -> dict | None:
        r = self.enviar("GET", self._ruta("caso", codigo=codigo),
                        consulta={"includeForms": "true" if con_formularios else None})
        if r.estado == 404:
            return None
        return self._validar(r, "caso")

    def casos(self, **filtros):
        """Recorre el cursor de la consulta por páginas y deduplica por código."""
        consulta, vistos = dict(filtros), set()
        while True:
            pagina = self._validar(self.enviar("GET", self._ruta("casos"), consulta=consulta), "casos")
            for item in campo(pagina, "Items", defecto=[]) or []:
                codigo = campo(item, "CaseCode")
                if codigo and codigo not in vistos:
                    vistos.add(codigo)
                    yield item
            cursor = campo(pagina, "NextCursor")
            if not cursor:
                return
            consulta = {"cursor": cursor}

    # ------------------------------------------------------------------ escritura
    def crear_caso(self, campos: dict[str, str], *, idempotency_key: str) -> str:
        """Crea el caso con el formulario de creación. La clave de reintento evita duplicados (24 h)."""
        cuerpo, tipo = multipart(campos)
        r = self.enviar("POST", self._ruta("crear"), cuerpo=cuerpo, tipo=tipo,
                        extra={"Idempotency-Key": idempotency_key})
        codigo = campo(self._validar(r, "crear_caso"), "CaseCode", "caseCode")
        if not codigo:
            raise ApiFallida("Trace no devolvió el código del caso", recurso="TRACE")
        return codigo

    def actualizar(self, codigo: str, cuerpo: dict) -> dict:
        return self._validar(self.enviar("PATCH", self._ruta("actualizar", codigo=codigo), json_cuerpo=cuerpo),
                             "actualizar")

    def completar_paso(self, codigo: str, respuestas: dict[str, str], *, respuesta_gestion: str | None = None,
                       campo_gestion: str = "ResponseCase") -> dict:
        """Lee el caso, conserva las respuestas del formulario actual, aplica las nuevas y completa el paso.
        Ante conflicto de versión relee y reintenta una vez."""
        for intento in (1, 2):
            caso = self.caso(codigo)
            if caso is None:
                raise ApiFallida(f"El caso {codigo} no existe", estado_http=404, recurso="TRACE")
            cuerpo = {
                "Fields": fusionar_respuestas(formulario_actual(caso), respuestas),
                "CompleteStep": True,
                "ExpectedConcurrencyToken": campo(caso, "ConcurrencyToken", "Version"),
            }
            if respuesta_gestion is not None:
                cuerpo[campo_gestion] = respuesta_gestion
            try:
                return self.actualizar(codigo, cuerpo)
            except ConflictoVersion:
                if intento == 2:
                    raise
        raise AssertionError("inalcanzable")


def formulario_actual(caso: dict) -> list[dict]:
    """Respuestas guardadas del formulario del paso actual (lista de {Question, Answer})."""
    paso = campo(caso, "CurrentStep", "Step", defecto={}) or {}
    nombre_paso = campo(paso, "Name") if isinstance(paso, dict) else paso
    for form in campo(caso, "Forms", defecto=[]) or []:
        if not nombre_paso or campo(form, "Step", "StepName") == nombre_paso:
            return list(campo(form, "Fields", "Answers", defecto=[]) or [])
    return []


def fusionar_respuestas(guardadas: list[dict], nuevas: dict[str, str]) -> list[dict]:
    """Reenvía el formulario completo: lo guardado más lo nuevo (lo nuevo gana)."""
    salida = {campo(f, "Question", "Name"): campo(f, "Answer", "Value") for f in guardadas}
    salida.update(nuevas)
    return [{"Question": k, "Answer": v} for k, v in salida.items() if k]

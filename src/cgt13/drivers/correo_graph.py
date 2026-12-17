"""Buzón de Despacho 2 por Microsoft Graph (DEP-10). Credencial de aplicación (client credentials)."""
from __future__ import annotations

import base64
import re
import time
import urllib.parse

from ..core.errors import ApiFallida, AuthRechazada
from ..core.secrets import Secreto
from .http import ClienteHttp, campo


class CorreoGraph(ClienteHttp):
    def __init__(self, url_base: str, buzon: str, *, tenant: Secreto, cliente: Secreto, secreto: Secreto, **kw):
        super().__init__(url_base, recurso="CORREO", **kw)
        self.buzon = buzon
        self._tenant, self._cliente, self._secreto = tenant, cliente, secreto
        self._token, self._vence = "", 0.0

    def cabeceras(self) -> dict:
        if time.monotonic() >= self._vence:
            self._renovar_token()
        return {"Authorization": f"Bearer {self._token}"}

    def _renovar_token(self) -> None:
        url = f"https://login.microsoftonline.com/{self._tenant.revelar()}/oauth2/v2.0/token"
        cuerpo = urllib.parse.urlencode({
            "client_id": self._cliente.revelar(), "client_secret": self._secreto.revelar(),
            "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}).encode()
        r = self._t("POST", url, {"Content-Type": "application/x-www-form-urlencoded"}, cuerpo, self.timeout)
        if r.estado != 200:
            raise AuthRechazada(f"Microsoft Graph rechazó la aplicación (HTTP {r.estado})", recurso="CORREO")
        datos = r.json()
        self._token, self._vence = datos["access_token"], time.monotonic() + int(datos.get("expires_in", 3600)) - 120

    def _ok(self, r, operacion):
        if 200 <= r.estado < 300:
            return r.json() if r.cuerpo else {}
        raise ApiFallida(f"Graph respondió HTTP {r.estado} en {operacion}", estado_http=r.estado, recurso="CORREO")

    def buscar(self, *, asunto_regex: str, remitentes: list[str], desde_iso: str) -> list[dict]:
        """Correos con adjunto recibidos desde una fecha, filtrados por remitente y asunto."""
        consulta = {"$filter": f"receivedDateTime ge {desde_iso} and hasAttachments eq true",
                    "$select": "id,subject,from,receivedDateTime", "$orderby": "receivedDateTime desc", "$top": 50}
        datos = self._ok(self.enviar("GET", f"/users/{self.buzon}/messages", consulta=consulta), "buscar")
        patron = re.compile(asunto_regex)
        permitidos = {r.lower() for r in remitentes}
        salida = []
        for m in campo(datos, "value", defecto=[]):
            remitente = (((m.get("from") or {}).get("emailAddress") or {}).get("address") or "").lower()
            if patron.search(m.get("subject") or "") and (not permitidos or remitente in permitidos):
                salida.append(m)
        return salida

    def adjuntos(self, id_mensaje: str) -> list[tuple[str, bytes]]:
        datos = self._ok(self.enviar("GET", f"/users/{self.buzon}/messages/{id_mensaje}/attachments"), "adjuntos")
        return [(a["name"], base64.b64decode(a["contentBytes"])) for a in campo(datos, "value", defecto=[])
                if a.get("contentBytes")]

    def enviar_correo(self, *, para: list[str], cc: list[str], asunto: str, html: str,
                      adjuntos: list[tuple[str, bytes]] = ()) -> None:
        mensaje = {
            "subject": asunto, "body": {"contentType": "HTML", "content": html},
            "toRecipients": [{"emailAddress": {"address": d}} for d in para],
            "ccRecipients": [{"emailAddress": {"address": d}} for d in cc],
            "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": n,
                             "contentBytes": base64.b64encode(b).decode()} for n, b in adjuntos],
        }
        self._ok(self.enviar("POST", f"/users/{self.buzon}/sendMail", json_cuerpo={"message": mensaje}), "enviar")

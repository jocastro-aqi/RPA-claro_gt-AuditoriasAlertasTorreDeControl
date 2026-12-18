import json
from datetime import date
from pathlib import Path

import pytest

from cgt13.core.config import Config, leer_json
from cgt13.core.errors import AuthRechazada, CambioContrasenaRequerido, CuentaBloqueada, LlamadaNoDisponible, PantallaInesperada
from cgt13.core.secrets import Secreto
from cgt13.drivers.genesys import (GenesysApi, Grabacion, clasificar_pantalla, clasificar_rechazo, duracion_mp3,
                                   id_desde_memo, id_interaccion, totp)
from cgt13.piezas.rpa03_genesys import Rpa03

from fakes import TransporteFalso

ID = "0b6c2a1e-7d3f-4c55-9a10-2f4e8b7c6d51"
DEF = leer_json("config/genesys.json")


def mp3(segundos: int, kbps: int = 32) -> bytes:
    """Cabecera ID3 vacía + tramas MPEG-1 capa III de tasa constante."""
    indice = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128].index(kbps)
    trama = bytes([0xFF, 0xFB, indice << 4 | 0x04, 0x00])
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + trama + b"\x00" * (segundos * kbps * 1000 // 8 - 4)


def test_id_desde_enlace_y_memo():
    assert id_interaccion(f"https://apps.mypurecloud.com/directory/#/analytics/interactions/{ID.upper()}/admin") == ID
    memo = (f"TEC: 123 / ID: https://x.pure.cloud/engage/admin/{'1' * 8}-1111-1111-1111-{'1' * 12} cliente no está "
            f"ID DE CLIENTE: https://x.pure.cloud/analytics/{ID} DESPACHO 9")
    assert id_desde_memo(memo, "ID DE CLIENTE:") == ID          # no el «ID:» del técnico (D-15)
    assert id_desde_memo("memo sin enlace", "ID DE CLIENTE:") is None
    with pytest.raises(LlamadaNoDisponible):
        id_interaccion("sin id")


def test_totp_rfc6238():
    semilla = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"                  # vector de prueba del RFC
    assert totp(semilla, instante=59) == "287082"
    assert totp(semilla, instante=1111111109) == "081804"


def test_duracion_mp3_y_archivo_invalido():
    assert duracion_mp3(mp3(120)) == pytest.approx(120, abs=0.5)
    with pytest.raises(PantallaInesperada):
        duracion_mp3(b"<html>sesion expirada</html>")


@pytest.mark.parametrize("titulo,esperado", [
    ("Iniciar sesión", "usuario"), ("Sign In", "usuario"),
    ("Verifique su identidad con Contraseña", "clave"),       # «contraseña» gana a «verifique»
    ("Verify it's you with a security method", "metodo"),
    ("Verificar con Google Authenticator", "mfa"), ("", ""),
])
def test_pantallas_de_okta_en_dos_idiomas(titulo, esperado):
    assert clasificar_pantalla(titulo, DEF["login"]["pantallas"]) == esperado


@pytest.mark.parametrize("texto,error", [
    ("Unable to sign in", AuthRechazada), ("Your password has expired", CambioContrasenaRequerido),
    ("Su cuenta está bloqueada", CuentaBloqueada),
])
def test_rechazos_de_okta_no_se_reintentan(texto, error):
    with pytest.raises(error):
        clasificar_rechazo(texto, DEF["login"]["marcadores"], "rpa03-genesys")


def test_api_pide_lote_espera_y_baja(tmp_path):
    t = TransporteFalso([
        ("POST", "login.mypurecloud.com/oauth/token", 200, {"access_token": "tk", "expires_in": 3600}),
        ("POST", "/recording/batchrequests", 200, {"id": "job1"}),
        ("GET", "/recording/batchrequests/job1", 200, {"expectedResultCount": 1, "resultCount": 0}),
        ("GET", "/recording/batchrequests/job1", 200, {"expectedResultCount": 1, "resultCount": 1, "results": [
            {"conversationId": ID, "recordingId": "r1", "resultUrl": "https://s3.example/firmado"}]}),
        ("GET", "https://s3.example/firmado", 200, mp3(30)),
    ])
    api = GenesysApi("mypurecloud.com", Secreto("cid"), Secreto("sec"), transporte=t, dormir=lambda s: None)
    api.iniciar_sesion()
    g = api.descargar(ID, tmp_path)
    assert g.ruta.read_bytes()[:3] == b"ID3" and g.duracion_seg == pytest.approx(30, abs=0.5)
    assert t.peticiones[0][2]["Authorization"].startswith("Basic ")
    assert t.peticiones[1][2]["Authorization"] == "Bearer tk"
    assert "Authorization" not in t.peticiones[-1][2]          # la URL firmada no lleva el token


def test_api_sin_permiso_es_llamada_no():
    t = TransporteFalso([
        ("POST", "/oauth/token", 200, {"access_token": "tk"}),
        ("POST", "/recording/batchrequests", 200, {"id": "j"}),
        ("GET", "/recording/batchrequests/j", 200, {"expectedResultCount": 1, "resultCount": 1,
                                                    "results": [{"errorMsg": "Missing permission"}]}),
    ])
    api = GenesysApi("mypurecloud.com", Secreto("c"), Secreto("s"), transporte=t, dormir=lambda s: None)
    with pytest.raises(LlamadaNoDisponible) as e:
        api.descargar(ID, Path("."))
    assert e.value.motivo == "SIN_PERMISO_GRABACION"


# ---------------------------------------------------------------- pieza RPA-03
class Db:
    def __init__(self, filas):
        self.filas, self.cambios = filas, []

    def consultar(self, sql, params=()):
        return self.filas

    def ejecutar(self, sql, params=()):
        self.cambios.append((sql.split("SET ")[1].split(",")[0], params))


class Repo:
    def __init__(self, filas):
        self.db, self.pasos = Db(filas), []

    def marcar_paso(self, trabajo_id, paso, estado, resultado=None):
        self.pasos.append((trabajo_id, paso, estado, resultado))


class Log:
    def __init__(self):
        self.eventos = []

    def info(self, evento, *a, **k):
        self.eventos.append(evento)

    aviso = error = info


class Ctx:
    def __init__(self, repo):
        self.repo, self.config, self.log = repo, Config.cargar(), Log()
        self.pieza, self.carril, self.fecha = "RPA-03", None, date(2026, 12, 18)
        self.resumen = {"procesados": 0, "excepciones": 0}

    def latir(self):
        pass


class GenesysFalso:
    def __init__(self, fallas):
        self.fallas, self.pedidos = fallas, []

    def descargar(self, ident, carpeta, fecha):
        self.pedidos.append((ident, fecha))
        if ident in self.fallas:
            raise self.fallas[ident]
        return Grabacion(ident, carpeta / f"{ident}.mp3", 95.0, {"Cola": "X"})


def test_rpa03_descarga_y_marca_no_a_los_de_guatemala(tmp_path, monkeypatch):
    monkeypatch.setattr("cgt13.piezas.rpa03_genesys.carpeta_runtime", lambda *p: tmp_path)
    filas = [(1, 10, "id-ok", {"fecha_llamada": "2026-12-17T09:30:00-05:00"}, "SUSPENDIDAS", "26814106"),
             (2, 11, "id-gt", None, "INACTIVAS", "26814107"),
             (3, 12, "id-roto", None, "INACTIVAS", "26814108")]
    repo = Repo(filas)
    pieza = Rpa03(Ctx(repo))
    falso = GenesysFalso({"id-gt": LlamadaNoDisponible("SIN_PERMISO_GRABACION", "asesor GT"),
                          "id-roto": PantallaInesperada("cambió la pantalla")})
    pieza.genesys = lambda: falso
    pieza.ejecutar()
    assert falso.pedidos[0] == ("id-ok", date(2026, 12, 17))
    estados = [c[0] for c in repo.db.cambios]
    assert estados == ["estado = 'descargada'", "estado = 'bloqueada'", "estado = 'fallida' WHERE id = %s"]
    assert json.loads(repo.db.cambios[1][1][0]) == {"llamada": "no", "motivo": "SIN_PERMISO_GRABACION"}
    assert [(p[1], p[2]) for p in repo.pasos] == [("S3-03", "hecho"), ("I3-03", "hecho"), ("I3-03", "fallido")]
    assert pieza.ctx.resumen == {"procesados": 1, "excepciones": 1, "sin_llamada": 1}


def test_rpa03_sin_pendientes_no_abre_genesys():
    pieza = Rpa03(Ctx(Repo([])))
    pieza.genesys = lambda: pytest.fail("no debía abrir Genesys")
    pieza.ejecutar()
    assert pieza.ctx.log.eventos == ["SIN_LLAMADAS"]

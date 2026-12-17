import json
from datetime import datetime, timezone

import pytest

from cgt13.core.config import Config
from cgt13.core.errors import AuthRechazada, ConflictoVersion, CuotaAgotada
from cgt13.core.secrets import Secreto
from cgt13.drivers.echo_api import Audio, EchoApi
from cgt13.drivers.trace_api import TraceApi

from fakes import TransporteFalso

RUTAS = Config.cargar().obtener("trace.rutas")
CASO = {"CaseCode": "TRC-1", "ConcurrencyToken": "v1", "CurrentStep": {"Name": "Gestión final"},
        "Forms": [{"Step": "Gestión final", "Fields": [{"Question": "Hallazgo", "Answer": "x"}]}]}


def trace(respuestas):
    t = TransporteFalso(respuestas)
    return t, TraceApi("https://trace", Secreto("k"), RUTAS, transporte=t, dormir=lambda s: None)


def test_completar_paso_reenvia_formulario_completo():
    t, api = trace([("GET", "/case/TRC-1", 200, CASO), ("PATCH", "/case/TRC-1", 200, {"ok": True})])
    api.completar_paso("TRC-1", {"Resultado de la revisión": "Excede el limite de productividad"},
                       respuesta_gestion="Cerrado por Agente IA")
    cuerpo = json.loads(t.peticiones[1][3])
    assert cuerpo["CompleteStep"] is True and cuerpo["ExpectedConcurrencyToken"] == "v1"
    assert {"Question": "Hallazgo", "Answer": "x"} in cuerpo["Fields"]          # no se pierde lo guardado
    assert cuerpo["ResponseCase"] == "Cerrado por Agente IA"
    assert t.peticiones[0][2]["X-Api-Key"] == "k"


def test_conflicto_de_version_relee_una_vez():
    conflicto = {"reason": "ConcurrencyConflict"}
    t, api = trace([("GET", "/case/TRC-1", 200, CASO), ("PATCH", "/case/TRC-1", 409, conflicto),
                    ("GET", "/case/TRC-1", 200, CASO), ("PATCH", "/case/TRC-1", 409, conflicto)])
    with pytest.raises(ConflictoVersion):
        api.completar_paso("TRC-1", {})
    assert [p[0] for p in t.peticiones] == ["GET", "PATCH", "GET", "PATCH"]


def test_clave_rechazada():
    _, api = trace([("GET", "/case/form", 401, {"reason": "InvalidKey"})])
    with pytest.raises(AuthRechazada):
        api.formulario()


def test_echo_carga_completa_y_cuota(tmp_path):
    audio = tmp_path / "26814106.mp3"
    audio.write_bytes(b"ID3audio")
    a = Audio(audio, 120.5, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc), "CGT13-26814106-abc")
    t = TransporteFalso([
        ("POST", "/Integration/upload", 200, {"success": True, "data": {
            "batchId": "VE_1", "urls": [{"fileName": "26814106.mp3", "url": "https://s3/put"}]}}),
        ("PUT", "https://s3/put", 200, b""),
        ("POST", "/batch/VE_1/complete", 200, {"success": True, "data": {"rejectedFiles": []}}),
    ])
    echo = EchoApi("https://echo/api", Secreto("k"), transporte=t)
    assert echo.cargar("seg-1", [a]) == "VE_1"
    archivo = json.loads(t.peticiones[0][3])["files"][0]
    assert archivo["durationSeconds"] == 120.5 and archivo["callDateTime"].endswith("+00:00")
    assert json.loads(t.peticiones[2][3]) == [{"fileName": "26814106.mp3", "status": "success"}]

    sin_minutos = TransporteFalso([("POST", "/Integration/upload", 429, {"message": "PLAN_MINUTES_EXCEEDED"})])
    with pytest.raises(CuotaAgotada):
        EchoApi("https://echo/api", Secreto("k"), transporte=sin_minutos).cargar("seg-1", [a])

from datetime import date

import pytest

from cgt13.core.config import Config
from cgt13.core.errors import ApiFallida, ConflictoVersion
from cgt13.drivers.eta import clasificar_login, leer_export
from cgt13.core.errors import SesionTomada
from cgt13.core.secrets import Credencial, Secreto
from cgt13.piezas.int_corte import IntCorte
from cgt13.piezas.int_cierre import valor_columna


class DbFalsa:
    def __init__(self, abiertos):
        self.abiertos, self.actualizados = abiertos, []

    def consultar(self, sql, params=()):
        return self.abiertos

    def ejecutar(self, sql, params=()):
        self.actualizados.append(params)


class RepoFalso:
    def __init__(self, abiertos):
        self.db = DbFalsa(abiertos)
        self.pasos = []

    def carriles(self):
        return [{"codigo": "SUSPENDIDAS", "trace_clave": "trace-suspendidas", "zona_horaria": "America/Bogota"}]

    def marcar_paso(self, trabajo_id, paso, estado, resultado=None):
        self.pasos.append((trabajo_id, estado))


class LogFalso:
    def __init__(self):
        self.eventos = []

    def info(self, evento, *a, **k):
        self.eventos.append(evento)

    aviso = info


class Ctx:
    def __init__(self, repo):
        self.repo, self.config, self.log = repo, Config.cargar(), LogFalso()
        self.pieza, self.carril, self.fecha, self.resumen = "INT-CORTE", None, date(2026, 12, 17), {}


class TraceFalso:
    def __init__(self, fallas):
        self.fallas, self.llamadas = fallas, []

    def completar_paso(self, codigo, respuestas, **kw):
        self.llamadas.append((codigo, respuestas, kw))
        if codigo in self.fallas:
            raise self.fallas[codigo]


def test_corte_cierra_y_deja_al_supervisor_los_que_no_puede():
    repo = RepoFalso([(1, "TRC-1"), (2, "TRC-2")])
    pieza = IntCorte(Ctx(repo))
    falso = TraceFalso({"TRC-2": ConflictoVersion("escalamiento", estado_http=409)})
    pieza.trace = lambda carril: falso
    pieza.ejecutar()
    assert falso.llamadas[0][1] == {"Resultado de la revisión": "Excede el limite de productividad"}
    assert falso.llamadas[0][2]["respuesta_gestion"] == "Cerrado por Agente IA"
    assert repo.pasos == [(1, "hecho"), (2, "fallido")]
    assert pieza.ctx.resumen["corte_suspendidas"] == {"cerrados": 1, "fallidos": 1}


def test_corte_se_detiene_si_trace_no_responde():
    repo = RepoFalso([(1, "TRC-1"), (2, "TRC-2")])
    pieza = IntCorte(Ctx(repo))
    pieza.trace = lambda carril: TraceFalso({"TRC-1": ApiFallida("caído", estado_http=503)})
    with pytest.raises(ApiFallida):
        pieza.ejecutar()
    assert repo.pasos == []


def test_columnas_del_consolidado_por_configuracion():
    caso = {"CaseCode": "TRC-9", "Forms": [{"Fields": [{"Question": "Hallazgo", "Answer": "memo incompleto"}]}]}
    assert valor_columna("orden", "26814106", caso, {}) == "26814106"
    assert valor_columna("caso:CaseCode", "", caso, {}) == "TRC-9"
    assert valor_columna("respuesta:hallazgo", "", caso, {}) == "memo incompleto"
    assert valor_columna("dato:pisa_estado", "", caso, {"pisa_estado": "ABIERTA"}) == "ABIERTA"


def test_eta_sesion_tomada_y_export(tmp_path):
    marcadores = {"auth_rechazada": ["CREDENCIALES NO VALIDAS"], "cambio_requerido": ["CHANGE PASSWORD"],
                  "sesion_tomada": ["SE HA SUPERADO EL NUMERO MAXIMO DE SESIONES"]}
    with pytest.raises(SesionTomada):
        clasificar_login("Se ha superado el número máximo de sesiones", marcadores,
                         Credencial("rpa02-eta", "u", Secreto("p")))
    csv = tmp_path / "e.csv"
    csv.write_text("﻿Estado,ORDEN DE TRABAJO\nSuspendido,PISAOS1\nSuspendido,PISAOS2\n", encoding="utf-8")
    assert len(leer_export(csv, 2, "Suspendido").filas) == 2

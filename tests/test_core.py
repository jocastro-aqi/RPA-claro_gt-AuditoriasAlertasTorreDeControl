import pytest

from cgt13.core.config import Config
from cgt13.core.errors import AppNoDisponible, AuthRechazada, SecretoNoDisponible
from cgt13.core.reintentos import con_reintentos
from cgt13.core.secrets import SecretosEntorno
from cgt13.core.texto import normalizar, solo_digitos


def test_config_por_defecto_y_capas_de_bd():
    filas = [
        ("operacion.horario.corte", "global", "", '"16:00"'),
        ("muestra.top", "carril", "SUSPENDIDAS", "3"),
        ("muestra.top", "carril", "INACTIVAS", "9"),
        ("operacion.horario.corte", "pieza", "INT-CORTE", '"16:30"'),
    ]
    c = Config.cargar(filas, pieza="INT-CORTE", carril="SUSPENDIDAS")
    assert c.obtener("operacion.horario.corte") == "16:30"          # pieza gana a global
    assert c.obtener("muestra.top") == 3                            # solo el carril propio
    assert c.obtener("trace.corte.valor_gestion") == "Cerrado por Agente IA"
    assert c.obtener("no.existe", None) is None


def test_secretos_no_se_imprimen():
    s = SecretosEntorno({"CGT13_SECRET_RPA01_PISA_USER": "u1", "CGT13_SECRET_RPA01_PISA_PASSWORD": "x"})
    cred = s.credencial("rpa01-pisa")
    assert cred.usuario == "u1" and cred.contrasena.revelar() == "x"
    assert "x" not in repr(cred)
    with pytest.raises(SecretoNoDisponible):
        s.credencial("rpa02-eta")


def test_reintenta_tecnicos_y_no_credenciales():
    llamadas = []

    def falla_tecnica():
        llamadas.append(1)
        raise AppNoDisponible("caído")

    with pytest.raises(AppNoDisponible):
        con_reintentos(falla_tecnica, veces=2, dormir=lambda s: None)
    assert len(llamadas) == 3

    llamadas.clear()

    def falla_credencial():
        llamadas.append(1)
        raise AuthRechazada("no")

    with pytest.raises(AuthRechazada):
        con_reintentos(falla_credencial, veces=2, dormir=lambda s: None)
    assert len(llamadas) == 1


def test_normalizacion():
    assert normalizar("  Información  de inicio ") == "INFORMACION DE INICIO"
    assert solo_digitos("PISAOS26814106") == "26814106"

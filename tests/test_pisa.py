import pytest

from cgt13.core.config import leer_json
from cgt13.core.errors import AuthRechazada, DatoNoExiste, SesionTomada
from cgt13.core.secrets import Credencial, Secreto
from cgt13.drivers.pisa import PisaDriver

from fakes import CLAVE, INICIO, MENU, USUARIO, TerminalFalsa, pantalla

CRED = Credencial("rpa01-pisa", "SRVPISA", Secreto("clave"))
CAMPOS_LOGIN = {"inicio": [USUARIO, CLAVE]}


def driver(pantallas, transiciones, campos=None):
    t = TerminalFalsa({"inicio": INICIO, "menu": MENU, **pantallas}, transiciones, campos={**CAMPOS_LOGIN, **(campos or {})})
    reloj = iter(range(10_000))
    return t, PisaDriver(t, leer_json("config/pisa.json"), timeout=3, dormir=lambda s: None, reloj=lambda: next(reloj))


def test_login_con_aviso_de_vencimiento():
    avisos = []
    info = pantalla("Información de inicio de sesión", "La contraseña caduca en 5 días")
    t, d = driver({"info": info}, {("inicio", "tecla", "ENTER"): "info", ("info", "tecla", "ENTER"): "menu"})
    d.al_aviso_vencimiento = avisos.append
    d.iniciar_sesion(CRED)
    assert t.actual == "menu" and avisos == [5]
    assert t.escrito[(7, 53)] == "clave"           # contraseña en su campo, no con Tab


@pytest.mark.parametrize("texto,error", [
    ("CPF1120 Contraseña no correcta", AuthRechazada),
    ("CPF1220 Dispositivo en uso", SesionTomada),
])
def test_login_rechazado_no_insiste(texto, error):
    t, d = driver({"rechazo": pantalla(texto)}, {("inicio", "tecla", "ENTER"): "rechazo"})
    with pytest.raises(error):
        d.iniciar_sesion(CRED)
    assert t.teclas.count("ENTER") == 1


def test_tecla_que_modifica_la_orden_esta_bloqueada():
    _, d = driver({}, {})
    with pytest.raises(ValueError):
        d._tecla("F4")


def _orden(estado):
    return pantalla("CONSULTA/ACTUALIZACION DE ORDEN DE SERVICIO", f"   {estado}   ETAPA: IN",
                    "SELECCIONE UNA DE LAS OPCIONES")


MENU_OS = pantalla("ORDEN DE SERVICIO", "1. CONSULTA/CAPTURA DE O/S", "98. REGRESAR AL MENU PREVIO")
CONSULTA = pantalla("CONSULTA/ACTUALIZACION DE ORDEN DE SERVICIO", "NUMERO ORDEN DE SERVICIO", "SUB-ORDEN")


def test_ruta_abrir_orden_lee_estado_y_vuelve_al_menu():
    t, d = driver({"menu_os": MENU_OS, "consulta": CONSULTA, "orden": _orden("* INACTIVO *")}, {
        ("menu", "opcion", "3"): "menu_os", ("menu_os", "opcion", "1"): "consulta",
        ("consulta", "opcion", "26814106"): "orden", ("orden", "tecla", "F1"): "consulta",
        ("consulta", "tecla", "F7"): "menu_os", ("menu_os", "opcion", "98"): "menu"})
    t.actual = "menu"
    lectura = d.ejecutar_ruta("abrir_orden", "26814106")
    assert lectura.estado == "INACTIVA"
    d.ir_a_menu()
    assert t.actual == "menu"


def test_orden_inexistente_es_dato_no_existe():
    t, d = driver({"menu_os": MENU_OS, "consulta": CONSULTA,
                   "no": pantalla("CONSULTA/ACTUALIZACION DE ORDEN DE SERVICIO", "Orden No Existente")}, {
        ("menu", "opcion", "3"): "menu_os", ("menu_os", "opcion", "1"): "consulta",
        ("consulta", "opcion", "11111111"): "no"})
    t.actual = "menu"
    with pytest.raises(DatoNoExiste):
        d.ejecutar_ruta("abrir_orden", "11111111")


def test_memos_inactivas_avanza_con_enter_hasta_none():
    memos = [pantalla("BUSQUEDA DE O/S - PANTALLA DETALLADA", "MEMOS", f"memo {i}", "pie") for i in (1, 2)]
    fin = pantalla("BUSQUEDA DE O/S - PANTALLA DETALLADA", "MEMOS", "NONE", "pie")
    seq = iter(["m2", "fin"])
    busqueda = pantalla("BUSQUEDA DE O/S", "Numero de orden", "Solo ordenes abiertas")
    t, d = driver({"menu_os": MENU_OS, "consulta": CONSULTA, "busqueda": busqueda, "m1": memos[0], "m2": memos[1],
                   "fin": fin}, {
        ("menu", "opcion", "3"): "menu_os", ("menu_os", "opcion", "1"): "consulta",
        ("consulta", "tecla", "F11"): "busqueda", ("busqueda", "tecla", "F6"): "m1",
        ("m1", "tecla", "ENTER"): lambda: next(seq), ("m2", "tecla", "ENTER"): lambda: next(seq)},
        campos={"busqueda": [USUARIO, CLAVE.__class__(8, 53, 1, False)]})
    t.actual = "menu"
    lectura = d.ejecutar_ruta("memos_inactivas", "26814106")
    assert len(lectura.paginas["memos"]) == 3
    assert t.escrito[(8, 53)] == "N"                 # solo órdenes abiertas = N

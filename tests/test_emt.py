"""Proves del parser d'EMT. La resposta d'exemple és SINTÈTICA (estructura de l'endpoint SAE), no una captura real."""
import pytest

from app.emt import EmtError, parse_arrivals

BASE = """<?xml version="1.0" encoding="UTF-8"?>
<estimacion><buses>{rows}</buses></estimacion>"""


def bus(linea="99", destino="P. Congressos", minutos="", hora="", error=""):
    return (f"<bus><linea>{linea}</linea><destino>{destino}</destino><minutos>{minutos}</minutos>"
            f"<horaLlegada>{hora}</horaLlegada><error>{error}</error></bus>")


def parse(*rows):
    return parse_arrivals(BASE.format(rows="".join(rows)).encode("utf-8"))


def test_minuts_i_proximo():
    r = parse(bus(destino="Benimàmet", minutos="Próximo"), bus(minutos="9 min."))
    assert r[0] == {"linea": "99", "destino": "Benimàmet", "minutos": 0}
    assert r[1]["minutos"] == 9


def test_hora_estimada():
    assert parse(bus(linea="N4", hora="23:32"))[0]["horaLlegada"] == "23:32"


def test_files_amb_error_o_sense_temps_s_ometen():
    r = parse(bus(error="sin servicio"), bus(minutos="x"), bus(minutos=""), bus(minutos="5 min."))
    assert [x["minutos"] for x in r] == [5]


def test_mojibake_en_destino():
    ok = "Pass. Marítim"
    roto = ok.encode("utf-8").decode("latin-1")
    assert parse(bus(destino=roto, minutos="3 min."))[0]["destino"] == ok
    assert parse(bus(destino=ok, minutos="3 min."))[0]["destino"] == ok   # ja correcte: no es toca


def test_estructura_plana_sense_wrapper():
    xml = "<estimacion>" + bus(minutos="2 min.") + "</estimacion>"
    assert parse_arrivals(xml.encode())[0]["minutos"] == 2


@pytest.mark.parametrize("body", [b"<html>cap</html>", b"no es xml", b""])
def test_resposta_invalida_llança_EmtError(body):
    with pytest.raises(EmtError):
        parse_arrivals(body)

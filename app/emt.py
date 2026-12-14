"""Client del temps real d'EMT València (SAE): pròximes arribades per número de parada.

Consulta el mateix servei que alimenta els panells de parada i el visor de l'EMT. És un endpoint
**no documentat** i pot canviar sense avís; per això l'URL és configurable (variable d'entorn
`EMT_RT_URL` o paràmetre `url`). Només usa la biblioteca estàndard.

Cada arribada torna com un dict amb les claus:
  linea        número de línia (str)
  destino      destinació (str)
  minutos      int, minuts fins a l'arribada (0 = «Próximo»)      -- o bé --
  horaLlegada  "HH:MM", hora estimada quan encara és lluny
"""
from __future__ import annotations

import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

log = logging.getLogger("emt")

DEFAULT_URL = "https://www.emtvalencia.es/EMT/mapfunctions/MapUtilsPetitions.php?sec=getSAE"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "es-ES,es;q=0.8,ca;q=0.6",
    "Referer": "https://www.emtvalencia.es",
}


class EmtError(Exception):
    pass


def _fix_mojibake(s: str) -> str:
    """Arregla destinacions UTF-8 llegides com a latin-1 («MarÃ­tim» -> «Marítim»); si no cal, no toca res."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def parse_arrivals(body: bytes | str) -> list[dict]:
    """Converteix la resposta XML (`<estimacion>…<bus>…</bus>…</estimacion>`) en una llista d'arribades.

    Les files amb error o sense temps utilitzable s'ometen (no fan fallar la resta).
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise EmtError(f"resposta XML no vàlida: {e}") from e
    if root.tag != "estimacion":
        raise EmtError(f"resposta inesperada (arrel <{root.tag}>)")

    out: list[dict] = []
    for bus in root.iter("bus"):
        err = (bus.findtext("error") or "").strip()
        linea = (bus.findtext("linea") or "").strip()
        if err or not linea:
            if err:
                log.debug("EMT fila amb error: %s", err)
            continue
        row = {"linea": linea, "destino": _fix_mojibake((bus.findtext("destino") or "").strip())}

        minutos = (bus.findtext("minutos") or "").strip()
        hora = (bus.findtext("horaLlegada") or "").strip()
        if minutos:
            m = re.search(r"(\d+)", minutos)
            if m:
                row["minutos"] = int(m.group(1))
            elif minutos[:2].lower() == "pr":       # «Próximo» / «Pròxim»: arriba ja
                row["minutos"] = 0
            else:
                continue
        elif re.fullmatch(r"\d{1,2}:\d{2}", hora):
            row["horaLlegada"] = hora
        else:
            continue
        out.append(row)
    return out


class EmtClient:
    def __init__(self, url: str | None = None, timeout: float = 8.0):
        self.url = url or os.environ.get("EMT_RT_URL") or DEFAULT_URL
        self.timeout = timeout

    def bus_times(self, stop: int | str, line: str | None = None) -> list[dict]:
        """Pròximes arribades a la parada `stop` (opcionalment només la línia `line`)."""
        params = {"parada": str(stop), "adaptados": "false"}
        if line:
            params["linea"] = str(line)
        url = self.url + ("&" if "?" in self.url else "?") + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=self.timeout) as r:
                return parse_arrivals(r.read())
        except urllib.error.HTTPError as e:
            raise EmtError(f"HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise EmtError(f"no s'ha pogut connectar: {getattr(e, 'reason', e)}") from e

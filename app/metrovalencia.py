"""Client de la consulta d'horaris en directe de metrovalencia.es (endpoint no documentat).

Torna, per a qualsevol estació:
  - next:       pròxims trens/tramvies (temps real): línia, destinació, minuts
  - timetables: horari del dia per cada destinació (sentit)
"""
from __future__ import annotations

import html as htmllib
import http.cookiejar
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

PAGE = "https://www.metrovalencia.es/es/consulta-de-horarios-y-planificador/"
AJAX = "https://www.metrovalencia.es/wp-content/themes/metrovalencia/functions/ajax-no-wp.php"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
TOKEN_MAX_AGE = 30 * 60


class MetrovalenciaError(Exception):
    pass


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).lower().strip()


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


# ---------------------------------------------------------------- parsers
def parse_stations(page: str) -> dict[str, str]:
    m = re.search(r"<select[^>]*name=[\"']estacion[\"'][^>]*>(.*?)</select>", page, re.S)
    if not m:
        return {}
    return {v: _text(n) for v, n in re.findall(r"<option[^>]*value=[\"'](\d+)[\"'][^>]*>(.*?)</option>", m.group(1), re.S)}


def parse_form_token(page: str, form_name: str = "horarios-estacion") -> str:
    m = re.search(r"<form[^>]*name=[\"']%s[\"'][^>]*>(.*?)</form>" % re.escape(form_name), page, re.S)
    t = re.search(r"name=[\"']auth_token[\"'][^>]*value=[\"']([0-9a-f]+)[\"']", m.group(1)) if m else None
    return t.group(1) if t else ""


def parse_minutes(raw: str) -> int:
    """'1min' -> 1, '13 min' -> 13, '1h 0min' -> 60, '1h 5min' -> 65, '1h' -> 60. Sense número -> 0 (p. ex. «Llegando»)."""
    hrs = re.search(r"(\d+)\s*h", raw, re.I)
    mins = re.search(r"(\d+)\s*min", raw, re.I)
    if hrs or mins:
        return (int(hrs.group(1)) * 60 if hrs else 0) + (int(mins.group(1)) if mins else 0)
    n = re.search(r"\d+", raw)
    return int(n.group(0)) if n else 0


def parse_next(h: str) -> list[dict]:
    out = []
    for block in re.split(r'(?=<div class="info-estacion[^"]*item--proximos)', h)[1:]:
        line = re.search(r'alt="L[ií]nea ([^"]+)"', block) or re.search(r'linea-(\w+)', block)
        dest = re.search(r'<div class="nombre-estacion">(.*?)</div>', block, re.S)
        mins = re.search(r'<span class="minutos[^"]*">(.*?)</span>', block, re.S)
        raw = _text(mins.group(1)) if mins else ""
        out.append({
            "line": line.group(1).strip() if line else None,
            "destination": (_text(dest.group(1)) or None) if dest else None,
            "minutes": parse_minutes(raw),
            "raw": raw,
        })
    return out


def parse_timetables(h: str) -> list[dict]:
    out = []
    for chunk in re.split(r'Trenes con destino</span>', h)[1:]:
        name = re.search(r'<span class="c-negro[^"]*">(.*?)</span>', chunk, re.S)
        ident = re.search(r'id="collapseTrenes(\d+)"', chunk)
        times = []
        for hh, body in re.findall(r'<p class="hora">(\d{2})</p>(.*?)(?=<p class="hora">|$)', chunk, re.S):
            for mm in re.findall(r'<p class="minuto (?:impar|par)">(\d{2})</p>', body):
                times.append(f"{hh}:{mm}")
        out.append({"destination": _text(name.group(1)) if name else "",
                    "destination_id": ident.group(1) if ident else None,
                    "times": times})
    return out


# ---------------------------------------------------------------- client
class MetrovalenciaClient:
    def __init__(self, tz: ZoneInfo | None = None):
        self.tz = tz or ZoneInfo("Europe/Madrid")
        self._lock = threading.RLock()
        self._opener = None
        self._token = ""
        self._token_at = 0.0
        self.stations: dict[str, str] = {}
        self._cache: dict[tuple[str, str], tuple[float, dict]] = {}

    # --- sessió
    def _open(self, url: str, data: dict | None = None, headers: dict | None = None) -> str:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, headers=dict(UA, **(headers or {})))
        try:
            with self._opener.open(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.URLError as e:
            raise MetrovalenciaError(f"no puc connectar amb metrovalencia.es: {e}") from e

    def _new_session(self) -> None:
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        page = self._open(PAGE)
        self._token = parse_form_token(page)
        if not self._token:
            raise MetrovalenciaError("no trobe l'auth_token del formulari (la web ha canviat?)")
        self._token_at = time.time()
        self.stations = parse_stations(page) or self.stations

    def _ensure_session(self) -> None:
        if self._opener is None or time.time() - self._token_at > TOKEN_MAX_AGE:
            self._new_session()

    def _request(self, station_id: str, day: str) -> dict:
        fields = urllib.parse.urlencode([("auth_token", self._token), ("action", "horarios-estacion"),
                                         ("estacion", station_id), ("dia", day)])
        raw = self._open(AJAX, {"action": "formularios_ajax", "data": fields},
                         {"Referer": PAGE, "X-Requested-With": "XMLHttpRequest"})
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise MetrovalenciaError("resposta no JSON (la web ha canviat?)") from e

    # --- dades
    def ensure_stations(self) -> dict[str, str]:
        with self._lock:
            if not self.stations:
                self._new_session()
            return self.stations

    def resolve_station(self, query: str) -> tuple[str, str]:
        stations = self.ensure_stations()
        q = query.strip()
        if q in stations:
            return q, stations[q]
        n = _norm(q)
        exact = [(i, s) for i, s in stations.items() if _norm(s) == n]
        hits = exact or [(i, s) for i, s in stations.items() if n and n in _norm(s)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise MetrovalenciaError(f"estació desconeguda: {query!r}")
        raise MetrovalenciaError(f"estació ambigua {query!r}: " + ", ".join(f"{s} ({i})" for i, s in hits[:10]))

    def get(self, station: str, day: date | None = None, max_age: float = 20.0) -> dict:
        sid, name = self.resolve_station(station)
        d = (day or datetime.now(self.tz).date()).isoformat()
        with self._lock:
            hit = self._cache.get((sid, d))
            if hit and time.time() - hit[0] < max_age:
                return hit[1]
            self._ensure_session()
            j = self._request(sid, d)
            if j.get("error") in (True, "True", "true", 1) or not j.get("html"):
                self._new_session()                      # token caducat: renova i reintenta una vegada
                j = self._request(sid, d)
                if j.get("error") in (True, "True", "true", 1):
                    raise MetrovalenciaError(j.get("mensaje") or "error desconegut de metrovalencia.es")
            h = j.get("html", "")
            data = {"station_id": sid, "station": name, "date": d,
                    "fetched_at": datetime.now(self.tz), "next": parse_next(h), "timetables": parse_timetables(h)}
            self._cache[(sid, d)] = (time.time(), data)
            return data

    # --- vistes de l'API
    def next_arrivals(self, station: str, line: str | None = None, destination: str | None = None,
                      limit: int = 10) -> dict:
        data = self.get(station, max_age=20)
        now = data["fetched_at"]
        items = data["next"]
        if line:
            items = [x for x in items if _norm(x["line"] or "") == _norm(line)]
        if destination:
            items = [x for x in items if _norm(destination) in _norm(x["destination"] or "")]
        out = [{"line": x["line"], "destination": x["destination"], "arrival_in_min": x["minutes"],
                "expected_arrival": (now + timedelta(minutes=x["minutes"])).isoformat(timespec="minutes")}
               for x in items][:limit]
        return {"station_id": data["station_id"], "station": data["station"],
                "generated_at": now.isoformat(timespec="seconds"), "arrivals": out}

    def directions(self, station: str) -> dict:
        data = self.get(station, max_age=3600)
        return {"station_id": data["station_id"], "station": data["station"],
                "directions": [{"destination_id": t["destination_id"], "destination": t["destination"]}
                               for t in data["timetables"]]}

    def timetable(self, station: str, destination: str | None = None, day: date | None = None,
                  upcoming: bool = True, limit: int | None = None) -> dict:
        data = self.get(station, day, max_age=3600)
        now = datetime.now(self.tz)
        is_today = data["date"] == now.date().isoformat()
        sel = data["timetables"]
        if destination:
            n = _norm(destination)
            sel = [t for t in sel if n == _norm(t["destination"]) or n == (t["destination_id"] or "")] or \
                  [t for t in sel if n in _norm(t["destination"])]
            if not sel:
                raise MetrovalenciaError(f"cap sentit coincideix amb {destination!r}. Opcions: "
                                         + ", ".join(t["destination"] for t in data["timetables"]))
        out = []
        for t in sel:
            times = t["times"]
            if upcoming and is_today:
                hm = now.strftime("%H:%M")
                times = [x for x in times if x >= hm]
            if limit:
                times = times[:limit]
            entry = {"destination_id": t["destination_id"], "destination": t["destination"], "times": times}
            if is_today:
                entry["in_min"] = [int((datetime.strptime(f"{data['date']} {x}", "%Y-%m-%d %H:%M")
                                        .replace(tzinfo=self.tz) - now).total_seconds() // 60) for x in times]
            out.append(entry)
        return {"station_id": data["station_id"], "station": data["station"], "date": data["date"],
                "directions": out}

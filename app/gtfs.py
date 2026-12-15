"""Lector mínim de GTFS estàtic + càlcul de pròximes eixides."""
from __future__ import annotations

import csv
import io
import logging
import math
import re
import time
import unicodedata
import urllib.request
import zipfile
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("gtfs")
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


# `trip_headsign` que descriuen el tipus de servei i no la destinació (Renfe)
SERVICE_TAGS = {"CIVIS"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def rkey(s: str) -> str:
    """Clau de comparació de línies: 'C-2', 'c2' i 'C2' són la mateixa."""
    return re.sub(r"[^a-z0-9]", "", norm(s))


def hms(s: str) -> int:
    h, m, sec = (s.strip().split(":") + ["0"])[:3]
    return int(h) * 3600 + int(m) * 60 + int(sec)


def haversine(lat1, lon1, lat2, lon2) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class Feed:
    def __init__(self, key: str, cfg: dict, data_dir: Path, refresh_hours: float, tz: ZoneInfo):
        self.key = key
        self.url = cfg["url"]
        self.headers = {k: v for k, v in (cfg.get("headers") or {}).items() if v}
        self.realtime_url = cfg.get("realtime_url") or ""
        self.path = data_dir / f"{key}.zip"
        self.refresh = refresh_hours
        self.tz = tz
        self.stops: dict[str, dict] = {}
        self.routes: dict[str, dict] = {}
        self.trips: dict[str, dict] = {}
        self.calendar: dict[str, dict] = {}
        self.cal_dates: dict[str, dict[str, str]] = {}
        self.freq: dict[str, list[tuple[int, int, int]]] = {}
        self.first_dep: dict[str, tuple[int, int]] = {}
        self.stop_times: dict[str, list[tuple[str, int, int, int]]] = {}
        self.last_seq: dict[str, int] = {}   # trip_id -> stop_sequence de l'ÚLTIMA parada (terminal) del viatge
        self.last_stop: dict[str, str] = {}  # trip_id -> stop_id de l'ÚLTIMA parada (serveix de destinació si no hi ha headsign)
        self._active_cache: dict[date, set[str]] = {}

    # ---------- descàrrega ----------
    def ensure_zip(self, force: bool = False) -> None:
        fresh = self.path.exists() and (time.time() - self.path.stat().st_mtime) < self.refresh * 3600
        if fresh and not force:
            return
        try:
            req = urllib.request.Request(self.url, headers=self.headers)
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("la resposta no és un ZIP (clau d'API incorrecta?)")
            self.path.write_bytes(data)
            log.info("[%s] GTFS descarregat (%d KB)", self.key, len(data) // 1024)
        except Exception as e:  # si hi ha còpia local, la reutilitzem
            if not self.path.exists():
                raise RuntimeError(f"[{self.key}] no puc baixar {self.url}: {e}") from e
            log.warning("[%s] descàrrega fallida (%s); uso la còpia local", self.key, e)

    def rows(self, name: str):
        with zipfile.ZipFile(self.path) as zf:
            if name not in zf.namelist():
                return
            with zf.open(name) as f:
                reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
                header = next(reader, None)
                if not header:
                    return
                header = [h.strip().strip('"').lstrip("\ufeff").lower() for h in header]
                for row in reader:
                    if row:
                        yield {h: (v or "").strip() for h, v in zip(header, row)}

    def peek(self, name: str, n: int = 5) -> dict:
        with zipfile.ZipFile(self.path) as zf:
            files = zf.namelist()
        rows = []
        for i, r in enumerate(self.rows(name)):
            if i >= n:
                break
            rows.append(r)
        return {"files": files, "file": name, "rows": rows}

    # ---------- càrrega ----------
    def load_base(self) -> None:
        self.stops = {r["stop_id"]: r for r in self.rows("stops.txt")}
        self.routes = {r["route_id"]: r for r in self.rows("routes.txt")}
        self.trips = {r["trip_id"]: r for r in self.rows("trips.txt")}
        self.calendar = {r["service_id"]: r for r in self.rows("calendar.txt")}
        self.cal_dates = {}
        for r in self.rows("calendar_dates.txt"):
            self.cal_dates.setdefault(r["date"].replace("-", ""), {})[r["service_id"]] = r["exception_type"]
        self.freq = {}
        for r in self.rows("frequencies.txt"):
            self.freq.setdefault(r["trip_id"], []).append(
                (hms(r["start_time"]), hms(r["end_time"]), int(r["headway_secs"])))
        self._active_cache.clear()

    def load_stop_times(self, stop_ids: set[str]) -> None:
        self.stop_times = {}
        self.first_dep = {}
        self.last_seq = {}
        self.last_stop = {}
        for r in self.rows("stop_times.txt"):
            tid, sid = r["trip_id"], r["stop_id"]
            seq = int(r.get("stop_sequence") or 0)
            if seq > self.last_seq.get(tid, -1):      # darrera parada del viatge (les files poden vindre desordenades)
                self.last_seq[tid] = seq
                self.last_stop[tid] = sid
            if not (r.get("departure_time") or r.get("arrival_time")):
                continue
            dep = hms(r.get("departure_time") or r["arrival_time"])
            if tid in self.freq:
                cur = self.first_dep.get(tid)
                if cur is None or seq < cur[0]:
                    self.first_dep[tid] = (seq, dep)
            if sid in stop_ids and r.get("pickup_type", "0") != "1":
                arr = hms(r.get("arrival_time") or r["departure_time"])
                self.stop_times.setdefault(sid, []).append((tid, arr, dep, seq))

    # ---------- consultes ----------
    def headsign(self, trip_id: str) -> str:
        """Destinació del viatge: el `trip_headsign` del GTFS o, si està buit (Renfe), el nom de l'última parada.

        Si el `trip_headsign` és un tipus de servei (CIVIS) en lloc d'una destinació, s'hi afig darrere: «Castelló de la Plana (CIVIS)».
        """
        trip = self.trips.get(trip_id) or {}
        hs = (trip.get("trip_headsign") or "").strip()
        if hs and hs.upper() not in SERVICE_TAGS:
            return hs
        last = (self.stops.get(self.last_stop.get(trip_id, ""), {}).get("stop_name") or "").strip()
        return f"{last} ({hs})" if hs and last else (last or hs)

    def route_name(self, route_id: str) -> str:
        r = self.routes.get(route_id, {})
        return (r.get("route_short_name") or r.get("route_long_name") or route_id).strip()

    def find_stops(self, match: str) -> list[str]:
        if match.startswith("re:"):
            rx = re.compile(norm(match[3:]))
            hit = {sid for sid, s in self.stops.items() if rx.search(norm(s.get("stop_name", "")))}
        else:
            m = norm(match)
            hit = {sid for sid, s in self.stops.items() if m in norm(s.get("stop_name", ""))}
        # si és una estació "pare", afegeix-hi els fills (andanes)
        hit |= {sid for sid, s in self.stops.items() if s.get("parent_station") in hit}
        return sorted(hit)

    def stops_near(self, points: list[tuple[float, float]], radius_m: float) -> list[str]:
        out = []
        for sid, s in self.stops.items():
            try:
                lat, lon = float(s["stop_lat"]), float(s["stop_lon"])
            except (KeyError, ValueError):
                continue
            if any(haversine(lat, lon, a, b) <= radius_m for a, b in points):
                out.append(sid)
        return out

    def stop_serves(self, stop_id: str, route_names: set[str]) -> bool:
        for tid, *_ in self.stop_times.get(stop_id, []):
            t = self.trips.get(tid)
            if t and rkey(self.route_name(t["route_id"])) in route_names:
                return True
        return False

    def active_services(self, d: date) -> set[str]:
        if d in self._active_cache:
            return self._active_cache[d]
        ds = d.strftime("%Y%m%d")
        out = set()
        for sid, c in self.calendar.items():
            start = (c.get("start_date") or "00000000").replace("-", "")
            end = (c.get("end_date") or "99999999").replace("-", "")
            if start <= ds <= end and c.get(WEEKDAYS[d.weekday()]) == "1":
                out.add(sid)
        for sid, t in self.cal_dates.get(ds, {}).items():
            (out.add if t == "1" else out.discard)(sid)
        self._active_cache[d] = out
        return out

    def departures(self, stop_ids: list[str], route_names: set[str] | None,
                   now: datetime, window_min: int, mode: str = "arrival",
                   exclude_terminating: bool = False) -> list[dict]:
        """mode='arrival': passen quan arriben (metro/bus).
        mode='arrival_departure': inclou trens ja a l'andana (arribats però encara no eixits).
        exclude_terminating: descarta els viatges que ACABEN en aquesta parada (no continuen cap avant)."""
        end = now + timedelta(minutes=window_min)
        both = mode == "arrival_departure"
        res = []
        today = now.date()
        for sd in (today - timedelta(days=1), today, today + timedelta(days=1)):
            active = self.active_services(sd)
            base = datetime.combine(sd, dtime(12), self.tz) - timedelta(hours=12)
            for sid in stop_ids:
                for tid, arr, dep, seq in self.stop_times.get(sid, []):
                    trip = self.trips.get(tid)
                    if not trip or trip["service_id"] not in active:
                        continue
                    if exclude_terminating and seq >= self.last_seq.get(tid, seq):
                        continue
                    line = self.route_name(trip["route_id"])
                    if route_names and rkey(line) not in route_names:
                        continue
                    if tid in self.freq and tid in self.first_dep:
                        first = self.first_dep[tid][1]
                        pairs = []
                        for fs, fe, h in self.freq[tid]:
                            t = fs
                            while t < fe:
                                pairs.append((t + arr - first, t + dep - first))
                                t += h
                    else:
                        pairs = [(arr, dep)]
                    for a, d in pairs:
                        arr_when = base + timedelta(seconds=a)
                        dep_when = base + timedelta(seconds=d)
                        ok = (dep_when >= now and arr_when <= end) if both else (now <= arr_when <= end)
                        if ok:
                            res.append({
                                "line": line,
                                "headsign": self.headsign(tid),
                                "stop_id": sid,
                                "stop_name": self.stops[sid].get("stop_name", ""),
                                "trip_id": tid,
                                "seq": seq,
                                "service_date": sd.isoformat(),
                                "arrival": arr_when,
                                "departure": dep_when,
                            })
        res.sort(key=lambda d: d["arrival"])
        return res

"""Orquestra els feeds, resol les parades de config.yaml i calcula eixides (+ temps real opcional)."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .emt import EmtClient, EmtError
from .gtfs import Feed, rkey
from .metrovalencia import MetrovalenciaClient

log = logging.getLogger("service")
ROOT = Path(__file__).resolve().parent.parent


def _expand_env(obj):
    if isinstance(obj, str):
        return re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), ""), obj)
    if isinstance(obj, dict):
        return {k: _expand_env(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_env(v) for v in obj]
    return obj


class Service:
    def __init__(self, config_path: Path | None = None, metro: MetrovalenciaClient | None = None,
                 emt: EmtClient | None = None):
        self.config_path = config_path or ROOT / "config.yaml"
        self.metro = metro or MetrovalenciaClient()   # temps real de metrovalencia.es (targets amb `live`)
        self.emt = emt or EmtClient()                 # temps real d'EMT (targets amb `realtime_stops`)
        self.lock = threading.Lock()
        self.feeds: dict[str, Feed] = {}
        self.targets: dict[str, dict] = {}
        self._rt_cache: dict[str, tuple[float, dict]] = {}
        self.tz = ZoneInfo("Europe/Madrid")
        self.loaded_at: datetime | None = None
        self.errors: dict[str, str] = {}

    # ---------- càrrega ----------
    def load(self, force_download: bool = False) -> None:
        cfg = _expand_env(yaml.safe_load(self.config_path.read_text(encoding="utf-8")))
        tz = ZoneInfo(cfg.get("timezone", "Europe/Madrid"))
        data_dir = ROOT / "data"
        data_dir.mkdir(exist_ok=True)
        feeds, errors = {}, {}
        for key, fcfg in cfg["feeds"].items():
            feed = Feed(key, fcfg, data_dir, cfg.get("refresh_hours", 24), tz)
            try:
                feed.ensure_zip(force_download)
                feed.load_base()
                feeds[key] = feed
            except Exception as e:
                errors[key] = str(e)
                log.error("feed %s: %s", key, e)

        # fase A: candidats per target
        cands: dict[str, list[str]] = {}
        resolved: dict[str, list[str]] = {}
        for t in cfg["targets"]:
            feed = feeds.get(t["feed"])
            if not feed:
                continue
            if "match" in t:
                c = feed.find_stops(t["match"])
            else:
                pts = []
                for n in t.get("near", []):
                    ref = resolved.get(n["target"], [])
                    refcfg = next(x for x in cfg["targets"] if x["id"] == n["target"])
                    rf = feeds.get(refcfg["feed"])
                    for sid in ref:
                        s = rf.stops[sid]
                        try:
                            pts.append((float(s["stop_lat"]), float(s["stop_lon"]), n.get("radius_m", 400)))
                        except (KeyError, ValueError):
                            pass
                c = []
                for radius in {p[2] for p in pts}:
                    c += feed.stops_near([(a, b) for a, b, r in pts if r == radius], radius)
                c = sorted(set(c))
            cands[t["id"]] = c
            resolved[t["id"]] = c  # provisional (per a "near" d'altres targets)

        # fase B: stop_times només de les candidates
        for key, feed in feeds.items():
            wanted = {s for t in cfg["targets"] if t["feed"] == key for s in cands.get(t["id"], [])}
            feed.load_stop_times(wanted)

        # fase C: filtra per línia
        targets = {}
        for t in cfg["targets"]:
            feed = feeds.get(t["feed"])
            if not feed:
                continue
            routes = {rkey(r) for r in t.get("routes", [])} or None
            ids = [s for s in cands[t["id"]]
                   if feed.stops[s].get("location_type", "") in ("", "0")
                   and feed.stop_times.get(s)
                   and (routes is None or feed.stop_serves(s, routes))]
            seen = sorted({feed.route_name(feed.trips[tid]["route_id"])
                           for sid in cands[t["id"]] for tid, *_ in feed.stop_times.get(sid, [])
                           if tid in feed.trips})
            targets[t["id"]] = {"id": t["id"], "label": t["label"], "feed": t["feed"],
                                "routes": routes, "stop_ids": ids,
                                "mode": t.get("mode", "arrival"),
                                "live": str(t["live"]) if t.get("live") else None,
                                "realtime_only": bool(t.get("realtime_only", False)),
                                "exclude_terminating": bool(t.get("exclude_terminating", False)),
                                "realtime_stops": [str(x) for x in t.get("realtime_stops", [])],
                                "candidates": len(cands[t["id"]]), "routes_seen": seen[:40]}
            if t.get("realtime_only") and not feed.realtime_url:
                log.warning("target %s: realtime_only però el feed %s no té realtime_url", t["id"], t["feed"])
            if not ids:
                log.warning("target %s: cap parada útil (candidates=%d, línies vistes=%s)",
                            t["id"], len(cands[t["id"]]), seen[:15])

        with self.lock:
            self.feeds, self.targets, self.errors = feeds, targets, errors
            self.tz = tz
            self.loaded_at = datetime.now(tz)

    # ---------- temps real GTFS-RT (opcional) ----------
    def _realtime(self, feed: Feed) -> dict:
        """{trip_id: {"stops": {stop_id: (delay_arr, delay_dep)}, "seq": [(seq, da, dd)], "trip": (da, dd)|None}}"""
        if not feed.realtime_url:
            return {}
        cached = self._rt_cache.get(feed.key)
        if cached and time.time() - cached[0] < 20:
            return cached[1]
        data: dict = {}
        try:
            from google.transit import gtfs_realtime_pb2  # type: ignore
            with urllib.request.urlopen(feed.realtime_url, timeout=10) as r:
                msg = gtfs_realtime_pb2.FeedMessage()
                msg.ParseFromString(r.read())
            for e in msg.entity:
                if not e.HasField("trip_update"):
                    continue
                tu = e.trip_update
                info = data.setdefault(tu.trip.trip_id, {"stops": {}, "seq": [], "trip": None})
                if tu.HasField("delay"):
                    info["trip"] = (tu.delay, tu.delay)
                for stu in tu.stop_time_update:
                    da = stu.arrival.delay if stu.HasField("arrival") and stu.arrival.HasField("delay") else None
                    dd = stu.departure.delay if stu.HasField("departure") and stu.departure.HasField("delay") else None
                    if da is None and dd is None:
                        continue
                    da = dd if da is None else da
                    dd = da if dd is None else dd
                    if stu.stop_id:
                        info["stops"][stu.stop_id] = (da, dd)
                    if stu.HasField("stop_sequence"):
                        info["seq"].append((stu.stop_sequence, da, dd))
            for info in data.values():
                info["seq"].sort()
        except Exception as ex:
            log.warning("[%s] temps real no disponible: %s", feed.key, ex)
        self._rt_cache[feed.key] = (time.time(), data)
        return data

    @staticmethod
    def _delay_for(rt: dict, trip_id: str, stop_id: str, seq: int):
        info = rt.get(trip_id)
        if not info:
            return None
        if stop_id in info["stops"]:
            return info["stops"][stop_id]
        prior = [x for x in info["seq"] if x[0] <= seq]
        if prior:                       # el retard es propaga fins la següent actualització
            return prior[-1][1], prior[-1][2]
        return info["trip"]

    # ---------- temps real EMT (SAE, per número de parada) ----------
    def _emt_realtime(self, target: dict, now: datetime) -> tuple[list[dict], str | None]:
        """Arribades en temps real de les parades `realtime_stops` del target. Torna (files, error).

        Una sola petició per parada; el filtre per línia (`routes`) es fa ací. Si una parada falla, les
        altres continuen i l'error es torna perquè la resposta puga avisar-ne.
        """
        key = f"emt:{target['id']}"
        cached = self._rt_cache.get(key)
        if cached and time.time() - cached[0] < 20:
            return cached[1]
        routes = target.get("routes")          # conjunt de rkey() o None
        out: list[dict] = []
        errors: list[str] = []
        for stop in target["realtime_stops"]:
            try:
                rows = self.emt.bus_times(stop)
            except EmtError as ex:
                log.warning("[%s] temps real EMT parada %s no disponible: %s", target["id"], stop, ex)
                errors.append(f"parada {stop}: {ex}")
                continue
            for r in rows:
                if routes and rkey(r["linea"]) not in routes:
                    continue
                if "minutos" in r:
                    when = now + timedelta(minutes=r["minutos"])
                else:
                    h, m = r["horaLlegada"].split(":")
                    when = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
                    if when < now:
                        when += timedelta(days=1)
                out.append({"line": r["linea"], "headsign": r["destino"], "stop": f"parada {stop}",
                            "when": when, "precise": "minutos" in r})
        result = (out, "; ".join(errors) or None)
        self._rt_cache[key] = (time.time(), result)
        return result

    # ---------- API ----------
    def departures(self, target_id: str, limit: int = 8, window_min: int = 90) -> dict:
        with self.lock:
            t = self.targets[target_id]
            feed = self.feeds[t["feed"]]
        now = datetime.now(self.tz)
        both = t["mode"] == "arrival_departure"
        iso = lambda d: d.isoformat(timespec="seconds")  # noqa: E731
        secs = lambda d: int((d - now).total_seconds())   # noqa: E731

        # Metrovalència en temps real: els mateixos temps que mostra la web oficial
        live_warning = None
        if t["live"]:
            live, live_warning = self._metro_live(t, now, window_min)
            if live is not None:            # llista buida = la web no dona cap tren (no es cau a l'horari)
                return {"target": target_id, "label": t["label"], "mode": t["mode"],
                        "generated_at": iso(now), "departures": live[:limit]}

        # EMT en temps real (només si has indicat realtime_stops al target)
        emt_warning = None
        if t["realtime_stops"]:
            live, emt_err = self._emt_realtime(t, now)
            if emt_err and not live:
                emt_warning = f"temps real d'EMT no disponible ({emt_err}); es mostra l'horari teòric"
            if live:
                out = [{"line": x["line"], "headsign": x["headsign"], "stop": x["stop"],
                        "expected_arrival": iso(x["when"]), "arrival_in_s": secs(x["when"]),
                        "arrival_in_min": max(0, secs(x["when"]) // 60),
                        "realtime": True, "source": "emt-realtime"} for x in live]
                out.sort(key=lambda x: x["expected_arrival"])
                return {"target": target_id, "label": t["label"], "mode": t["mode"],
                        "generated_at": iso(now), "departures": out[:limit]}

        deps = feed.departures(t["stop_ids"], t["routes"], now, window_min, t["mode"],
                               exclude_terminating=t["exclude_terminating"])
        rt = self._realtime(feed)
        out = []
        for d in deps:
            delay = self._delay_for(rt, d["trip_id"], d["stop_id"], d["seq"])
            if t["realtime_only"] and delay is None:   # sense dada en temps real: no es mostra
                continue
            da, dd = delay if delay else (0, 0)
            exp_arr = d["arrival"] + timedelta(seconds=da)
            exp_dep = d["departure"] + timedelta(seconds=dd)
            item = {
                "line": d["line"], "headsign": d["headsign"], "stop": d["stop_name"],
                "scheduled_arrival": iso(d["arrival"]), "expected_arrival": iso(exp_arr),
                "arrival_in_s": max(0, secs(exp_arr)), "arrival_in_min": max(0, secs(exp_arr) // 60),
                "delay_s": da if delay else None,
                "realtime": delay is not None,
                "source": "realtime" if delay is not None else "schedule",
            }
            if both:
                item.update({
                    "scheduled_departure": iso(d["departure"]), "expected_departure": iso(exp_dep),
                    "departure_in_s": max(0, secs(exp_dep)), "departure_in_min": max(0, secs(exp_dep) // 60),
                    "dwell_s": int((exp_dep - exp_arr).total_seconds()),
                    "status": "at_platform" if secs(exp_arr) <= 0 else "approaching",
                })
            out.append(item)
        out.sort(key=lambda x: x["expected_arrival"])
        res = {"target": target_id, "label": t["label"], "mode": t["mode"],
               "generated_at": iso(now), "departures": out[:limit]}
        if t["realtime_only"] and not rt:   # llista buida perquè no hi ha temps real, no perquè no passen trens
            res["warning"] = "temps real no disponible (feed GTFS-RT buit o inaccessible)"
        if live_warning:                    # Metrovalència en directe ha fallat: s'avisa que és horari teòric
            res["warning"] = f"temps real de Metrovalència no disponible ({live_warning}); es mostra l'horari teòric"
        if emt_warning:                     # EMT en directe ha fallat: s'avisa que és horari teòric
            res["warning"] = emt_warning
        return res

    def _metro_live(self, t: dict, now: datetime, window_min: int):
        """Pròxims trens segons la web de Metrovalència. Torna (eixides, None) o (None, motiu_de_l'error)."""
        try:
            r = self.metro.next_arrivals(t["live"], limit=50)
        except Exception as e:  # noqa: BLE001 - qualsevol fallada de xarxa/parseig: es cau a l'horari amb avís
            log.warning("target %s: Metrovalència en directe no disponible: %s", t["id"], e)
            return None, str(e)
        base = datetime.fromisoformat(r["generated_at"])
        out = []
        for x in sorted(r["arrivals"], key=lambda a: a["arrival_in_min"]):
            m = x["arrival_in_min"]
            if t["routes"] and rkey(x["line"] or "") not in t["routes"]:
                continue
            if m > window_min:
                continue
            out.append({"line": x["line"], "headsign": x["destination"], "stop": r["station"],
                        "scheduled_arrival": None,
                        "expected_arrival": (base + timedelta(minutes=m)).isoformat(timespec="seconds"),
                        "arrival_in_s": m * 60,   # la web només dona minuts enters: és aproximat
                        "arrival_in_min": m, "delay_s": None,
                        "realtime": True, "source": "metrovalencia-live"})
        return out, None

    def search_stops(self, feed_key: str, q: str, limit: int = 20) -> list[dict]:
        feed = self.feeds[feed_key]
        return [{"stop_id": sid, "name": s.get("stop_name"), "lat": s.get("stop_lat"), "lon": s.get("stop_lon")}
                for sid in feed.find_stops(q) if (s := feed.stops[sid])][:limit]

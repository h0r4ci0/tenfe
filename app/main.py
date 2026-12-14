import logging

from datetime import date

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from .card import CardError, CardWatcher, one_liner
from .metrovalencia import MetrovalenciaClient, MetrovalenciaError, _norm
from .service import Service

logging.basicConfig(level=logging.INFO)
svc = Service()
metro = MetrovalenciaClient()
cards = CardWatcher()
app = FastAPI(title="Transport València · pròximes eixides",
              description="Metrovalència, EMT i Renfe Cercanías per a parades concretes")


@app.on_event("startup")
def startup():
    svc.load()
    cards.load()
    cards.start()          # revisa les targetes en segon pla i avisa si caduquen


@app.get("/health")
def health():
    return {"loaded_at": svc.loaded_at, "feeds": list(svc.feeds), "errors": svc.errors,
            "targets": {k: {"stops": len(v["stop_ids"]), "candidates": v["candidates"],
                            "routes_seen": v["routes_seen"]} for k, v in svc.targets.items()}}


@app.get("/targets")
def targets():
    return [{"id": t["id"], "label": t["label"], "feed": t["feed"], "stop_ids": t["stop_ids"]}
            for t in svc.targets.values()]


@app.get("/departures")
def all_departures(limit: int = Query(5, ge=1, le=30), window: int = Query(90, ge=5, le=360)):
    """Pròximes eixides de totes les parades configurades."""
    out = []
    for tid in svc.targets:
        try:
            out.append(svc.departures(tid, limit, window))
        except Exception as e:  # una parada que falla no tomba la resta
            out.append({"target": tid, "error": str(e)})
    return out


@app.get("/departures/{target_id}")
def departures(target_id: str, limit: int = Query(8, ge=1, le=50), window: int = Query(90, ge=5, le=360)):
    if target_id not in svc.targets:
        raise HTTPException(404, f"Parada desconeguda. Opcions: {list(svc.targets)}")
    return svc.departures(target_id, limit, window)


@app.get("/stops/search")
def search(feed: str, q: str):
    if feed not in svc.feeds:
        raise HTTPException(404, f"Feed desconegut. Opcions: {list(svc.feeds)}")
    return svc.search_stops(feed, q)


@app.get("/debug/{feed}/{file}")
def debug(feed: str, file: str, n: int = 5):
    """Mostra les primeres files d'un fitxer del GTFS (p. ex. calendar.txt)."""
    if feed not in svc.feeds:
        raise HTTPException(404, f"Feed desconegut. Opcions: {list(svc.feeds)}")
    return svc.feeds[feed].peek(file, n)


def _metro(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except MetrovalenciaError as e:
        raise HTTPException(502 if ("connectar" in str(e) or "canviat" in str(e)) else 404, str(e))


@app.get("/metro/stations")
def metro_stations(q: str | None = None):
    """Totes les estacions de Metrovalència (id i nom). Filtra amb ?q=."""
    st = _metro(metro.ensure_stations)
    items = [{"id": i, "name": n} for i, n in st.items()]
    if q:
        items = [x for x in items if _norm(q) in _norm(x["name"])]
    return items


@app.get("/metro/{station}/next")
def metro_next(station: str, line: str | None = None, destination: str | None = None,
               limit: int = Query(10, ge=1, le=30)):
    """Pròxims trens/tramvies en temps real. station = id o nom (Garbí, 81...)."""
    return _metro(metro.next_arrivals, station, line, destination, limit)


@app.get("/metro/{station}/directions")
def metro_directions(station: str):
    """Sentits (destinacions) que tenen servei a l'estació."""
    return _metro(metro.directions, station)


@app.get("/metro/{station}/timetable")
def metro_timetable(station: str, destination: str | None = None, day: date | None = None,
                    upcoming: bool = True, limit: int | None = Query(None, ge=1, le=200)):
    """Horari per sentit. Sense destination: tots els sentits. upcoming: només des d'ara (si day és hui)."""
    return _metro(metro.timetable, station, destination, day, upcoming, limit)


def _card(card_id: str, refresh: bool = False) -> dict:
    try:
        return cards.check(card_id, force=refresh)
    except KeyError:
        raise HTTPException(404, f"targeta desconeguda: {card_id}")
    except CardError as e:
        raise HTTPException(502, f"consulta de la targeta fallida: {e}")


@app.get("/cards")
def cards_list():
    """Estat de totes les targetes configurades (data de venciment, dies que queden, estat)."""
    return cards.check_all()


@app.get("/cards/{card_id}")
def card_status(card_id: str, refresh: bool = False):
    return _card(card_id, refresh)


@app.get("/cards/{card_id}/text", response_class=PlainTextResponse)
def card_text(card_id: str, refresh: bool = False):
    """Una línia per a consultar ràpidament (navegador, curl, widget): «SUMA Men. Jove: caduca el 25/12/2026 (queden 11 dies)»."""
    return one_liner(_card(card_id, refresh))


@app.post("/reload")
def reload(force_download: bool = True):
    svc.load(force_download)
    cards.load()
    return health()

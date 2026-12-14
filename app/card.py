"""Verificador de caducitat de targetes de transport (SUMA…) amb l'API no oficial metroapi.alexbadi.es.

Fa tres coses:
  1. Consulta la targeta i en calcula la data de venciment i els dies que queden.
  2. Ho deixa en cache (les consultes ràpides no martellegen l'API) i ho recalcula amb la data d'hui.
  3. En segon pla revisa cada `check_hours` hores i, si la targeta caduca prompte (o ja ha caducat),
     avisa pel log i, opcionalment, amb un POST de text a `notify_url` (p. ex. ntfy.sh).

Config (`cards:` a config.yaml): vegeu el README. El número de targeta es llig d'una variable d'entorn.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .service import ROOT, _expand_env

log = logging.getLogger("card")

BASE_URL = "https://metroapi.alexbadi.es"
CACHE_TTL = 15 * 60          # segons que una consulta ràpida reutilitza l'última resposta


class CardError(Exception):
    pass


# ---------------------------------------------------------------- lògica pura (testejable)
def parse_date(s: str) -> date:
    try:
        return datetime.strptime(str(s).strip(), "%d/%m/%Y").date()
    except ValueError as e:
        raise CardError(f"data no vàlida: {s!r}") from e


def mask(number: str) -> str:
    n = str(number)
    return "····" + n[-4:] if len(n) > 4 else "····"


def humanize(days: int) -> str:
    if days < 0:
        return f"va caducar fa {-days} {'dia' if days == -1 else 'dies'}"
    if days == 0:
        return "caduca hui"
    if days == 1:
        return "caduca demà"
    return f"queden {days} dies"


def summarize(card: dict, resultado: dict, today: date) -> dict:
    """Resum d'una targeta a partir del camp `resultado` de l'API. `card` és l'entrada de config.yaml."""
    field = card.get("expiry_field", "nueva_validez")
    raw = resultado.get(field)
    if not raw:
        raise CardError(f"la resposta no té el camp '{field}'")
    expires = parse_date(raw)
    days = (expires - today).days
    warn = int(card.get("warn_days", 5))
    status = "expired" if days < 0 else "expiring" if days <= warn else "ok"
    other = parse_date(resultado["fecha"]) if resultado.get("fecha") else None
    return {
        "id": card["id"], "label": card.get("label", card["id"]), "card": mask(card["number"]),
        "title": resultado.get("titulo"), "class": resultado.get("clase"), "zone": resultado.get("zona"),
        "expiry_field": field, "expires_on": expires.isoformat(),
        "days_left": days, "status": status, "text": humanize(days),
        "warn_days": warn,
        "fecha": other.isoformat() if other else None,
        "nueva_validez": parse_date(resultado["nueva_validez"]).isoformat() if resultado.get("nueva_validez") else None,
        "balance_eur": (resultado.get("saldo") or 0) / 100,
    }


def one_liner(s: dict) -> str:
    d = datetime.fromisoformat(s["expires_on"]).strftime("%d/%m/%Y")
    prefix = {"ok": "", "expiring": "⚠ ", "expired": "⛔ "}[s["status"]]
    return f"{prefix}{s['label']}: caduca el {d} ({s['text']})"


# ---------------------------------------------------------------- client HTTP
class CardClient:
    def __init__(self, base_url: str | None = None, contact: str | None = None, timeout: float = 10.0):
        self.base_url = (base_url or os.environ.get("CARD_API_URL") or BASE_URL).rstrip("/")
        contact = contact if contact is not None else os.environ.get("CARD_API_CONTACT", "")
        self.ua = "valencia-transit-api/1.0" + (f" (contact={contact})" if contact else "")
        self.timeout = timeout

    def fetch(self, number: str) -> dict:
        """Torna el camp `resultado` de l'API."""
        url = f"{self.base_url}/tarjeta/{urllib.parse.quote(str(number), safe='')}"
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise CardError(f"HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise CardError(f"no s'ha pogut connectar: {getattr(e, 'reason', e)}") from e
        except ValueError as e:
            raise CardError("resposta no és JSON") from e
        if data.get("error") not in (0, "0", None) or not isinstance(data.get("resultado"), dict):
            raise CardError(f"l'API ha tornat error: {data.get('error')!r}")
        return data["resultado"]


# ---------------------------------------------------------------- verificador
class CardWatcher:
    def __init__(self, config_path: Path | None = None, client: CardClient | None = None):
        self.config_path = config_path or ROOT / "config.yaml"
        self.client = client or CardClient()
        self.cards: dict[str, dict] = {}
        self.check_hours = 6.0
        self.notify_url = ""
        self.tz = ZoneInfo("Europe/Madrid")
        self.lock = threading.Lock()
        self._cache: dict[str, tuple[float, datetime, dict]] = {}   # id -> (t, fetched_at, resultado)
        self._notified: dict[str, tuple[date, str]] = {}            # id -> (dia, estat) ja avisat
        self._thread: threading.Thread | None = None

    # ---------- càrrega ----------
    def load(self) -> None:
        cfg = _expand_env(yaml.safe_load(self.config_path.read_text(encoding="utf-8")))
        sec = cfg.get("cards") or {}
        cards = {}
        for c in sec.get("items", []):
            if not c.get("number"):
                log.warning("targeta %s: falta el número (variable d'entorn buida); s'ignora", c.get("id"))
                continue
            c["number"] = str(c["number"]).strip()
            cards[c["id"]] = c
        with self.lock:
            self.cards = cards
            self.check_hours = float(sec.get("check_hours", 6))
            self.notify_url = sec.get("notify_url") or ""
            self.tz = ZoneInfo(cfg.get("timezone", "Europe/Madrid"))

    # ---------- consulta ----------
    def check(self, card_id: str, force: bool = False) -> dict:
        """Resum de la targeta. Si l'API falla i hi ha una resposta anterior, la torna amb `warning`."""
        with self.lock:
            card = self.cards[card_id]           # KeyError -> targeta desconeguda
            cached = self._cache.get(card_id)
        warning = None
        if force or not cached or time.time() - cached[0] > CACHE_TTL:
            try:
                res = self.client.fetch(card["number"])
                cached = (time.time(), datetime.now(self.tz), res)
                with self.lock:
                    self._cache[card_id] = cached
            except CardError as e:
                if not cached:
                    raise
                warning = f"no s'ha pogut actualitzar ({e}); dades de {cached[1].isoformat(timespec='minutes')}"
                log.warning("[%s] %s", card_id, warning)
        out = summarize(card, cached[2], datetime.now(self.tz).date())
        out["checked_at"] = cached[1].isoformat(timespec="seconds")
        if warning:
            out["warning"] = warning
        return out

    def check_all(self) -> list[dict]:
        out = []
        for cid in list(self.cards):
            try:
                out.append(self.check(cid))
            except CardError as e:
                out.append({"id": cid, "label": self.cards[cid].get("label", cid), "error": str(e)})
        return out

    # ---------- vigilància en segon pla ----------
    def start(self) -> None:
        if self._thread or not self.cards:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="card-watcher")
        self._thread.start()

    def _loop(self) -> None:
        while True:
            for cid in list(self.cards):
                try:
                    self._alert(self.check(cid, force=True))
                except CardError as e:
                    log.warning("[%s] revisió fallida: %s", cid, e)
                except Exception:           # que un error no mate el fil
                    log.exception("[%s] error inesperat en la revisió", cid)
            time.sleep(max(self.check_hours, 0.01) * 3600)

    def _alert(self, s: dict) -> None:
        if s["status"] == "ok":
            return
        msg = one_liner(s)
        log.warning(msg)
        today = datetime.now(self.tz).date()
        if not self.notify_url or self._notified.get(s["id"]) == (today, s["status"]):
            return                          # com a molt un avís al dia per targeta i estat
        try:
            req = urllib.request.Request(self.notify_url, data=msg.encode("utf-8"), method="POST",
                                         headers={"Content-Type": "text/plain; charset=utf-8"})
            urllib.request.urlopen(req, timeout=10).close()
            self._notified[s["id"]] = (today, s["status"])
        except Exception as e:
            log.warning("[%s] no s'ha pogut enviar l'avís: %s", s["id"], e)

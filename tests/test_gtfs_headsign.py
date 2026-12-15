"""Si el GTFS no porta trip_headsign (Renfe), la destinació és el nom de l'última parada del viatge."""
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.gtfs import Feed

TZ = ZoneInfo("Europe/Madrid")
FILES = {
    "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\nA,Origen,39.0,-0.4\nB,Mitjana,39.1,-0.4\nC,Xàtiva,39.2,-0.4\n",
    "routes.txt": "route_id,route_short_name\nR1,C2\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign\nR1,S,sense,\nR1,S,amb,Moixent\nR1,S,civis,CIVIS\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "S,1,1,1,1,1,1,1,20200101,20991231\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                      "sense,10:00:00,10:00:00,A,1\nsense,10:10:00,10:10:00,B,2\nsense,10:30:00,10:30:00,C,3\n"
                      "amb,11:00:00,11:00:00,A,1\namb,11:30:00,11:30:00,C,2\n"
                      "civis,12:00:00,12:00:00,A,1\ncivis,12:40:00,12:40:00,C,2\n",
}


def feed(tmp_path: Path) -> Feed:
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as z:
        for n, c in FILES.items():
            z.writestr(n, c)
    f = Feed("x", {"url": "http://x"}, tmp_path, 24, TZ)
    f.load_base(); f.load_stop_times({"A", "B"})
    return f


def test_headsign_buit_usa_l_ultima_parada(tmp_path):
    f = feed(tmp_path)
    now = datetime.now(TZ).replace(hour=9, minute=0, second=0, microsecond=0)
    deps = f.departures(["A"], None, now, 240, "arrival")
    got = {d["trip_id"]: d["headsign"] for d in deps if d["service_date"] == now.date().isoformat()}
    assert got == {"sense": "Xàtiva", "amb": "Moixent", "civis": "Xàtiva (CIVIS)"}   # el headsign del GTFS mana, llevat dels tipus de servei


def test_headsign_helper(tmp_path):
    f = feed(tmp_path)
    assert f.headsign("sense") == "Xàtiva" and f.headsign("amb") == "Moixent" and f.headsign("no-existeix") == ""
    assert f.headsign("civis") == "Xàtiva (CIVIS)"


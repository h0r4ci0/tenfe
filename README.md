# Transport València · pròximes eixides

API REST (FastAPI) que et diu **quan passa el següent metro, bus o tren per les parades que t'interessen**
a València. Combina tres fonts de transport i, a més, inclou un **verificador de caducitat de targetes**:

| Font | Dades | Tipus |
|---|---|---|
| **Metrovalència (FGV)** | GTFS obert + consulta en directe de metrovalencia.es | Horari programat + **temps real** |
| **EMT València** | GTFS obert de l'Ajuntament + estimacions d'EMT per número de parada | Horari programat + **temps real** |
| **Renfe Cercanías** | GTFS de Renfe + GTFS-RT | Horari programat + retards en temps real |

Les parades, línies i radis de cerca es defineixen en un únic fitxer, `config.yaml`, sense tocar codi.

---

## Funcionalitats

- **Pròximes eixides** de totes les parades configurades, o d'una en concret, amb finestra de temps i límit ajustables.
- **Horaris programats** llegits directament dels GTFS: `calendar.txt`, `calendar_dates.txt` (excepcions i festius)
  i `frequencies.txt` (línies per freqüència), incloses les hores passades de mitjanit (`25:10:00`).
- **Temps real GTFS-RT** (opcional): aplica el retard de cada viatge a l'hora programada.
- **Temps real d'EMT** (`realtime_stops`): les mateixes estimacions que mostra el visor d'EMT, per número de parada; si el servei falla, cau a l'horari amb un `warning`.
- **Metrovalència igual que la web** (`live`): els targets de metro poden usar el mateix temps real que mostra metrovalencia.es.
- **Només temps real** (`realtime_only`) i **només trens que ixen** de l'estació (`exclude_terminating`), configurable per parada.
- **Mode trens** (`arrival_departure`): per a cada tren informa del temps fins que **arriba** i fins que **ix**,
  el temps d'estada a l'andana i si ja és a l'estació.
- **Resolució intel·ligent de parades**: per nom (sense accents ni majúscules), per expressió regular o
  **per proximitat** a una altra parada (p. ex. «parades d'EMT a menys de 400 m del metro»).
- **Filtre per línia** (`C2`, `C-2` i `c2` es consideren la mateixa).
- **Metrovalència en directe** per a *qualsevol* estació: pròxims trens/tramvies, sentits disponibles i horari complet del dia.
- **Cerca de parades** i **inspecció dels GTFS** per ajustar la configuració sense endevinar noms.
- **Descàrrega automàtica i cache** dels GTFS; si la descàrrega falla s'usa l'última còpia local.
- **Tolerància a errors**: si una parada o un feed falla, la resta continua funcionant; quan el temps real (EMT, Metrovalència) falla,
  la resposta ho avisa amb un camp `warning` en lloc de mostrar l'horari teòric sense dir res.
- **Verificador de targetes**: data de venciment, dies que queden i avís (log i, opcionalment, notificació) quan estan a punt de caducar.
- Documentació interactiva automàtica (Swagger) a `/docs`.

---

## Requisits

- Python **3.10 o superior** (el projecte s'ha creat amb 3.14).
- Accés a Internet per baixar els GTFS i, si ho uses, consultar metrovalencia.es.
- Una clau gratuïta del **Punt d'Accés Nacional** ([nap.transportes.gob.es](https://nap.transportes.gob.es)) per al GTFS de Metrovalència
  (opcional si uses la URL alternativa sense clau que apareix comentada a `config.yaml`).

## Posada en marxa

```bash
# 1. Entorn virtual i dependències
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. Claus (el .env no es carrega sol, vegeu la nota)
export NAP_API_KEY="la-teua-clau"        # feed GTFS de Metrovalència (NAP)
export SUMA_JOVE_NUMBER="123456789012"   # opcional: número de targeta per al verificador de caducitat
export CARD_API_CONTACT="tu@correu.es"   # opcional: contacte que s'envia a l'User-Agent de l'API de targetes

# 3. Arrancar
uvicorn app.main:app --reload
```

L'API queda a <http://localhost:8000> i la documentació interactiva a <http://localhost:8000/docs>.

> **Variables d'entorn i `.env`:** l'aplicació **no** carrega el fitxer `.env` per si mateixa.
> Si guardes les claus en un `.env`, arranca amb `uvicorn app.main:app --env-file .env`
> o exporta la variable al shell abans.

> **Primer arranc:** en iniciar-se, l'aplicació baixa i processa els tres GTFS (uns quants MB, Renfe és el més gran).
> Pot tardar uns segons; els arrancs següents reutilitzen la còpia de `data/` mentre siga més recent que `refresh_hours`.

### Dependències

| Paquet | Per a què |
|---|---|
| `fastapi`, `uvicorn[standard]` | Servidor web i API |
| `pyyaml` | Llegir `config.yaml` |
| `gtfs-realtime-bindings` | *Opcional.* Només cal per al temps real GTFS-RT |
| `pytest` | *Opcional.* Només per a executar les proves |

El client d'EMT (`app/emt.py`) i el verificador de targetes (`app/card.py`) només usen la biblioteca estàndard.

### Proves

```bash
pip install pytest
pytest
```

Cobreixen el parser del temps real d'EMT i la lògica del verificador de targetes. Les respostes de prova d'EMT són **sintètiques**
(no hi ha cap captura real del servei); les de la targeta són una resposta real de l'API.

---

## Estructura del projecte

```
valencia-transit-api/
├── app/
│   ├── main.py            # Endpoints FastAPI
│   ├── service.py         # Orquestració: carrega feeds, resol parades, calcula eixides, temps real
│   ├── gtfs.py            # Lector mínim de GTFS estàtic i càlcul d'horaris
│   ├── metrovalencia.py   # Client de la consulta d'horaris de metrovalencia.es
│   ├── emt.py             # Client del temps real d'EMT per número de parada
│   └── card.py            # Verificador de caducitat de targetes
├── tests/                 # Proves (pytest): parser d'EMT i verificador de targetes
├── data/                  # GTFS baixats (cache): metro.zip, emt.zip, renfe.zip
├── config.yaml            # Feeds i parades
├── requirements.txt
└── README.md
```

---

## Configuració (`config.yaml`)

### Opcions generals

| Clau | Descripció |
|---|---|
| `timezone` | Zona horària per a tots els càlculs (per defecte `Europe/Madrid`) |
| `refresh_hours` | Cada quantes hores es torna a baixar cada GTFS (per defecte `24`) |

### `feeds`: fonts de dades

```yaml
feeds:
  metro:
    url: https://nap.transportes.gob.es/api/Fichero/download/1168
    headers:
      ApiKey: ${NAP_API_KEY}     # s'expandeix des de la variable d'entorn
    realtime_url: ""             # GTFS-RT (buit = sense temps real)
```

| Clau | Descripció |
|---|---|
| `url` | URL del ZIP GTFS estàtic |
| `headers` | Capçaleres HTTP de la descàrrega. `${VARIABLE}` s'expandeix des de l'entorn; les capçaleres buides s'ometen |
| `realtime_url` | URL del GTFS-RT (`trip_updates.pb`). Si està buida, només s'usa l'horari programat |

La clau del feed (`metro`, `emt`, `renfe`…) és el nom que després uses a `feed:` dels targets i als endpoints.

### `targets`: parades que t'interessen

```yaml
targets:
  - id: metro-garbi
    label: "Metrovalència · Garbí"
    feed: metro
    match: "Garbí"
    live: "Garbí"          # temps real de la web de Metrovalència (igual que metrovalencia.es)

  # EMT: una parada concreta amb temps real d'EMT (el número és el del visor d'EMT)
  - id: emt-376
    label: "EMT · Corts Valencianes (parell) - Metro Beniferri"
    feed: emt
    match: "Corts Valencianes (parell) - Metro Beniferri"
    realtime_stops: [376]

  # EMT: línia 28 en un sol sentit (la parada és única, així que no cal `near`)
  - id: emt-28
    label: "EMT 28 · Florista - Metro Garbí (cap a l'Estació del Nord)"
    feed: emt
    match: "Florista - Metro Garbí"
    routes: ["28"]
    realtime_stops: [1332]

  # Renfe: tots els trens de l'Estació del Nord (C1, C2, C3, C5, C6)
  - id: renfe-nord
    label: "Renfe · València-Estació del Nord (totes les línies)"
    feed: renfe
    mode: arrival_departure
    match: "re:val[eè]ncia.*(nord|norte)|(nord|norte).*val[eè]ncia"
    exclude_terminating: true

  # Renfe: només la C2, sense `realtime_only` perquè isquen també els trens sense temps real
  - id: renfe-nord-c2
    label: "Renfe C2 · València-Estació del Nord"
    feed: renfe
    mode: arrival_departure
    match: "re:val[eè]ncia.*(nord|norte)|(nord|norte).*val[eè]ncia"
    routes: ["C2"]
    exclude_terminating: true
    realtime_only: false
```

| Camp | Obligatori | Descripció |
|---|---|---|
| `id` | sí | Identificador; és el que va a la URL (`/departures/{id}`) |
| `label` | sí | Nom llegible que es torna a la resposta |
| `feed` | sí | Feed on es busca la parada |
| `match` | * | Text que ha de contindre el nom de la parada (sense distingir accents ni majúscules), o `re:<regex>` per a una expressió regular |
| `near` | * | Llista de `{target, radius_m}`: parades del feed a menys de `radius_m` metres (per defecte 400) de les parades ja resoltes d'un altre target |
| `routes` | no | Només línies amb eixe `route_short_name` (`["62"]`, `["C2"]`…) |
| `mode` | no | `arrival` (per defecte; metro/bus) o `arrival_departure` (trens) |
| `live` | no | Només Metrovalència: nom o id d'estació de metrovalencia.es. Les eixides vénen del **temps real de la web oficial** (mateixos minuts que ix allí) en compte de l'horari GTFS. Si la web falla, cau a l'horari teòric i ho indica amb `warning` |
| `realtime_only` | no | `true` = només eixides amb dada de temps real (GTFS-RT); es descarten les d'horari teòric. Per defecte `false`. **Compte:** Renfe només publica retards de trens en circulació, així que amb `true` la llista pot ser molt curta (vegeu «Limitacions») |
| `exclude_terminating` | no | `true` = descarta els viatges que **acaben** en la parada; només es mostren els que en ixen. Per defecte `false` |
| `realtime_stops` | no | Números de parada d'EMT (`stop_id`) per al temps real d'EMT (secció 4). Si el target pot resoldre més d'una parada, cal llistar-les totes |

\* Cal indicar `match` **o** `near`. Si hi ha tots dos, guanya `match`.

**Coses a tenir en compte amb `near`:**

- El target referenciat ha d'estar **definit abans** en el fitxer (es resolen en ordre).
- Si una parada pare (estació) coincideix, s'hi afegeixen automàticament les parades filles (andanes).
- Les parades que no són aptes per a pujar (estacions pare, sense viatges) o que no serveixen cap de les `routes` es descarten.

### `cards`: verificador de targetes

```yaml
cards:
  check_hours: 6            # cada quantes hores es revisa en segon pla
  notify_url: ""            # opcional: URL que rep un POST de text quan caduca prompte (p. ex. https://ntfy.sh/el-teu-topic)
  items:
    - id: suma-jove
      label: "SUMA Men. Jove"
      number: ${SUMA_JOVE_NUMBER}   # el número va a una variable d'entorn / .env, no al fitxer
      expiry_field: nueva_validez
      warn_days: 5
```

| Camp | Descripció |
|---|---|
| `id`, `label` | Identificador (va a la URL `/cards/{id}`) i nom llegible |
| `number` | Número de la targeta. Si queda buit (variable sense definir), la targeta s'ignora amb un avís |
| `expiry_field` | Camp de l'API que és la **fi de validesa**: `nueva_validez` (per defecte) o `fecha`. Per a un abonament mensual, `fecha` és l'activació i `nueva_validez` la caducitat; comprova-ho amb el teu títol |
| `warn_days` | Dies d'antelació a partir dels quals l'estat passa a `expiring` i s'avisa (per defecte 5) |
| `check_hours`, `notify_url` | Globals de la secció: freqüència de la revisió en segon pla i notificació opcional |

---

## Endpoints

### Eixides segons GTFS (+ GTFS-RT si està configurat)

| Ruta | Descripció |
|---|---|
| `GET /departures` | Pròximes eixides de **totes** les parades configurades |
| `GET /departures/{id}` | Pròximes eixides d'una parada |
| `GET /targets` | Parades resoltes i els `stop_id` que s'han trobat |
| `GET /stops/search?feed=emt&q=garbi` | Cerca parades per nom en un feed (màx. 20) |
| `GET /health` | Estat dels feeds, errors de càrrega i resum per parada |
| `GET /debug/{feed}/{fitxer}?n=5` | Primeres `n` files d'un fitxer del GTFS (`stops.txt`, `calendar.txt`…) |
| `POST /reload?force_download=true` | Torna a baixar els GTFS i recarrega la configuració |

**Paràmetres d'eixides:**

| Paràmetre | `/departures` | `/departures/{id}` | Descripció |
|---|---|---|---|
| `limit` | 5 (1–30) | 8 (1–50) | Màxim d'eixides per parada |
| `window` | 90 (5–360) | 90 (5–360) | Finestra de temps cap avant, en minuts |

**Exemple** (`GET /departures/renfe-nord-c2?limit=2`, valors il·lustratius):

```json
{
  "target": "renfe-nord-c2",
  "label": "Renfe C2 · València-Estació del Nord",
  "mode": "arrival_departure",
  "generated_at": "2026-12-09T08:15:02+01:00",
  "departures": [
    {
      "line": "C2",
      "headsign": "Moixent",
      "stop": "València-Estació del Nord",
      "scheduled_arrival": "2026-12-09T08:20:00+01:00",
      "expected_arrival": "2026-12-09T08:22:00+01:00",
      "arrival_in_s": 418,
      "arrival_in_min": 6,
      "delay_s": 120,
      "realtime": true,
      "source": "realtime",
      "scheduled_departure": "2026-12-09T08:22:00+01:00",
      "expected_departure": "2026-12-09T08:24:00+01:00",
      "departure_in_s": 538,
      "departure_in_min": 8,
      "dwell_s": 120,
      "status": "approaching"
    }
  ]
}
```

**Camps de cada eixida:**

| Camp | Descripció |
|---|---|
| `line`, `headsign`, `stop` | Línia, destinació i nom de la parada |
| `scheduled_arrival` / `expected_arrival` | Hora programada i hora esperada (programada + retard) |
| `arrival_in_s` / `arrival_in_min` | Temps restant fins a l'arribada (mai negatiu) |
| `delay_s` | Retard en segons, o `null` si no hi ha dades en temps real |
| `realtime` / `source` | `true` + `"realtime"` si s'ha aplicat un retard GTFS-RT; `true` + `"metrovalencia-live"` si ve de la web de Metrovalència (`live`); `true` + `"emt-realtime"` si ve del temps real d'EMT (`realtime_stops`); `false` + `"schedule"` si és només horari |
| `warning` | *Només a la resposta, si cal.* El temps real configurat ha fallat i es mostra l'horari teòric (EMT, Metrovalència), o no hi ha feed GTFS-RT amb `realtime_only` |
| `scheduled_departure`, `expected_departure`, `departure_in_s`, `departure_in_min` | *Només en mode `arrival_departure`* |
| `dwell_s` | *Només en mode `arrival_departure`.* Segons que el tren està aturat |
| `status` | *Només en mode `arrival_departure`.* `approaching` o `at_platform` (ja ha arribat i encara no ha eixit) |

### Metrovalència en temps real

Consulta el mateix servei que usa la pàgina «Consulta de horarios» de metrovalencia.es.
Funciona per a **qualsevol estació**; `{station}` pot ser l'**id** o el **nom** (`81`, `Garbí`).

> ⚠️ És un endpoint **no documentat**. Pot canviar sense avís; en eixe cas l'API respon amb un error 502 explicatiu.

| Ruta | Què torna |
|---|---|
| `GET /metro/stations?q=garbi` | Estacions (`id` i `name`); `q` filtra per nom |
| `GET /metro/{station}/next?line=&destination=&limit=10` | Pròxims trens/tramvies: línia, destinació, `arrival_in_min` i `expected_arrival` |
| `GET /metro/{station}/directions` | Sentits (destinacions) amb servei a l'estació |
| `GET /metro/{station}/timetable?destination=&day=&upcoming=true&limit=` | Horari del dia d'un sentit (o de tots si no s'indica `destination`) |

**Paràmetres:**

- `line` i `destination` (a `next`) filtren per línia (coincidència exacta) i per destinació (conté el text).
- A `timetable`, `destination` accepta el nom, un fragment del nom o l'id del sentit; `day` és una data `YYYY-MM-DD` (per defecte hui);
  `upcoming=true` només mostra des d'ara (si el dia és hui); `limit` va d'1 a 200.
- Si el dia és hui, cada sentit inclou també `in_min`: els minuts que falten per a cada hora.

**Exemple** (`GET /metro/garbi/next?limit=2`, valors il·lustratius):

```json
{
  "station_id": "81",
  "station": "Garbí",
  "generated_at": "2026-12-09T08:15:02+01:00",
  "arrivals": [
    {"line": "2", "destination": "Llíria", "arrival_in_min": 3, "expected_arrival": "2026-12-09T08:18+01:00"}
  ]
}
```

### Targetes (caducitat)

| Ruta | Descripció |
|---|---|
| `GET /cards` | Estat de totes les targetes configurades |
| `GET /cards/{id}` | Data de venciment (`expires_on`), `days_left` i `status` (`ok` / `expiring` / `expired`). `?refresh=true` força una consulta nova |
| `GET /cards/{id}/text` | Una línia per a consultar-ho ràpid: `SUMA Men. Jove: caduca el 25/12/2026 (queden 11 dies)` |

La targeta es mostra emmascarada (`····7533`). Codis: `404` targeta desconeguda, `502` l'API de targetes no respon i no hi ha cap resposta anterior.

### Codis d'error

| Codi | Quan |
|---|---|
| `404` | Parada (`target`) o feed desconeguts; estació de Metrovalència inexistent o **ambigua** (el missatge llista les opcions); sentit sense coincidències |
| `502` | No es pot connectar amb metrovalencia.es o la web ha canviat de format |

Als targets amb `realtime_only`, una llista buida pot voler dir «no hi ha trens amb temps real» o «el feed GTFS-RT no respon»;
en el segon cas la resposta inclou `"warning": "temps real no disponible ..."`. Als targets d'EMT i de Metrovalència, si el temps real
falla es mostra l'horari teòric (`source: "schedule"`) amb un `warning`.

A `GET /departures`, una parada que falla no tomba la resta: apareix com `{"target": "...", "error": "..."}`.

---

## Com funciona

### 1. Càrrega (a l'arrancar i a `POST /reload`)

1. **Descàrrega dels feeds.** Cada GTFS es guarda a `data/<feed>.zip`. Només es torna a baixar si la còpia té més de `refresh_hours`
   hores (o si forces la recàrrega). Si la descàrrega falla i hi ha còpia local, s'usa aquesta; si no, el feed queda marcat amb error a `/health`.
2. **Càrrega base.** Es llegeixen `stops`, `routes`, `trips`, `calendar`, `calendar_dates` i `frequencies`.
3. **Resolució de parades en tres fases**, pensada per a no carregar en memòria el `stop_times.txt` sencer (que és enorme):
   - **A · Candidates:** per a cada target, les parades que coincideixen amb `match` o que cauen dins del radi de `near`
     (distància calculada amb la fórmula de Haversine).
   - **B · Horaris:** es llig `stop_times.txt` **una sola vegada** i només es guarden les files de les parades candidates
     (i, per a viatges per freqüència, la primera hora de cada viatge).
   - **C · Filtre:** es descarten les parades que no són aptes per a pujar o que no serveixen les línies demanades.
     Les `routes_seen` de `/health` mostren quines línies s'han vist, útil per a depurar un filtre que no troba res.

### 2. Càlcul d'eixides

- Per a cada parada resolta es miren els serveis actius **d'ahir, hui i demà**. Així es capturen els viatges passats de mitjanit
  (hores com `25:10:00` que pertanyen al dia de servei anterior).
- Un servei és actiu si el seu `calendar.txt` el cobreix (dates i dia de la setmana) i, després, s'apliquen les excepcions
  de `calendar_dates.txt` (afegir/llevar serveis en festius).
- Els viatges per **freqüència** (`frequencies.txt`) es desplegen en passades individuals cada `headway_secs`.
- Mode `arrival`: s'inclouen les passades que arriben entre ara i `ara + window`.
  Mode `arrival_departure`: s'inclouen també els trens que ja han arribat però **encara no han eixit**.
- Amb `exclude_terminating`, es descarten els viatges per als quals la parada és l'**última** del seu `stop_times`
  (trens que arriben i acaben, o que continuen com un altre viatge/línia, que en GTFS és un `trip_id` diferent).
- Amb `realtime_only`, es descarten les eixides sense dada GTFS-RT. Els filtres s'apliquen **abans** de retallar a `limit`.
- El resultat s'ordena per hora esperada d'arribada i es retalla a `limit`.

### 3. Temps real GTFS-RT (opcional)

Si el feed té `realtime_url` i `gtfs-realtime-bindings` està instal·lat:

- Es baixa el feed `trip_updates` (cache de **20 s**) i es calcula el retard de cada viatge i parada.
- Per a cada eixida, el retard es busca per aquest ordre: la parada concreta → l'última actualització anterior en la seqüència
  del viatge (el retard es propaga fins que arriba una actualització nova) → el retard global del viatge.
- Si no hi ha dades per a un viatge, l'eixida es queda amb l'horari programat (`realtime: false`). Renfe només publica un retard per
  viatge i només per a trens **en circulació**; un tren que encara no ha eixit de l'origen no en té fins que arrenca.
  Per això, per a veure més trens, deixa `realtime_only: false` i amplia la finestra (`?window=240&limit=25`).
- Si el temps real falla, es registra un avís i l'API **continua servint l'horari programat**
  (excepte als targets amb `realtime_only`, que tornen llista buida amb un camp `warning`).

### 4. Temps real d'EMT

Si un target d'EMT té `realtime_stops`, es consulta el servei d'estimacions d'EMT (`app/emt.py`, sense dependències
extra) amb **una petició per parada** i cache de 20 s. Les eixides tornen amb `source: "emt-realtime"`;
«Próximo» es mostra com a 0 min. Si el target té `routes`, el filtre per línia s'aplica ací.

```yaml
  - id: emt-376
    label: "EMT · Corts Valencianes (parell) - Metro Beniferri"
    feed: emt
    match: "Corts Valencianes (parell) - Metro Beniferri"   # pla B: horari GTFS
    realtime_stops: [376]                                    # número de parada, com al visor d'EMT
```

El número de parada és el que mostra el visor (`geoportal.emtvalencia.es`) i coincideix amb el `stop_id` del GTFS
(`GET /stops/search?feed=emt&q=beniferri`). Si el servei d'EMT falla o no contesta, es cau a l'horari GTFS i la resposta
inclou un `warning`. Si l'URL de l'endpoint canvia, pots indicar-ne una altra amb la variable d'entorn `EMT_RT_URL`.

Si només vols **un sentit**, fixa la parada pel nom (`match`) en comptes d'usar `near`, que agafa totes les parades del radi
(`emt-28` a dalt). Amb `near`, llista a `realtime_stops` totes les parades que vulgues consultar. El GTFS pot estar desfasat
respecte a la xarxa real (línies o destinacions noves); si l'horari de reserva no coincideix, fes `POST /reload?force_download=true`.

### 5. Client de Metrovalència

Serveix els endpoints `/metro/...` i també els targets amb `live` (comparteixen sessió i cache).
Als targets amb `live`, la resposta usa els minuts de la web tal qual (`arrival_in_min`); `arrival_in_s` és aproximat
(`minuts × 60`) perquè la web només dona minuts enters, i `scheduled_arrival` és `null`.

- Obri una sessió a la pàgina de consulta d'horaris, n'extrau el `auth_token` del formulari i la llista d'estacions.
- Fa les consultes al mateix endpoint AJAX que usa la web i analitza el HTML de la resposta.
- La sessió es renova cada 30 minuts o quan el token caduca (amb un reintent automàtic).
- Els temps de la web es llegixen com `1min`, `13 min` o `1h 0min` (= 60 min).
- Cache: **20 s** per als pròxims trens (`/next`) i **1 hora** per a sentits i horaris.
- La resolució d'estacions accepta id, nom exacte o fragment del nom; si hi ha més d'una coincidència, ho diu i llista les opcions.

### 6. Verificador de targetes

`app/card.py` consulta l'API no oficial `metroapi.alexbadi.es` (`GET /tarjeta/{número}`), llig la data de `expiry_field` i en calcula
els dies que queden respecte a **hui** (zona horària de `config.yaml`); per això el resum sempre és actual encara que la resposta estiga en cache.

- **Cache de 15 min** per a les consultes ràpides; `?refresh=true` la salta. Si l'API falla i hi ha una resposta anterior, es serveix amb un `warning`.
- **Revisió en segon pla** (fil daemon que arranca amb l'API) cada `check_hours` hores. Si l'estat és `expiring` o `expired`, escriu un avís al log i,
  si hi ha `notify_url`, fa un POST de text (compatible amb ntfy.sh), com a molt un al dia per targeta i estat.
- `POST /reload` torna a llegir també la secció `cards`.
- La data de caducitat que mostra l'API és la que decideix l'estat: `0` dies = «caduca hui»; negatiu = caducada.

---

## Afegir una parada nova

1. Cerca-la per nom: `GET /stops/search?feed=emt&q=<nom>`.
2. Afegeix un `target` a `config.yaml` amb `match` (o `near`) i, si cal, `routes`.
   Per a bus amb temps real d'EMT, afig també `realtime_stops: [<número de parada>]`.
3. Recarrega: `POST /reload` (o reinicia l'aplicació).
4. Comprova a `GET /targets` i `GET /health` que s'han trobat parades (`stops > 0`) i que `routes_seen` conté la teua línia.
5. Consulta `GET /departures/{id}`.

Si una parada no apareix, `GET /debug/{feed}/stops.txt?n=20` (o `routes.txt`, `calendar.txt`…) mostra com és el GTFS realment.

---

## Limitacions i coses a verificar

- **URL i claus dels GTFS.** Les URL d'EMT i de Renfe (i la ruta del GTFS-RT de Renfe) poden canviar o demanar clau;
  revisa-les a `config.yaml` si un feed apareix amb error a `/health`.
- **Nom de l'estació de Renfe.** El `match` de l'Estació del Nord depén de com la nomene el GTFS; comprova-ho amb
  `/stops/search?feed=renfe&q=nord`. Igualment, comprova que `route_short_name` siga `C2`, `62` i `23` en cada feed.
- **`realtime_only` amaga els trens llunyans.** El GTFS-RT de Renfe només inclou els viatges pròxims o en curs; els que encara no hi
  apareixen (o estan cancel·lats) no es mostren. Per això els targets de Renfe de l'exemple no el fan servir; amb `true` la llista pot ser molt curta.
- **Estació del Nord (Renfe).** El GTFS actual la serveix amb C1, C2, C3, C5 i C6 (C3 i C5 amb molt pocs trens al dia). `renfe-nord` les mostra totes.
- **Horari programat ≠ temps real.** Sense `realtime_url` (o sense `gtfs-realtime-bindings`), les eixides són horari teòric.
  Mira el camp `realtime`/`source` de cada resultat.
- **`live` depén de la web de Metrovalència.** Si canvia el format o cau, el target torna a l'horari teòric (`source: "schedule"`) amb un `warning`.
  Sense `live`, un target de metro mostra **només l'horari GTFS**, que no coincidix amb la web quan hi ha retards.
- **Endpoints no oficials.** Els clients de Metrovalència, d'EMT i de targetes depenen de serveis no documentats (l'últim, de tercers) que poden canviar.
- **Temps real d'EMT no verificat contra el servei en viu.** El client usa l'endpoint d'estimacions conegut (`MapUtilsPetitions.php?sec=getSAE`); si no
  respon com s'espera, el target cau a l'horari amb un `warning`. Pots canviar l'URL amb `EMT_RT_URL`. El parser espera XML amb arrel `<estimacion>`.
- **Caducitat de targetes.** Quin camp és la fi de validesa depén del títol; confirma `expiry_field` comparant amb l'app oficial.
- **Sense autenticació ni CORS.** L'API està pensada per a ús local o dins d'una xarxa de confiança. Si l'exposes a Internet,
  afegeix-hi autenticació i/o un proxy invers.
- **Càrrega síncrona a l'arrancar.** Mentre es baixen i processen els GTFS, l'API no respon.

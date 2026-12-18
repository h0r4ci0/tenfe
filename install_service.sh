#!/usr/bin/env bash
# Instal·la valencia-transit-api com a servei systemd (arrenca amb la Pi i es reinicia si cau).
# Executa'l des de la carpeta del projecte, amb el teu usuari (no cal sudo davant: el demana ell).
#
# Ús:  ./install_service.sh [--host 127.0.0.1] [--port 8000] [--print]
#   --host   127.0.0.1 (per defecte: només la mateixa Pi) o 0.0.0.0 (visible a la xarxa)
#   --port   port de l'API (per defecte 8000)
#   --print  mostra el servei que generaria, sense instal·lar res
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="127.0.0.1"
PORT="8000"
PRINT=0
NAME="valencia-transit-api"

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --print) PRINT=1; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Opció desconeguda: $1" >&2; exit 1 ;;
  esac
done

RUN_USER="${SUDO_USER:-$(id -un)}"

if [ ! -x "$DIR/.venv/bin/python" ]; then
  echo "Falta l'entorn virtual. Crea'l primer:" >&2
  echo "  cd $DIR && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi
if [ ! -f "$DIR/app/main.py" ]; then
  echo "No trobe app/main.py: executa aquest script des de la carpeta del projecte." >&2
  exit 1
fi

ENV_ARG=""
if [ -f "$DIR/.env" ]; then
  ENV_ARG="--env-file $DIR/.env"      # NAP_API_KEY, SUMA_JOVE_NUMBER...
  chmod 600 "$DIR/.env" 2>/dev/null || true
else
  echo "Avís: no hi ha .env. Sense NAP_API_KEY el feed de Metrovalència no es podrà baixar." >&2
fi

UNIT="[Unit]
Description=API de transport de València (Metrovalència, EMT, Renfe)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python -m uvicorn app.main:app --host $HOST --port $PORT --no-access-log $ENV_ARG
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target"

if [ "$PRINT" = "1" ]; then
  echo "$UNIT"
  exit 0
fi

echo "$UNIT" | sudo tee "/etc/systemd/system/$NAME.service" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now "$NAME"
echo
echo "Servei instal·lat (usuari: $RUN_USER, $HOST:$PORT)."
echo "  Estat:  systemctl status $NAME"
echo "  Logs:   journalctl -u $NAME -f"
echo "  Prova:  curl http://127.0.0.1:$PORT/health   (el primer arranc triga una estona: baixa els GTFS)"

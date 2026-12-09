#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
fi

if [ ! -d "venv" ]; then
  echo "[INFO] Creando entorno virtual en ./venv ..."
  python3 -m venv venv
fi

source venv/bin/activate
python init_db.py

echo "[INFO] Iniciando Checador en http://127.0.0.1:8000 ..."
(sleep 2 && open "http://127.0.0.1:8000") &
exec uvicorn app.main:app --host 127.0.0.1 --port 8000

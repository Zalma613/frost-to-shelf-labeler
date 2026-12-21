#!/usr/bin/env sh
# Linux / Raspberry Pi / Android (Termux) indító
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Első indítás: Python környezet létrehozása..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/python run.py "$@"

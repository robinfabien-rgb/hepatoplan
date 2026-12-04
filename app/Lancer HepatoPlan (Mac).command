#!/bin/bash
# Lance HepatoPlan depuis les sources (Python 3.10+ requis : https://www.python.org/downloads/)
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Première installation, quelques minutes…"
  python3 -m venv .venv && .venv/bin/pip install --upgrade pip && .venv/bin/pip install -r requirements.txt
fi
.venv/bin/python -m hepatoplan_app

@echo off
rem Lance HepatoPlan depuis les sources (Python 3.10+ requis : https://www.python.org/downloads/)
cd /d "%~dp0"
if not exist .venv (
  echo Premiere installation, quelques minutes...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
start "" .venv\Scripts\pythonw -m hepatoplan_app

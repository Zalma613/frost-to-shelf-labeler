@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo Elso inditas: Python kornyezet letrehozasa...
  python -m venv .venv || (echo HIBA: telepitsd a Python 3.11+ verziot a python.org-rol! & pause & exit /b 1)
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python run.py %*
pause

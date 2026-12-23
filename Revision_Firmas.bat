@echo off
rem Abre la interfaz de revision de firmas
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Falta el entorno de Python. Revise el README.
  pause
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0src\python\app.py"

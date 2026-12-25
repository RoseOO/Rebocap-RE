@echo off
setlocal
set "PY=C:\Program Files\PostgreSQL\16\pgAdmin 4\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0rebocap_remap.py" %*
echo.
pause

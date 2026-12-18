@echo off
cd /d "%~dp0"
py -3 local_workflow.py --page supervision
if errorlevel 1 (
    echo.
    echo No se pudo iniciar la supervision local. Verifica Python y las dependencias del proyecto.
    pause
)

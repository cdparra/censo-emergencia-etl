@echo off
cd /d "%~dp0"
py -3 local_workflow.py
if errorlevel 1 (
    echo.
    echo No se pudo iniciar el flujo local. Verifica Python y las dependencias del proyecto.
    pause
)

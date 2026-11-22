@echo off
rem Runs the interface with the stand-in engine (no FreeCAD needed; shapes are approximate).
setlocal
set "STRATA_ROOT=%~dp0.."
set "STRATA_PORT=8765"
where python >nul 2>nul || (echo Python 3 is required for preview mode: https://www.python.org/downloads/ & pause & exit /b 1)
start "Strata preview engine" /min cmd /k "python "%STRATA_ROOT%\engine\server.py" --mock"
call "%~dp0open-window.bat"

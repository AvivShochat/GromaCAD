@echo off
rem GromaCAD server mode: other computers on the network open GromaCAD in a browser, with the access code
rem shown below. Stays open until you close this window (or press Ctrl+C). See docs\REMOTE.md.
rem Extra options go to the engine:  server.bat --host 192.168.1.20   --new-code   --tls-cert c.pem --tls-key k.pem
setlocal
set "GROMA_ROOT=%~dp0.."
if "%GROMA_PORT%"=="" set "GROMA_PORT=8765"

set "PY=%GROMA_ROOT%\freecad\bin\python.exe"
if exist "%PY%" goto found
if not "%FREECAD_DIR%"=="" if exist "%FREECAD_DIR%\bin\python.exe" set "PY=%FREECAD_DIR%\bin\python.exe" & goto found
for %%D in ("%ProgramFiles%\FreeCAD 26.3" "%ProgramFiles%\FreeCAD 1.1" "%ProgramFiles%\FreeCAD 1.0" "%LOCALAPPDATA%\Programs\FreeCAD 1.1" "%LOCALAPPDATA%\Programs\FreeCAD 26.3") do (
  if exist "%%~D\bin\python.exe" set "PY=%%~D\bin\python.exe"
)
if exist "%PY%" goto found
echo FreeCAD 1.1 was not found. Install GromaCAD again, or set FREECAD_DIR to a FreeCAD folder.
pause
exit /b 1

:found
powershell -NoProfile -Command "try { $s = irm http://127.0.0.1:%GROMA_PORT%/api/status -TimeoutSec 2; exit 0 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 (
  echo GromaCAD is already running on this computer. Close its windows ^(the engine stops about a minute later^),
  echo then start GromaCAD Server again.
  pause
  exit /b 1
)
title GromaCAD Server
cd /d "%GROMA_ROOT%"
"%PY%" "%GROMA_ROOT%\engine\server.py" --remote %*
pause

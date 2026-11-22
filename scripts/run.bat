@echo off
rem Strata launcher: starts the FreeCAD-powered engine and opens the app window.
setlocal
set "STRATA_ROOT=%~dp0.."
set "PORT=8765"

if not "%FREECAD_DIR%"=="" goto found
for %%D in ("%ProgramFiles%\FreeCAD 26.3" "%ProgramFiles%\FreeCAD 1.1" "%ProgramFiles%\FreeCAD 1.0" "%LOCALAPPDATA%\Programs\FreeCAD 1.1" "%LOCALAPPDATA%\Programs\FreeCAD 26.3") do (
  if exist "%%~D\bin\python.exe" set "FREECAD_DIR=%%~D"
)
if "%FREECAD_DIR%"=="" (
  echo.
  echo  FreeCAD was not found. Install FreeCAD 1.1 from https://www.freecad.org/downloads.php
  echo  or set FREECAD_DIR to its install folder, for example:
  echo     set FREECAD_DIR=C:\Program Files\FreeCAD 1.1
  echo.
  echo  To try the interface without FreeCAD, run scripts\run-preview.bat
  pause
  exit /b 1
)

:found
echo Using FreeCAD at %FREECAD_DIR%
set "STRATA_PORT=%PORT%"
start "Strata engine" /min cmd /k ""%FREECAD_DIR%\bin\python.exe" "%STRATA_ROOT%\engine\server.py""
call "%~dp0open-window.bat"

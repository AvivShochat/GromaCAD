@echo off
rem Waits for the engine, then opens Strata in its own app window (Edge or Chrome app mode).
set "URL=http://127.0.0.1:8765/"
for /l %%i in (1,1,30) do (
  powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing %URL%api/status -TimeoutSec 1 | Out-Null; exit 0 } catch { exit 1 }" && goto ready
  timeout /t 1 /nobreak >nul
)
echo The engine did not start. Check the "Strata engine" window for errors.
pause
exit /b 1
:ready
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" (
  start "" "%CHROME%" --app=%URL% --window-size=1600,960 --user-data-dir="%LOCALAPPDATA%\Strata\browser"
) else if exist "%EDGE%" (
  start "" "%EDGE%" --app=%URL% --window-size=1600,960 --user-data-dir="%LOCALAPPDATA%\Strata\browser"
) else (
  start "" %URL%
)

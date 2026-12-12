@echo off
rem Installs GromaCAD from this folder into %LOCALAPPDATA%\GromaCAD and starts it.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 pause

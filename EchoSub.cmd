@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" call "%~dp0Setup.cmd" || exit /b 1
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0EchoSub.pyw"

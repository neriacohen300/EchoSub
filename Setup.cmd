@echo off
rem Prepares EchoSub on this PC: Python 3.11 and the libraries, all inside this folder. EchoSub.cmd runs it the first time.
setlocal
cd /d "%~dp0"
title Setting up EchoSub

set "UV=uv"
where uv >nul 2>nul && goto found
set "UV=%USERPROFILE%\.local\bin\uv.exe"
if exist "%UV%" goto found
echo EchoSub needs the free program "uv" (by Astral) to install its libraries.
choice /c YN /m "Install it now with winget"
if errorlevel 2 goto failed
winget install --id astral-sh.uv --exact --source winget
if errorlevel 1 goto failed
set "UV=%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe"
if not exist "%UV%" (
  echo uv is installed. Please close this window and start EchoSub again.
  pause
  exit /b 1
)

:found
set "EXTRA="
where nvidia-smi >nul 2>nul && set "EXTRA=--extra nvidia"
if defined EXTRA (echo An NVIDIA graphics card was found. Downloading about 1 GB...) else (echo No NVIDIA graphics card was found, so EchoSub will use the processor. Downloading about 300 MB...)
"%UV%" sync --python 3.11 --no-dev %EXTRA%
if errorlevel 1 goto failed
echo.
echo EchoSub is ready.
exit /b 0

:failed
echo.
echo EchoSub could not be set up. README.md describes the steps.
pause
exit /b 1

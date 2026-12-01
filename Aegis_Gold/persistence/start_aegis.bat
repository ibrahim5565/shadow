@echo off
title Aegis-Gold Manual Start
cd /d "%~dp0.."
set "PYTHON_EXE=python"
if exist "%~dp0..\.venv_cuda\Scripts\python.exe" set "PYTHON_EXE=%~dp0..\.venv_cuda\Scripts\python.exe"
echo Starting the reviewed entry point once.
"%PYTHON_EXE%" "%~dp0..\start_aegis.py"
echo Aegis stopped. No automatic restart is configured.
pause

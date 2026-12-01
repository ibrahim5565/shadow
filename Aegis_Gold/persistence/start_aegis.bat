@echo off
title Aegis-Gold Manual Start
cd /d "%~dp0.."
echo Starting the reviewed Aegis entry point once.
python "%~dp0..\start_aegis.py"
echo Aegis stopped. No automatic restart is configured.
pause

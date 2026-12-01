@echo off
title Aegis-Gold Manual Start
cd /d "%~dp0"
echo.
echo Aegis-Gold manual startup
echo No MT5 terminal auto-launch, watchdog, lock deletion, or restart loop.
echo MT5 order execution is hard-disabled in config/settings.py.
echo.
python "%~dp0start_aegis.py"
echo.
echo Aegis stopped. Review logs before any manual restart.
pause

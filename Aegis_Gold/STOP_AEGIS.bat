@echo off
title AEGIS-GOLD - EMERGENCY STOP
color 0C
echo.
echo AEGIS-GOLD - TARGETED EMERGENCY STOP
echo.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = [IO.Path]::GetFullPath((Get-Location).Path).TrimEnd([char]92); " ^
  "$procs = Get-CimInstance Win32_Process | Where-Object { " ^
  "$_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -and " ^
  "$_.CommandLine.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and " ^
  "$_.CommandLine -match '(?i)(start_aegis|watchdog)\.py|core[\\/]+main\.py' }; " ^
  "$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; " ^
  "Write-Host ('Stopped ' + @($procs).Count + ' Aegis Python process(es).')"
echo.
echo Emergency stop command completed. Verify Aegis processes in Task Manager.
pause

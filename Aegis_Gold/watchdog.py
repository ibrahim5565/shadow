"""Legacy Aegis watchdog disabled.

The previous watchdog could start the trading bot and restart the MT5 terminal.
Manual startup is now performed only through start_aegis.py. This module is
intentionally inert so it cannot launch or restart trading processes.
"""
raise SystemExit("BLOCKED: legacy watchdog is disabled; use start_aegis.py for manual startup.")

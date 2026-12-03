"""Disabled legacy Telegram controller.

The former controller advertised never-pause behaviour and ignored stop
commands. The active supported controller is modules.telegram_bot.TelegramBot.
This compatibility shim cannot poll Telegram, resume trading, restart
processes, or send broker orders.
"""
import logging

logger = logging.getLogger("aegis.telegram.legacy")


class AdvancedTelegramController:
    def __init__(self, *args, **kwargs):
        self.command_handlers = {}
        self.running = False
        logger.warning(
            "Legacy AdvancedTelegramController is disabled; use modules.telegram_bot.TelegramBot."
        )

    def register_commands(self):
        return {}

    def send_message(self, *args, **kwargs):
        logger.warning("Legacy Telegram send_message is disabled.")
        return False

    def start_monitoring(self):
        logger.warning("Legacy Telegram monitoring is disabled.")
        self.running = False
        return False

    def cmd_never_pause(self, *args, **kwargs):
        return "BLOCKED: never-pause mode is disabled."

    def cmd_always_running(self, *args, **kwargs):
        return "BLOCKED: legacy resume is disabled. Check the active risk manager."

    def cmd_stop(self, *args, **kwargs):
        return "Legacy stop handler unavailable. Use the active Aegis control interface."

    def cmd_emergency(self, *args, **kwargs):
        return (
            "Legacy emergency handler cannot manage broker positions. "
            "Verify and manage positions manually in MT5."
        )

    def cmd_restart(self, *args, **kwargs):
        return "Automatic restart is disabled. Restart Aegis manually after reviewing logs."

    def get_system_status(self):
        return {"bot_status": "LEGACY_CONTROLLER_DISABLED", "execution_enabled": False}


class TelegramController(AdvancedTelegramController):
    """Legacy import-compatible wrapper; all monitoring remains disabled."""
    pass

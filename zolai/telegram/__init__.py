"""
Zolai Telegram Bot Module

Provides a Telegram bot interface for Zolai language services with
superadmin panel integration for bot management.
"""

from .bot import ZolaiTelegramBot, create_bot
from .handlers import register_handlers
from .models import BotConfig, BotUser, BotSession
from .admin import TelegramAdminPanel

__all__ = [
    "ZolaiTelegramBot",
    "create_bot",
    "register_handlers",
    "BotConfig",
    "BotUser",
    "BotSession",
    "TelegramAdminPanel",
]

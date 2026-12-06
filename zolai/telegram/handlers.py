"""
Telegram Bot Handlers
"""

from __future__ import annotations
import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext

from .models import BotConfig, BotRole

logger = logging.getLogger(__name__)

user_router = Router()
admin_router = Router()


def is_admin(user_id: int, config: BotConfig) -> bool:
    return user_id in config.admin_ids or user_id in config.superadmin_ids


def is_superadmin(user_id: int, config: BotConfig) -> bool:
    return user_id in config.superadmin_ids


@user_router.message(CommandStart())
async def cmd_start(message: Message, config: BotConfig):
    """Handle /start command"""
    user_id = message.from_user.id
    role = "Superadmin" if is_superadmin(user_id, config) else ("Admin" if is_admin(user_id, config) else "User")
    
    text = (
        f"🤖 Welcome to Zolai Bot!\n\n"
        f"Your role: <b>{role}</b>\n"
        f"User ID: <code>{user_id}</code>\n\n"
        f"Use /help to see available commands."
    )
    await message.answer(text)


@user_router.message(Command("help"))
async def cmd_help(message: Message, config: BotConfig):
    """Handle /help command"""
    user_id = message.from_user.id
    is_admin_user = is_admin(user_id, config)
    
    base_commands = [
        ("/start", "Start the bot"),
        ("/help", "Show this help"),
        ("/language", "Set your language"),
        ("/translate", "Translate text"),
        ("/dictionary", "Search dictionary"),
    ]
    
    admin_commands = [
        ("/stats", "Bot statistics"),
        ("/users", "List users"),
        ("/broadcast", "Broadcast message"),
    ]
    
    superadmin_commands = [
        ("/system", "System status"),
        ("/restart", "Restart bot"),
        ("/logs", "Recent logs"),
    ]
    
    text = "📋 <b>Available Commands</b>\n\n"
    text += "👤 <b>User Commands:</b>\n"
    for cmd, desc in base_commands:
        text += f"  /{cmd} - {desc}\n"
    
    if is_admin_user:
        text += "\n🛡️ <b>Admin Commands:</b>\n"
        for cmd, desc in admin_commands:
            text += f"  /{cmd} - {desc}\n"
    
    if is_superadmin(user_id, config):
        text += "\n👑 <b>Superadmin Commands:</b>\n"
        for cmd, desc in superadmin_commands:
            text += f"  /{cmd} - {desc}\n"
    
    await message.answer(text)


@user_router.message(Command("stats"))
async def cmd_stats(message: Message, config: BotConfig, bot_instance=None):
    """Show bot statistics (admin only)"""
    user_id = message.from_user.id
    if not is_admin(user_id, config):
        await message.answer("❌ Admin access required")
        return
    
    if bot_instance:
        stats = bot_instance.stats
        text = (
            f"📊 <b>Bot Statistics</b>\n\n"
            f"Status: {stats.status.value}\n"
            f"Uptime: {stats.uptime_seconds:.0f}s\n"
            f"Total Users: {stats.total_users}\n"
            f"Active (24h): {stats.active_users_24h}\n"
            f"Total Messages: {stats.total_messages}\n"
            f"Messages (24h): {stats.messages_24h}\n"
            f"Errors (24h): {stats.errors_24h}\n"
        )
        await message.answer(text)
    else:
        await message.answer("Stats unavailable")


@user_router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, config: BotConfig, bot_instance=None):
    """Broadcast message to all users (admin only)"""
    user_id = message.from_user.id
    if not is_admin(user_id, config):
        await message.answer("❌ Admin access required")
        return
    
    text = message.text.replace("/broadcast", "").strip()
    if not text:
        await message.answer("Usage: /broadcast <message>")
        return
    
    if bot_instance:
        # In real implementation, fetch user IDs from database
        await message.answer(f"📢 Broadcast sent: {text}")
    else:
        await message.answer("Broadcast unavailable")


def register_handlers(dp, config: BotConfig):
    """Register all handlers"""
    # Inject config into handlers
    dp.message.middleware(ConfigMiddleware(config))
    dp.callback_query.middleware(ConfigMiddleware(config))
    
    dp.include_router(user_router)
    dp.include_router(admin_router)
    
    logger.info("Handlers registered")


class ConfigMiddleware:
    """Middleware to inject config into handlers"""
    
    def __init__(self, config: BotConfig):
        self.config = config
    
    async def __call__(self, handler, event, data):
        data["config"] = self.config
        return await handler(event, data)

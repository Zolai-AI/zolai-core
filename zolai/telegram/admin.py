"""
Telegram Admin Panel Integration
"""

from __future__ import annotations
import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from .models import BotConfig, BotRole

logger = logging.getLogger(__name__)

admin_router = Router()


class AdminState(StatesGroup):
    """Admin panel states"""
    MAIN = State()
    USER_MANAGEMENT = State()
    BROADCAST = State()
    SYSTEM_CONTROL = State()
    SETTINGS = State()


def is_superadmin(user_id: int, config: BotConfig) -> bool:
    return user_id in config.superadmin_ids


def get_main_keyboard(config: BotConfig) -> InlineKeyboardMarkup:
    """Main admin panel keyboard"""
    buttons = [
        [InlineKeyboardButton(text="👥 Users", callback_data="admin:users")],
        [InlineKeyboardButton(text="📊 Statistics", callback_data="admin:stats")],
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="admin:broadcast")],
        [InlineKeyboardButton(text="⚙️ Settings", callback_data="admin:settings")],
        [InlineKeyboardButton(text="🔄 System Control", callback_data="admin:system")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_system_keyboard() -> InlineKeyboardMarkup:
    """System control keyboard"""
    buttons = [
        [InlineKeyboardButton(text="🔄 Restart Bot", callback_data="sys:restart")],
        [InlineKeyboardButton(text="⏸️ Pause Bot", callback_data="sys:pause")],
        [InlineKeyboardButton(text="▶️ Resume Bot", callback_data="sys:resume")],
        [InlineKeyboardButton(text="📋 View Logs", callback_data="sys:logs")],
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin:main")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@admin_router.message(Command("admin"))
async def cmd_admin(message: Message, config: BotConfig, state: FSMContext):
    """Open admin panel (superadmin only)"""
    user_id = message.from_user.id
    if not is_superadmin(user_id, config):
        await message.answer("❌ Superadmin access required")
        return
    
    await state.set_state(AdminState.MAIN)
    await message.answer(
        "👑 <b>Zolai Superadmin Panel</b>\n\n"
        "Welcome to the admin control panel. Select an option below:",
        reply_markup=get_main_keyboard(config)
    )


@admin_router.callback_query(F.data == "admin:main")
async def cb_admin_main(callback: CallbackQuery, config: BotConfig, state: FSMContext):
    """Return to main admin panel"""
    if not is_superadmin(callback.from_user.id, config):
        await callback.answer("❌ Access denied", show_alert=True)
        return
    
    await state.set_state(AdminState.MAIN)
    await callback.message.edit_text(
        "👑 <b>Zolai Superadmin Panel</b>\n\n"
        "Welcome to the admin control panel. Select an option below:",
        reply_markup=get_main_keyboard(config)
    )
    await callback.answer()


@admin_router.callback_query(F.data == "admin:stats")
async def cb_admin_stats(callback: CallbackQuery, config: BotConfig, bot_instance=None):
    """Show detailed statistics"""
    if not is_superadmin(callback.from_user.id, config):
        await callback.answer("❌ Access denied", show_alert=True)
        return
    
    if bot_instance:
        stats = bot_instance.stats
        text = (
            f"📊 <b>Detailed Statistics</b>\n\n"
            f"Status: {stats.status.value}\n"
            f"Uptime: {stats.uptime_seconds:.0f}s\n"
            f"Total Users: {stats.total_users}\n"
            f"Active (24h): {stats.active_users_24h}\n"
            f"Total Messages: {stats.total_messages}\n"
            f"Messages (24h): {stats.messages_24h}\n"
            f"Errors (24h): {stats.errors_24h}\n"
        )
    else:
        text = "Statistics unavailable"
    
    await callback.message.edit_text(text, reply_markup=get_main_keyboard(config))
    await callback.answer()


@admin_router.callback_query(F.data == "admin:system")
async def cb_admin_system(callback: CallbackQuery, config: BotConfig):
    """System control panel"""
    if not is_superadmin(callback.from_user.id, config):
        await callback.answer("❌ Access denied", show_alert=True)
        return
    
    await callback.message.edit_text(
        "🔄 <b>System Control</b>\n\n"
        "Manage bot system operations:",
        reply_markup=get_system_keyboard()
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("sys:"))
async def cb_system_control(callback: CallbackQuery, config: BotConfig, bot_instance=None):
    """Handle system control actions"""
    if not is_superadmin(callback.from_user.id, config):
        await callback.answer("❌ Access denied", show_alert=True)
        return
    
    action = callback.data.split(":")[1]
    
    if action == "restart" and bot_instance:
        await callback.message.edit_text("🔄 Restarting bot...")
        await bot_instance.restart()
        await callback.message.edit_text("✅ Bot restarted", reply_markup=get_system_keyboard())
    
    elif action == "pause" and bot_instance:
        # In real implementation, pause bot polling
        await callback.message.edit_text("⏸️ Bot paused", reply_markup=get_system_keyboard())
    
    elif action == "resume" and bot_instance:
        # In real implementation, resume bot polling
        await callback.message.edit_text("▶️ Bot resumed", reply_markup=get_system_keyboard())
    
    elif action == "logs":
        # In real implementation, fetch recent logs
        await callback.message.edit_text("📋 Recent logs:\n<pre>No logs available</pre>", reply_markup=get_system_keyboard())
    
    await callback.answer()


@admin_router.callback_query(F.data == "admin:broadcast")
async def cb_admin_broadcast(callback: CallbackQuery, config: BotConfig, state: FSMContext):
    """Broadcast message panel"""
    if not is_superadmin(callback.from_user.id, config):
        await callback.answer("❌ Access denied", show_alert=True)
        return
    
    await state.set_state(AdminState.BROADCAST)
    await callback.message.edit_text(
        "📢 <b>Broadcast Message</b>\n\n"
        "Send a message to all users. Reply with the message text.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Cancel", callback_data="admin:main")]
        ])
    )
    await callback.answer()


@admin_router.message(AdminState.BROADCAST)
async def process_broadcast(message: Message, config: BotConfig, state: FSMContext, bot_instance=None):
    """Process broadcast message"""
    if not is_superadmin(message.from_user.id, config):
        return
    
    if bot_instance:
        # In real implementation, fetch all user IDs and broadcast
        result = await bot_instance.broadcast(message.text, [])
        await message.answer(f"✅ Broadcast sent: {result['success']} success, {result['failed']} failed")
    else:
        await message.answer("✅ Broadcast simulated (bot not running)")
    
    await state.set_state(AdminState.MAIN)
    await message.answer("👑 <b>Superadmin Panel</b>", reply_markup=get_main_keyboard(config))


def register_admin_handlers(dp, config: BotConfig):
    """Register admin panel handlers"""
    dp.include_router(admin_router)
    logger.info("Admin panel handlers registered")


class TelegramAdminPanel:
    """Admin panel class for external integration"""
    
    def __init__(self, config: BotConfig, bot_instance=None):
        self.config = config
        self.bot_instance = bot_instance
    
    def is_superadmin(self, user_id: int) -> bool:
        return user_id in self.config.superadmin_ids
    
    async def get_stats(self):
        if self.bot_instance:
            return self.bot_instance.stats
        return None
    
    async def broadcast(self, text: str, user_ids: list[int]):
        if self.bot_instance:
            return await self.bot_instance.broadcast(text, user_ids)
        return {"success": 0, "failed": 0, "blocked": []}
    
    async def restart_bot(self):
        if self.bot_instance:
            await self.bot_instance.restart()
            return True
        return False

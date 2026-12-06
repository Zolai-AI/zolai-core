"""
Zolai Telegram Bot Core
"""

from __future__ import annotations
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage

from .models import BotConfig, BotStatus, BotStats
from .handlers import register_handlers

logger = logging.getLogger(__name__)


class ZolaiTelegramBot:
    """Main Telegram bot class with superadmin management"""
    
    def __init__(self, config: BotConfig):
        self.config = config
        self.bot: Optional[Bot] = None
        self.dp: Optional[Dispatcher] = None
        self._status = BotStatus.STOPPED
        self._stats = BotStats()
        self._start_time: Optional[float] = None
        self._tasks: list[asyncio.Task] = []
    
    @property
    def status(self) -> BotStatus:
        return self._status
    
    @property
    def stats(self) -> BotStats:
        if self._start_time:
            self._stats.uptime_seconds = asyncio.get_event_loop().time() - self._start_time
        return self._stats
    
    async def initialize(self) -> None:
        """Initialize bot and dispatcher"""
        self.bot = Bot(
            token=self.config.token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML)
        )
        
        # Use Redis storage if available, else memory
        try:
            import redis.asyncio as redis
            redis_client = redis.from_url("redis://localhost:6379/0")
            storage = RedisStorage(redis_client)
        except Exception:
            storage = MemoryStorage()
        
        self.dp = Dispatcher(storage=storage)
        register_handlers(self.dp, self.config)
        
        # Register admin commands
        from .admin import register_admin_handlers
        register_admin_handlers(self.dp, self.config)
        
        logger.info("Bot initialized")
    
    async def start(self) -> None:
        """Start the bot"""
        if not self.bot or not self.dp:
            await self.initialize()
        
        self._status = BotStatus.STARTING
        self._start_time = asyncio.get_event_loop().time()
        
        if self.config.enable_webhook and self.config.webhook_url:
            await self._start_webhook()
        else:
            await self._start_polling()
        
        self._status = BotStatus.RUNNING
        logger.info("Bot started")
    
    async def _start_polling(self) -> None:
        """Start long polling"""
        await self.dp.start_polling(self.bot, allowed_updates=self.dp.resolve_used_update_types())
    
    async def _start_webhook(self) -> None:
        """Start webhook server"""
        from aiohttp import web
        
        async def handle_webhook(request):
            update = await request.json()
            await self.dp.feed_update(self.bot, update)
            return web.Response(text="OK")
        
        app = web.Application()
        app.router.add_post(self.config.webhook_path, handle_webhook)
        
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.config.webhook_port)
        await site.start()
        
        await self.bot.set_webhook(self.config.webhook_url)
        self._tasks.append(asyncio.create_task(self._keep_webhook_alive()))
    
    async def _keep_webhook_alive(self) -> None:
        """Periodically refresh webhook"""
        while self._status == BotStatus.RUNNING:
            await asyncio.sleep(300)
            if self.bot:
                await self.bot.set_webhook(self.config.webhook_url)
    
    async def stop(self) -> None:
        """Stop the bot gracefully"""
        self._status = BotStatus.STOPPING
        
        for task in self._tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        
        if self.dp:
            await self.dp.stop_polling()
        
        if self.bot:
            await self.bot.session.close()
        
        self._status = BotStatus.STOPPED
        logger.info("Bot stopped")
    
    async def restart(self) -> None:
        """Restart the bot"""
        await self.stop()
        await asyncio.sleep(1)
        await self.start()
    
    async def send_message(self, chat_id: int, text: str, **kwargs) -> None:
        """Send a message"""
        if self.bot:
            await self.bot.send_message(chat_id, text, **kwargs)
    
    async def broadcast(self, text: str, user_ids: list[int]) -> dict:
        """Broadcast message to multiple users"""
        results = {"success": 0, "failed": 0, "blocked": []}
        if not self.bot:
            return results
        
        for user_id in user_ids:
            try:
                await self.bot.send_message(user_id, text)
                results["success"] += 1
            except Exception as e:
                if "blocked" in str(e).lower():
                    results["blocked"].append(user_id)
                results["failed"] += 1
                logger.warning(f"Failed to send to {user_id}: {e}")
        return results


async def create_bot(config: BotConfig) -> ZolaiTelegramBot:
    """Factory function to create and initialize bot"""
    bot = ZolaiTelegramBot(config)
    await bot.initialize()
    return bot

"""
Bot Manager Service

Singleton service that loads bot configurations from the database and manages
their lifecycle (start/stop/restart) using the ZolaiTelegramBot class.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Optional

from ..data.database import get_manager
from ..data.models import BotRecord
from ..telegram.bot import ZolaiTelegramBot, create_bot
from ..telegram.models import BotConfig

logger = logging.getLogger(__name__)


class BotManagerService:
    """Singleton manager for all Telegram bots."""

    _instance: Optional["BotManagerService"] = None
    _lock = threading.Lock()

    def __new__(cls) -> "BotManagerService":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._bots: dict[int, ZolaiTelegramBot] = {}
                    cls._instance._tasks: dict[int, asyncio.Task] = {}
                    cls._instance._loop: Optional[asyncio.AbstractEventLoop] = None
                    cls._instance._thread: Optional[threading.Thread] = None
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._initialized = True

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start_event_loop(self) -> None:
        """Start the asyncio event loop in a background thread."""
        if self._thread and self._thread.is_alive():
            return

        def _run_loop() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_forever()

        self._thread = threading.Thread(target=_run_loop, daemon=True, name="bot-manager-loop")
        self._thread.start()

        # Wait for loop to be ready
        while self._loop is None:
            import time
            time.sleep(0.01)

    def stop_event_loop(self) -> None:
        """Stop the background event loop and all bots."""
        if self._loop:
            for bot_id in list(self._bots.keys()):
                self.stop_bot(bot_id)
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread:
                self._thread.join(timeout=5)
            self._thread = None
            self._loop = None

    # ------------------------------------------------------------------
    # Bot operations
    # ------------------------------------------------------------------

    def load_bots_from_db(self) -> None:
        """Load all bot configurations from the database (does not start them)."""
        mgr = get_manager()
        session = mgr.get_session()
        try:
            bots = session.execute(
                __import__("sqlalchemy", fromlist=["select"]).select(BotRecord)
            ).scalars().all()
            logger.info("Loaded %d bot configurations from database", len(bots))
        finally:
            session.close()

    def total_count(self) -> int:
        return len(self._bots)

    def running_count(self) -> int:
        return sum(1 for b in self._bots.values() if b.status.value == "running")

    def get_bot(self, bot_id: int) -> Optional[ZolaiTelegramBot]:
        return self._bots.get(bot_id)

    def start_bot(self, bot_id: int) -> None:
        """Start a bot by loading its config from the DB."""
        mgr = get_manager()
        session = mgr.get_session()
        try:
            bot_row = session.get(BotRecord, bot_id)
            if not bot_row:
                raise ValueError(f"Bot id={bot_id} not found in database")

            if bot_id in self._bots:
                existing = self._bots[bot_id]
                if existing.status.value == "running":
                    logger.warning("Bot %d already running", bot_id)
                    return
                # Remove old instance
                del self._bots[bot_id]

            config = BotConfig(
                token=bot_row.token,
                webhook_url=bot_row.webhook_url,
                admin_ids=json_loads(bot_row.admin_ids),
                superadmin_ids=json_loads(bot_row.superadmin_ids),
                allowed_groups=json_loads(bot_row.allowed_groups),
                rate_limit_per_minute=bot_row.rate_limit_per_minute,
                enable_webhook=bool(bot_row.enable_webhook),
                webhook_port=bot_row.webhook_port or 8443,
                webhook_path=bot_row.webhook_path or "/webhook/telegram",
            )

            if self._loop is None:
                self.start_event_loop()

            # Create and start the bot on the event loop
            future = asyncio.run_coroutine_threadsafe(
                self._start_bot_async(bot_id, config), self._loop
            )
            future.result(timeout=30)

            # Update DB status
            _update_db_status(session, bot_id, "running")
        finally:
            session.close()

    async def _start_bot_async(self, bot_id: int, config: BotConfig) -> None:
        bot = await create_bot(config)
        await bot.start()
        self._bots[bot_id] = bot
        logger.info("Bot %d started successfully", bot_id)

    def stop_bot(self, bot_id: int) -> None:
        """Stop a running bot."""
        bot = self._bots.get(bot_id)
        if not bot:
            logger.warning("Bot %d not running", bot_id)
            return

        if self._loop is None:
            logger.error("No event loop running")
            return

        future = asyncio.run_coroutine_threadsafe(bot.stop(), self._loop)
        future.result(timeout=30)

        del self._bots[bot_id]

        # Update DB status
        mgr = get_manager()
        session = mgr.get_session()
        try:
            _update_db_status(session, bot_id, "stopped")
        finally:
            session.close()

    def restart_bot(self, bot_id: int) -> None:
        """Restart a bot."""
        self.stop_bot(bot_id)
        self.start_bot(bot_id)

    def get_stats(self, bot_id: int) -> Optional[dict]:
        """Get live stats for a running bot."""
        bot = self._bots.get(bot_id)
        if not bot:
            return None
        stats = bot.stats
        return {
            "status": stats.status.value,
            "uptime_seconds": stats.uptime_seconds,
            "total_users": stats.total_users,
            "active_users_24h": stats.active_users_24h,
            "total_messages": stats.total_messages,
            "messages_24h": stats.messages_24h,
            "errors_24h": stats.errors_24h,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def json_loads(value: str) -> list[int]:
    """Safely parse a JSON array of ints."""
    import json as _json
    try:
        return [int(x) for x in _json.loads(value or "[]")]
    except Exception:
        return []


def _update_db_status(session, bot_id: int, status: str) -> None:
    from sqlalchemy import update as sa_update

    from ..data.models import BotRecord
    session.execute(
        sa_update(BotRecord).where(BotRecord.id == bot_id).values(status=status)
    )
    session.commit()


# Module-level singleton accessor
_service: Optional[BotManagerService] = None


def get_service() -> BotManagerService:
    global _service
    if _service is None:
        _service = BotManagerService()
    return _service

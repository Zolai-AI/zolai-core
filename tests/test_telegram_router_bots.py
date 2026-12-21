"""Regression tests for the Telegram bot router DB access paths.

Covers the two endpoints that referenced undefined names (``bots`` in
``list_bots`` and ``bot`` in ``get_bot``) and the house error envelope for
missing/duplicate bots. The router functions are called directly with a real
SQLAlchemy session on a temp SQLite database; the FastAPI dependency objects
are not exercised here.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import HTTPException

from zolai.api import telegram_router
from zolai.data.database import DatabaseManager
from zolai.data.models import BotRecord


@pytest.fixture()
def db(tmp_path) -> Iterator[DatabaseManager]:
    mgr = DatabaseManager(f"sqlite:///{tmp_path / 'telegram_bots.db'}")
    mgr.init_db()
    yield mgr
    mgr.dispose()


def _make_bot(mgr: DatabaseManager, name: str = "testbot") -> BotRecord:
    session = mgr.get_session()
    try:
        bot = BotRecord(name=name, token="token-placeholder")
        session.add(bot)
        session.commit()
        session.refresh(bot)
        return bot
    finally:
        session.close()


def test_list_bots_returns_configured_bots(db: DatabaseManager) -> None:
    _make_bot(db, "alpha")
    _make_bot(db, "beta")
    session = db.get_session()
    try:
        items = telegram_router.list_bots(current_user=None, db=session)
    finally:
        session.close()
    assert {item.name for item in items} == {"alpha", "beta"}


def test_list_bots_empty(db: DatabaseManager) -> None:
    session = db.get_session()
    try:
        items = telegram_router.list_bots(current_user=None, db=session)
    finally:
        session.close()
    assert items == []


def test_get_bot_returns_bot(db: DatabaseManager) -> None:
    bot = _make_bot(db, "gamma")
    session = db.get_session()
    try:
        resp = telegram_router.get_bot(bot_id=bot.id, current_user=None, db=session)
    finally:
        session.close()
    assert resp.id == bot.id
    assert resp.name == "gamma"


def test_get_bot_missing_returns_404(db: DatabaseManager) -> None:
    session = db.get_session()
    try:
        with pytest.raises(HTTPException) as excinfo:
            telegram_router.get_bot(bot_id=999_999, current_user=None, db=session)
    finally:
        session.close()
    assert excinfo.value.status_code == 404
    assert excinfo.value.detail["error"] == "BOT_NOT_FOUND"


def test_create_bot_duplicate_returns_409(db: DatabaseManager) -> None:
    _make_bot(db, "delta")
    payload = telegram_router.BotCreate(name="delta", token="token-placeholder")
    session = db.get_session()
    try:
        with pytest.raises(HTTPException) as excinfo:
            telegram_router.create_bot(
                payload=payload, current_user=None, db=session
            )
    finally:
        session.close()
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["error"] == "BOT_EXISTS"

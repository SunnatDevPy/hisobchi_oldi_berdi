"""Dispatcher middlewares."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot.auth import is_authorized
from database.crud import _STAFF_NAME_SEEN, remember_staff_name
from database.session import async_session_maker


logger = logging.getLogger("hisobot_bot.middleware")


class StaffNameMiddleware(BaseMiddleware):
    """Remember each staff member's Telegram name so reports can show who did what."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is not None and not user.is_bot and is_authorized(user.id):
            name = (user.full_name or "").strip()[:128]
            if name and _STAFF_NAME_SEEN.get(int(user.id)) != name:
                try:
                    async with async_session_maker() as db:
                        await remember_staff_name(db, user.id, name)
                except Exception:
                    logger.warning("Could not remember staff name for %s", user.id, exc_info=True)
        return await handler(event, data)

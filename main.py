"""Entry point for Hisobot Bot (Aiogram 3 + SQLAlchemy Async + Gemini Flash)."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import socket

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetUpdates
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, MenuButtonWebApp, WebAppInfo

from bot.auth import refresh_role_cache
from bot.handlers import get_main_router
from bot.keyboards import get_webapp_url
from bot.middlewares import StaffNameMiddleware
from bot.storage import DatabaseFSMStorage
from config import get_settings
from database.session import async_session_maker, init_db
from services.backup import backup_scheduler
from services.scheduler import daily_report_scheduler


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("hisobot_bot")


class IPv4AiohttpSession(AiohttpSession):
    """IPv4-only Telegram session with short keep-alive and a tight long-poll timeout.

    The VPS's network path to api.telegram.org drops a request roughly every 10 minutes (all bots
    on the host see it, so it is not this code). aiogram would wait session timeout + polling
    timeout (80 s) before retrying, leaving users' messages unanswered that long; a stuck
    getUpdates is now cut after polling timeout + 10 s."""

    GET_UPDATES_GRACE = 10

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._connector_init["family"] = socket.AF_INET
        self._connector_init["keepalive_timeout"] = 8
        self._connector_init["enable_cleanup_closed"] = True

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, GetUpdates):
            timeout = int(method.timeout or 0) + self.GET_UPDATES_GRACE
        return await super().make_request(bot, method, timeout=timeout)


WEBHOOK_PATH = "/tg/webhook"


async def _set_webhook_with_retry(bot: Bot, url: str, allowed_updates: list[str]) -> None:
    """Register the webhook; the outgoing call itself can hit the flaky network, so retry."""
    from api.deps import telegram_webhook_secret

    delay = 2.0
    for attempt in range(1, 8):
        try:
            await bot.set_webhook(
                url,
                ip_address=get_settings().TELEGRAM_WEBHOOK_IP.strip() or None,
                secret_token=telegram_webhook_secret(),
                allowed_updates=allowed_updates,
                drop_pending_updates=False,
                max_connections=20,
            )
            return
        except TelegramUnauthorizedError:
            raise
        except Exception as exc:
            if attempt == 7:
                raise
            logger.warning("set_webhook failed (%s), retry %d in %.0fs", exc, attempt, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def _webhook_watchdog(bot: Bot, url: str, allowed_updates: list[str]) -> None:
    """Every 5 min: re-register the webhook if it was removed/changed and log delivery errors."""
    last_logged_error = 0
    while True:
        await asyncio.sleep(300)
        try:
            info = await bot.get_webhook_info()
            want_ip = get_settings().TELEGRAM_WEBHOOK_IP.strip()
            if info.url != url or (want_ip and info.ip_address != want_ip):
                logger.warning(
                    "Webhook is %r (ip %s), re-registering %s (ip %s)",
                    info.url, info.ip_address, url, want_ip or "auto",
                )
                await _set_webhook_with_retry(bot, url, allowed_updates)
                continue
            err_ts = int(info.last_error_date.timestamp()) if info.last_error_date else 0
            if err_ts and err_ts != last_logged_error:
                last_logged_error = err_ts
                logger.warning(
                    "Telegram webhook delivery error: %s (pending updates: %s)",
                    info.last_error_message,
                    info.pending_update_count,
                )
        except Exception as exc:
            logger.warning("Webhook watchdog check failed: %s", exc)


async def _register_bot_commands(bot: Bot) -> None:
    """Register quick "/" commands in Telegram's private chat menu (T8)."""
    commands = [
        BotCommand(command="start", description="Bosh menyu"),
        BotCommand(command="cancel", description="Amalni bekor qilish"),
        BotCommand(command="nasiya", description="Postavshiklarga nasiya (qarz)"),
        BotCommand(command="sverka", description="Oylik postavshiklar sverkasi"),
        BotCommand(command="kassa_sverka", description="Oraliq va asosiy kassa sverkalari"),
        BotCommand(command="stats", description="Haftalik / oylik statistika"),
        BotCommand(command="hodimlar", description="Hodimlar hisoboti (kim nima qildi)"),
        BotCommand(command="audit", description="O'zgarishlar va AI sarfi"),
        BotCommand(command="roles", description="Foydalanuvchi rollari"),
        BotCommand(command="apk", description="Mobil ilova (APK) ulash"),
        BotCommand(command="backup", description="Hozir backup olish"),
    ]
    try:
        await bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
    except Exception:
        logger.debug("set_my_commands skipped")


async def _register_admin_webapp_menu(bot: Bot) -> None:
    """Attach the Telegram Mini App menu button exclusively for configured primary admins."""
    webapp_url = get_webapp_url()
    if not webapp_url:
        return
    for admin_id in get_settings().admin_id_list:
        try:
            await bot.set_chat_menu_button(
                chat_id=admin_id,
                menu_button=MenuButtonWebApp(
                    text="📱 Hisobchi",
                    web_app=WebAppInfo(url=webapp_url),
                ),
            )
        except Exception:
            logger.debug("set_chat_menu_button skipped for admin_id=%s", admin_id)


async def _run_api_server(host: str, port: int) -> None:
    """Run embedded FastAPI mobile API server inside the bot asyncio loop."""
    import uvicorn
    from api.app import create_api_app

    config = uvicorn.Config(
        create_api_app(),
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    logger.info("Starting Hisobchi Mobile REST API on %s:%s", host, port)
    await server.serve()


async def run_bot() -> None:
    """Initialize database, load role cache, register commands, and start polling."""
    settings = get_settings()
    if not settings.BOT_TOKEN or settings.BOT_TOKEN == "YOUR_TELEGRAM_BOT_TOKEN_HERE":
        raise RuntimeError(
            "BOT_TOKEN sozlanmagan! .env fayliga @BotFather dan olingan tokenni kiriting."
        )

    await init_db()
    async with async_session_maker() as db:
        await refresh_role_cache(db)
    logger.info("Database initialized successfully.")

    bot = Bot(
        token=settings.BOT_TOKEN,
        session=IPv4AiohttpSession(timeout=60),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=DatabaseFSMStorage(async_session_maker))
    staff_mw = StaffNameMiddleware()
    dp.message.outer_middleware(staff_mw)
    dp.callback_query.outer_middleware(staff_mw)
    dp.include_router(get_main_router())

    from api.deps import set_bot, set_dispatcher

    set_bot(bot)
    await _register_bot_commands(bot)
    await _register_admin_webapp_menu(bot)
    bg_tasks = [
        asyncio.create_task(backup_scheduler(bot)),
        asyncio.create_task(daily_report_scheduler(bot)),
    ]
    if settings.API_ENABLED:
        bg_tasks.append(asyncio.create_task(_run_api_server(settings.API_HOST, settings.API_PORT)))

    use_webhook = settings.TELEGRAM_MODE.strip().lower() == "webhook" and settings.API_ENABLED
    try:
        if use_webhook:
            url = settings.API_PUBLIC_URL.rstrip("/") + WEBHOOK_PATH
            allowed = dp.resolve_used_update_types()
            set_dispatcher(dp)
            await _set_webhook_with_retry(bot, url, allowed)
            logger.info("Webhook mode: Telegram pushes updates to %s", url)
            bg_tasks.append(asyncio.create_task(_webhook_watchdog(bot, url, allowed)))
            await asyncio.gather(*bg_tasks)
        else:
            logger.info("Starting Hisobot Bot polling...")
            await bot.delete_webhook(drop_pending_updates=True)
            await dp.start_polling(
                bot,
                polling_timeout=20,
                allowed_updates=dp.resolve_used_update_types(),
            )
    except TelegramUnauthorizedError:
        logger.error(
            "BOT_TOKEN yaroqsiz yoki @BotFather da bekor qilingan (401 Unauthorized)! "
            "Yangi token olgach .env ni yangilang. Mobil REST API ishlashda davom etadi."
        )
        set_bot(None)
        with suppress(Exception):
            await bot.session.close()
        if settings.API_ENABLED and bg_tasks:
            await asyncio.gather(*bg_tasks)
        else:
            raise
    finally:
        set_bot(None)
        set_dispatcher(None)
        with suppress(Exception):
            await bot.session.close()
        for task in bg_tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


if __name__ == "__main__":
    asyncio.run(run_bot())

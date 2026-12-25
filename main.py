import asyncio
import logging

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot_manager import bot_manager
from config import ADMIN_ID, BOT_TOKEN, PORT
from database import db
from handlers import admin, payments, user
from handlers.middlewares import AccessMiddleware
from telethon_manager import tg_manager
from vpn_manager import vpn_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def _start_health_server(port: int) -> web.AppRunner:
    """Lightweight HTTP server for Railway/Render health checks."""
    app = web.Application()

    async def handle_health(_request: web.Request) -> web.Response:
        return web.Response(text="OK", status=200)

    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("Health-check HTTP сервер запущен на порту %d", port)
    return runner


async def main() -> None:
    await db.init()
    db_mode = "PostgreSQL (облако)" if db.is_pg else "SQLite (локально)"
    logger.info("База данных инициализирована (%s).", db_mode)

    health_runner = await _start_health_server(PORT)

    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())

    dp.include_router(admin.router)
    dp.include_router(payments.router)
    dp.include_router(user.router)

    bot_manager.attach_dispatcher(dp)

    # Validate and register Main Bot in DB
    ok, tg_id, uname, err = await bot_manager.validate_token(BOT_TOKEN)
    if not ok:
        raise RuntimeError(f"Неверный BOT_TOKEN главного бота: {err}")

    main_row = await db.ensure_main_bot(BOT_TOKEN, tg_id, uname)
    await bot_manager.start_bot_from_row(main_row)
    await bot_manager.start_all_active_partners()

    async def _notify_admin(text: str) -> None:
        main_bot = bot_manager.get_running_bot(int(main_row["id"]))
        if main_bot:
            await main_bot.send_message(ADMIN_ID, text, parse_mode="HTML")

    vpn_manager.set_notifier(_notify_admin)

    logger.info("Мультибот-платформа запущена! Главный бот: @%s", uname)

    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        pass
    finally:
        await bot_manager.stop_all()
        await tg_manager.close_all_pending()
        await health_runner.cleanup()
        await db.close()
        logger.info("Все боты остановлены.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Остановка по сигналу пользователя.")

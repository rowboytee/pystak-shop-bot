import asyncio
import logging

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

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
    """Starts a lightweight HTTP server for Render/Koyeb health checks & UptimeRobot pings."""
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

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    async def _notify_admin(text: str) -> None:
        await bot.send_message(ADMIN_ID, text, parse_mode="HTML")

    vpn_manager.set_notifier(_notify_admin)

    dp = Dispatcher(storage=MemoryStorage())

    # Outer middleware for ban & force-subscribe checks
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())

    # Register routers (admin first so admin commands/buttons match cleanly)
    dp.include_router(admin.router)
    dp.include_router(payments.router)
    dp.include_router(user.router)

    me = await bot.get_me()
    logger.info("Бот запущен: @%s", me.username)

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await tg_manager.close_all_pending()
        await bot.session.close()
        await health_runner.cleanup()
        await db.close()
        logger.info("Бот остановлен.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Остановка по сигналу пользователя.")

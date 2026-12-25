import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Optional

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError, TelegramUnauthorizedError

from database import db

logger = logging.getLogger(__name__)


@dataclass
class BotInfo:
    db_id: int
    tg_bot_id: int
    name: str
    username: str
    owner_id: int
    partner_percent: float
    is_main: bool
    is_active: bool


@dataclass
class RunningBot:
    info: BotInfo
    bot: Bot
    task: asyncio.Task


class BotManager:
    def __init__(self) -> None:
        self._dp: Optional[Dispatcher] = None
        self._by_db_id: dict[int, RunningBot] = {}
        self._by_tg_id: dict[int, BotInfo] = {}

    def attach_dispatcher(self, dp: Dispatcher) -> None:
        self._dp = dp

    def get_info_by_tg_id(self, tg_bot_id: int) -> Optional[BotInfo]:
        return self._by_tg_id.get(tg_bot_id)

    def get_running_bot(self, db_id: int) -> Optional[Bot]:
        rb = self._by_db_id.get(db_id)
        return rb.bot if rb else None

    def update_cached_info(self, row: dict[str, Any]) -> None:
        info = self._row_to_info(row)
        rb = self._by_db_id.get(info.db_id)
        if rb:
            rb.info = info
        self._by_tg_id[info.tg_bot_id] = info

    @staticmethod
    def _row_to_info(row: dict[str, Any]) -> BotInfo:
        return BotInfo(
            db_id=int(row["id"]),
            tg_bot_id=int(row["tg_bot_id"]),
            name=str(row["name"]),
            username=str(row.get("username") or ""),
            owner_id=int(row["owner_id"]),
            partner_percent=float(row.get("partner_percent") or 100.0),
            is_main=bool(row.get("is_main")),
            is_active=bool(row.get("is_active")),
        )

    @staticmethod
    async def validate_token(token: str) -> tuple[bool, int, str, str]:
        """Validates a Telegram Bot token via getMe.
        Returns (ok, tg_bot_id, username, error_message)."""
        bot = Bot(token=token.strip(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        try:
            me = await bot.get_me()
            return True, int(me.id), str(me.username or ""), ""
        except TelegramUnauthorizedError:
            return False, 0, "", "Неверный токен бота (Unauthorized)."
        except Exception as e:
            return False, 0, "", f"Ошибка проверки токена: {e}"
        finally:
            try:
                await bot.session.close()
            except Exception:
                pass

    async def start_bot_from_row(self, row: dict[str, Any]) -> bool:
        if self._dp is None:
            raise RuntimeError("Dispatcher не привязан к BotManager")

        db_id = int(row["id"])
        if db_id in self._by_db_id:
            return True

        bot = Bot(
            token=str(row["token"]),
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        try:
            me = await bot.get_me()
            await bot.delete_webhook(drop_pending_updates=False)
        except Exception as e:
            logger.error("Не удалось запустить бота #%s (%s): %s", db_id, row["name"], e)
            try:
                await bot.session.close()
            except Exception:
                pass
            return False

        row = dict(row)
        row["tg_bot_id"] = int(me.id)
        row["username"] = str(me.username or "")
        info = self._row_to_info(row)

        task = asyncio.create_task(
            self._poll_loop(bot, info),
            name=f"poll_bot_{db_id}_{info.username}",
        )
        self._by_db_id[db_id] = RunningBot(info=info, bot=bot, task=task)
        self._by_tg_id[info.tg_bot_id] = info
        logger.info("Бот запущен: @%s (db_id=%d, main=%s)", info.username, db_id, info.is_main)
        return True

    async def _poll_loop(self, bot: Bot, info: BotInfo) -> None:
        assert self._dp is not None
        offset = 0
        allowed = self._dp.resolve_used_update_types()
        while True:
            try:
                updates = await bot.get_updates(
                    offset=offset,
                    timeout=30,
                    allowed_updates=allowed,
                )
                for upd in updates:
                    offset = upd.update_id + 1
                    asyncio.create_task(self._feed_safe(bot, upd))
            except asyncio.CancelledError:
                break
            except TelegramUnauthorizedError:
                logger.error("Токен бота @%s отозван — останавливаю polling.", info.username)
                break
            except TelegramConflictError:
                logger.warning("Конфликт polling у @%s — жду 5 сек...", info.username)
                await asyncio.sleep(5)
            except Exception as e:
                logger.warning("Ошибка polling у @%s: %s", info.username, e)
                await asyncio.sleep(3)

    async def _feed_safe(self, bot: Bot, update: Any) -> None:
        assert self._dp is not None
        try:
            await self._dp.feed_update(bot, update)
        except Exception as e:
            logger.exception("Ошибка обработки апдейта: %s", e)

    async def stop_bot(self, db_id: int) -> None:
        rb = self._by_db_id.pop(db_id, None)
        if not rb:
            return
        self._by_tg_id.pop(rb.info.tg_bot_id, None)
        rb.task.cancel()
        try:
            await rb.task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        try:
            await rb.bot.session.close()
        except Exception:
            pass
        logger.info("Бот остановлен: @%s (db_id=%d)", rb.info.username, db_id)

    async def start_all_active_partners(self) -> None:
        partners = await db.list_bots(only_partners=True, only_active=True)
        for row in partners:
            await self.start_bot_from_row(row)

    async def stop_all(self) -> None:
        for db_id in list(self._by_db_id.keys()):
            await self.stop_bot(db_id)


bot_manager = BotManager()

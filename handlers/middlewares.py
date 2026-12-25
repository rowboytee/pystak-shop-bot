from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot_manager import BotInfo, bot_manager
from config import ADMIN_ID
from database import db
from handlers.utils import check_user_subscription
from keyboards import force_subscribe_kb


class AccessMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        bot: Bot = data["bot"]
        bot_info: BotInfo | None = bot_manager.get_info_by_tg_id(bot.id)
        if bot_info is None:
            return None

        user = data.get("event_from_user")
        user_id = user.id if user else 0

        is_super_admin = (user_id == ADMIN_ID) and bot_info.is_main
        is_bot_admin = (user_id == bot_info.owner_id) or (user_id == ADMIN_ID)

        data["bot_info"] = bot_info
        data["is_super_admin"] = is_super_admin
        data["is_bot_admin"] = is_bot_admin

        if user is None or is_bot_admin:
            return await handler(event, data)

        # Ban check (scoped to this bot)
        if await db.is_user_banned(bot_info.db_id, user_id):
            reqs = await db.get_requisites(bot_info.db_id)
            sup = f" Поддержка: @{reqs['support_username'].lstrip('@')}" if reqs["support_username"] else ""
            text = f"🚫 Вы заблокированы.{sup}"
            if isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)
            return None

        # Allow check_subscription callback through so it can show alert/menu cleanly
        if isinstance(event, CallbackQuery) and event.data == "check_subscription":
            return await handler(event, data)

        # Force-subscribe check (channels attached to THIS bot by super-admin)
        if not await check_user_subscription(bot, bot_info.db_id, user_id):
            channels = await db.get_channels_for_bot(bot_info.db_id)
            if channels:
                text = "🔒 Для использования бота необходимо подписаться на наши каналы:"
                kb = force_subscribe_kb(channels)
                if isinstance(event, CallbackQuery):
                    await event.answer("Сначала подпишитесь на каналы!", show_alert=True)
                    if event.message:
                        await event.message.answer(text, reply_markup=kb)
                elif isinstance(event, Message):
                    await event.answer(text, reply_markup=kb)
                return None

        return await handler(event, data)

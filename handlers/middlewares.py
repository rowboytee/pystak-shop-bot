from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import ADMIN_ID, SUPPORT_USERNAME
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
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        user_id = user.id
        if user_id == ADMIN_ID:
            return await handler(event, data)

        # Ban check
        if await db.is_user_banned(user_id):
            text = f"🚫 Вы заблокированы. Поддержка: @{SUPPORT_USERNAME}"
            if isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)
            return None

        # Allow check_subscription callback through so it can show alert/menu cleanly
        if isinstance(event, CallbackQuery) and event.data == "check_subscription":
            return await handler(event, data)

        # Force-subscribe check
        bot = data["bot"]
        if not await check_user_subscription(bot, user_id):
            channels = await db.get_channels()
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

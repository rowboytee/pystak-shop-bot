import logging
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto

from database import db

logger = logging.getLogger(__name__)


async def check_user_subscription(bot: Bot, bot_db_id: int, user_id: int) -> bool:
    channels = await db.get_channels_for_bot(bot_db_id)
    if not channels:
        return True
    for ch in channels:
        try:
            member = await bot.get_chat_member(ch["channel_id"], user_id)
            if member.status in ("left", "kicked"):
                return False
        except Exception as e:
            logger.warning("Не удалось проверить подписку на %s: %s", ch["channel_id"], e)
            return False
    return True


async def smart_edit(
    call: CallbackQuery,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    photo: Optional[str] = None,
) -> None:
    msg = call.message
    if msg is None:
        return

    has_photo = bool(msg.photo)

    try:
        if photo:
            if has_photo:
                try:
                    await msg.edit_media(
                        media=InputMediaPhoto(media=photo, caption=text, parse_mode="HTML"),
                        reply_markup=reply_markup,
                    )
                    return
                except TelegramBadRequest as e:
                    if "message is not modified" in str(e).lower():
                        return
            try:
                await msg.delete()
            except Exception:
                pass
            await msg.answer_photo(
                photo=photo, caption=text, reply_markup=reply_markup, parse_mode="HTML"
            )
        else:
            if has_photo:
                try:
                    await msg.delete()
                except Exception:
                    pass
                await msg.answer(text=text, reply_markup=reply_markup, parse_mode="HTML")
            else:
                try:
                    await msg.edit_text(
                        text=text, reply_markup=reply_markup, parse_mode="HTML"
                    )
                except TelegramBadRequest as e:
                    if "message is not modified" in str(e).lower():
                        return
                    try:
                        await msg.delete()
                    except Exception:
                        pass
                    await msg.answer(text=text, reply_markup=reply_markup, parse_mode="HTML")
    except Exception as e:
        logger.warning("Ошибка smart_edit: %s", e)
        try:
            await msg.answer(text=text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception:
            pass

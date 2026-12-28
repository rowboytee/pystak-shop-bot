import logging

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot_manager import BotInfo
from config import MIN_DEPOSIT
from database import db
from handlers.utils import smart_edit
from keyboards import (
    admin_deposit_review_kb,
    back_to_main_kb,
    confirm_paid_kb,
    deposit_amounts_kb,
    payment_methods_kb,
    user_cancel_kb,
)

logger = logging.getLogger(__name__)
router = Router(name="payments")


class DepositStates(StatesGroup):
    waiting_amount = State()
    waiting_receipt = State()


@router.callback_query(F.data == "deposit", StateFilter("*"))
async def cb_deposit(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    dep_photo = await db.get_bot_setting(bot_info.db_id, "photo_deposit", "")
    text = (
        f"💰 <b>Пополнение баланса</b>\n\n"
        f"Минимальная сумма: <b>{MIN_DEPOSIT:g} ₽</b>\n"
        f"Выберите сумму пополнения:"
    )
    await smart_edit(call, text, deposit_amounts_kb(MIN_DEPOSIT), photo=dep_photo or None)


@router.callback_query(F.data.startswith("dep_amt:"), StateFilter("*"))
async def cb_deposit_amount(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    val = call.data.split(":")[1]
    if val == "custom":
        await call.answer()
        await state.set_state(DepositStates.waiting_amount)
        await smart_edit(
            call,
            f"📝 Введите сумму пополнения в рублях (от <b>{MIN_DEPOSIT:g} ₽</b>):",
            user_cancel_kb("deposit"),
        )
        return

    amount = float(val)
    if amount < MIN_DEPOSIT:
        await call.answer(f"Минимальная сумма: {MIN_DEPOSIT:g} ₽", show_alert=True)
        return

    await call.answer()
    await state.set_state(None)
    await state.update_data(amount=amount)
    reqs = await db.get_requisites(bot_info.db_id)
    has_crypto = bool(reqs["crypto_wallet"])
    await smart_edit(
        call,
        f"💳 <b>Пополнение баланса</b>\n\n"
        f"💰 Сумма: <b>{amount:g} ₽</b>\n\n"
        f"Выберите способ оплаты:",
        payment_methods_kb(has_crypto),
    )


@router.message(DepositStates.waiting_amount)
async def msg_custom_amount(message: Message, state: FSMContext, bot_info: BotInfo) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        amount = round(float(raw), 2)
    except ValueError:
        await message.answer(
            "❌ Введите корректное число (например, 150):",
            reply_markup=user_cancel_kb("deposit"),
        )
        return

    if amount < MIN_DEPOSIT:
        await message.answer(
            f"❌ Минимальная сумма пополнения — {MIN_DEPOSIT:g} ₽. Введите снова:",
            reply_markup=user_cancel_kb("deposit"),
        )
        return

    await state.set_state(None)
    await state.update_data(amount=amount)
    reqs = await db.get_requisites(bot_info.db_id)
    has_crypto = bool(reqs["crypto_wallet"])
    await message.answer(
        f"💳 <b>Пополнение баланса</b>\n\n"
        f"💰 Сумма: <b>{amount:g} ₽</b>\n\n"
        f"Выберите способ оплаты:",
        reply_markup=payment_methods_kb(has_crypto),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("pay_method:"), StateFilter("*"))
async def cb_pay_method(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    method = call.data.split(":")[1]
    data = await state.get_data()
    amount = data.get("amount")
    if not amount:
        await call.answer("❌ Сначала выберите сумму пополнения.", show_alert=True)
        await cb_deposit(call, state, bot_info)
        return

    await call.answer()
    await state.update_data(method=method)
    reqs = await db.get_requisites(bot_info.db_id)

    if method == "sbp":
        text = (
            f"🏦 <b>Оплата по СБП</b>\n\n"
            f"💰 Сумма к переводу: <b>{amount:g} ₽</b>\n\n"
            f"<b>Реквизиты для перевода:</b>\n"
            f"🏦 Банк: <b>{reqs['sbp_bank']}</b>\n"
            f"📞 Номер: <code>{reqs['sbp_phone']}</code>\n"
            f"👤 Получатель: <b>{reqs['sbp_receiver']}</b>\n\n"
            f"<b>Инструкция:</b>\n"
            f"1. Переведите ровно <b>{amount:g} ₽</b> по СБП на указанный номер.\n"
            f"2. Сделайте скриншот чека об оплате.\n"
            f"3. Нажмите кнопку ниже и отправьте скриншот."
        )
    else:
        coin = "TON" if method == "ton" else "USDT"
        text = (
            f"💎 <b>Оплата криптовалютой ({coin})</b>\n\n"
            f"💰 Сумма: <b>{amount:g} ₽</b> (в эквиваленте {coin})\n\n"
            f"<b>Кошелёк:</b>\n"
            f"<code>{reqs['crypto_wallet']}</code>\n\n"
            f"После перевода нажмите кнопку ниже и отправьте скриншот транзакции."
        )

    await smart_edit(call, text, confirm_paid_kb())


@router.callback_query(F.data == "dep_send_receipt", StateFilter("*"))
async def cb_send_receipt(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    amount = data.get("amount")
    if not amount:
        await call.answer("❌ Сессия оплаты устарела. Начните заново.", show_alert=True)
        return

    await call.answer()
    await state.set_state(DepositStates.waiting_receipt)
    await smart_edit(
        call,
        f"📸 <b>Отправьте скриншот чека об оплате {amount:g} ₽</b>\n\n"
        f"Пришлите фото или файл чека прямо в этот чат:",
        user_cancel_kb("deposit"),
    )


@router.message(DepositStates.waiting_receipt)
async def msg_receipt_photo(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo
) -> None:
    file_id = None
    is_photo = False
    if message.photo:
        file_id = message.photo[-1].file_id
        is_photo = True
    elif message.document:
        mime = (message.document.mime_type or "").lower()
        fname = (message.document.file_name or "").lower()
        if (
            mime.startswith("image/")
            or mime == "application/pdf"
            or fname.endswith((".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".pdf"))
        ):
            file_id = message.document.file_id

    if not file_id:
        await message.answer(
            "❌ Пожалуйста, отправьте именно изображение (скриншот или PDF чека), либо нажмите «Отмена»:",
            reply_markup=user_cancel_kb("deposit"),
        )
        return

    data = await state.get_data()
    amount = float(data.get("amount", 0))
    method = str(data.get("method", "sbp")).upper()
    await state.clear()

    if amount < MIN_DEPOSIT:
        await message.answer(
            "❌ Сумма не найдена. Начните пополнение заново.", reply_markup=back_to_main_kb()
        )
        return

    uid = message.from_user.id  # type: ignore[union-attr]
    try:
        await db.get_or_create_user(bot_info.db_id, uid, message.from_user.username)  # type: ignore[union-attr]
        dep_id = await db.create_deposit(bot_info.db_id, uid, amount, method)
    except Exception as e:
        logger.exception("Ошибка создания депозита: %s", e)
        await message.answer(
            "❌ Произошла техническая ошибка при создании заявки. Попробуйте ещё раз.",
            reply_markup=back_to_main_kb(),
        )
        return

    uname = (
        f"@{message.from_user.username}"
        if message.from_user and message.from_user.username
        else f"ID {uid}"
    )
    admin_caption = (
        f"💳 <b>Заявка на пополнение #{dep_id}</b>\n\n"
        f"👤 Пользователь: {uname}\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"🏦 Способ: <b>{method}</b>\n"
        f"💰 Сумма: <b>{amount:g} ₽</b>\n\n"
        f"<i>Проверьте поступление и выберите действие:</i>"
    )

    target_admin_id = bot_info.owner_id
    try:
        if is_photo:
            await bot.send_photo(
                target_admin_id,
                photo=file_id,
                caption=admin_caption,
                reply_markup=admin_deposit_review_kb(dep_id),
                parse_mode="HTML",
            )
        else:
            await bot.send_document(
                target_admin_id,
                document=file_id,
                caption=admin_caption,
                reply_markup=admin_deposit_review_kb(dep_id),
                parse_mode="HTML",
            )
    except Exception as e:
        logger.exception("Не удалось отправить чек админу %s: %s", target_admin_id, e)
        await message.answer(
            f"❌ Не удалось доставить чек администратору (админ ещё не запустил бота). Попробуйте позже.",
            reply_markup=back_to_main_kb(),
        )
        return

    await message.answer(
        f"✅ <b>Заявка #{dep_id} на {amount:g} ₽ отправлена администратору!</b>\n\n"
        f"Как только перевод будет проверен, баланс пополнится автоматически и вам придёт уведомление.",
        reply_markup=back_to_main_kb(),
        parse_mode="HTML",
    )

import logging
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot_manager import BotInfo
from config import REFERRAL_BONUS
from database import db
from handlers.utils import check_user_subscription, smart_edit
from keyboards import (
    ADMIN_MENU_BUTTON_TEXTS,
    admin_reply_kb,
    back_to_main_kb,
    country_buy_kb,
    insufficient_balance_kb,
    main_menu_kb,
    my_orders_kb,
    order_actions_kb,
    order_code_kb,
    order_logout_confirm_kb,
    profile_kb,
    review_prompt_kb,
    shop_countries_kb,
    welcome_kb,
)
from telethon_manager import (
    is_account_recently_checked,
    materialize_account_files,
    safe_delete_session_files,
    tg_manager,
)

logger = logging.getLogger(__name__)

# nav_router подключается ПЕРВЫМ в Dispatcher, чтобы /start и /cancel
# гарантированно сбрасывали любое зависшее состояние (FSM / вход по коду)!
nav_router = Router(name="navigation")
router = Router(name="user")


async def _main_menu_markup(bot_info: BotInfo):
    reqs = await db.get_requisites(bot_info.db_id)
    return main_menu_kb(
        support_username=reqs["support_username"],
        reviews_url=reqs["reviews_url"],
        is_main=bot_info.is_main,
    )


@nav_router.message(CommandStart(), StateFilter("*"))
async def cmd_start(
    message: Message,
    state: FSMContext,
    bot: Bot,
    bot_info: BotInfo,
    is_super_admin: bool,
    is_bot_admin: bool,
) -> None:
    await state.clear()
    user = message.from_user
    if not user:
        return
    if is_bot_admin:
        await tg_manager.cancel_login(user.id)

    referrer_id = None
    parts = (message.text or "").split()
    if len(parts) >= 2 and parts[1].isdigit():
        referrer_id = int(parts[1])

    is_new, ref_linked = await db.register_user(
        bot_info.db_id, user.id, user.username, referrer_id
    )
    if is_new and ref_linked and referrer_id:
        try:
            display = f"@{user.username}" if user.username else f"ID: {user.id}"
            await bot.send_message(referrer_id, f"👤 У вас новый реферал: {display}")
        except Exception:
            pass

    caption = (
        "👋 <b>Добро пожаловать в магазин Telegram-аккаунтов!</b>\n\n"
        "• Быстрая выдача после оплаты\n"
        "• Вход по коду прямо через бота или файлом <code>.session</code>\n"
        "• Кнопка полного выхода бота с аккаунта после входа\n\n"
        "Нажмите кнопку ниже, чтобы продолжить ⬇️"
    )
    welcome_photo = await db.get_bot_setting(bot_info.db_id, "photo_welcome", "")
    if welcome_photo:
        try:
            await message.answer_photo(
                welcome_photo, caption=caption, reply_markup=welcome_kb(), parse_mode="HTML"
            )
        except Exception:
            await message.answer(caption, reply_markup=welcome_kb(), parse_mode="HTML")
    else:
        await message.answer(caption, reply_markup=welcome_kb(), parse_mode="HTML")

    if is_bot_admin:
        await message.answer(
            "⚙️ Панель администратора активна:",
            reply_markup=admin_reply_kb(is_super_admin=is_super_admin),
        )


@nav_router.message(Command("cancel"), StateFilter("*"))
@nav_router.message(
    F.text.func(lambda t: isinstance(t, str) and t.strip().lower() in {"отмена", "❌ отмена"}),
    StateFilter("*"),
)
async def cmd_cancel_any(
    message: Message,
    state: FSMContext,
    bot_info: BotInfo,
    is_bot_admin: bool,
    is_super_admin: bool,
) -> None:
    await state.clear()
    if message.from_user and is_bot_admin:
        await tg_manager.cancel_login(message.from_user.id)

    if is_bot_admin:
        await message.answer(
            "❌ Действие отменено.",
            reply_markup=admin_reply_kb(is_super_admin=is_super_admin),
        )
    else:
        await message.answer(
            "❌ Действие отменено.\n\n<b>📱 Главное меню:</b>",
            reply_markup=await _main_menu_markup(bot_info),
            parse_mode="HTML",
        )


@nav_router.callback_query(F.data == "main_menu", StateFilter("*"))
async def cb_main_menu(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await tg_manager.cancel_login(call.from_user.id)
    await call.answer()
    menu_photo = await db.get_bot_setting(bot_info.db_id, "photo_menu", "")
    await smart_edit(
        call,
        "<b>📱 Главное меню</b>\n\nВыберите действие:",
        await _main_menu_markup(bot_info),
        photo=menu_photo or None,
    )


@router.callback_query(F.data == "check_subscription", StateFilter("*"))
async def cb_check_subscription(call: CallbackQuery, bot: Bot, bot_info: BotInfo) -> None:
    if await check_user_subscription(bot, bot_info.db_id, call.from_user.id):
        await call.answer("✅ Подписка подтверждена!")
        menu_photo = await db.get_bot_setting(bot_info.db_id, "photo_menu", "")
        await smart_edit(
            call,
            "<b>📱 Главное меню</b>\n\nВыберите действие:",
            await _main_menu_markup(bot_info),
            photo=menu_photo or None,
        )
    else:
        await call.answer("❌ Вы подписались не на все каналы!", show_alert=True)


@router.callback_query(F.data == "profile", StateFilter("*"))
async def cb_profile(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    uid = call.from_user.id
    u = await db.get_or_create_user(bot_info.db_id, uid, call.from_user.username)
    refs_cnt = await db.get_referrals_count(bot_info.db_id, uid)
    ref_link = f"https://t.me/{bot_info.username}?start={uid}"
    username = f"@{call.from_user.username}" if call.from_user.username else "Не указан"

    text = (
        f"👤 <b>Мой профиль</b>\n\n"
        f"🆔 <b>ID:</b> <code>{uid}</code>\n"
        f"👤 <b>Юзернейм:</b> {username}\n\n"
        f"💰 <b>Баланс:</b> <b>{u['balance']:g} ₽</b>\n"
        f"🛒 <b>Куплено аккаунтов:</b> {u['bought_count']}\n"
        f"👥 <b>Рефералов:</b> {refs_cnt}\n"
        f"💸 <b>Заработано с рефералов:</b> {u['referral_balance']:g} ₽\n\n"
        f"<b>Ваша реферальная ссылка 🔗</b>\n"
        f"<code>{ref_link}</code>\n\n"
        f"Приглашайте друзей и получайте <b>{REFERRAL_BONUS:g} ₽</b> за их пополнения!"
    )
    prof_photo = await db.get_bot_setting(bot_info.db_id, "photo_profile", "")
    await smart_edit(call, text, profile_kb(), photo=prof_photo or None)


# ---------------- SHOP & PURCHASE ----------------


@router.callback_query(F.data == "shop", StateFilter("*"))
async def cb_shop(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    shop_photo = await db.get_bot_setting(bot_info.db_id, "photo_shop", "")
    countries = await db.list_countries(bot_info.db_id, only_in_stock=False)
    if not countries:
        await smart_edit(
            call,
            "😔 <b>Каталог стран пока пуст.</b>\n\n"
            "Загляните чуть позже — мы скоро добавим товары!",
            back_to_main_kb(),
            photo=shop_photo or None,
        )
        return

    await smart_edit(
        call,
        "🛒 <b>Выберите страну:</b>",
        shop_countries_kb(countries),
        photo=shop_photo or None,
    )


@router.callback_query(F.data.startswith("country:"), StateFilter("*"))
async def cb_country_detail(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    country_id = int(call.data.split(":")[1])
    country = await db.get_country(bot_info.db_id, country_id)
    if not country:
        await call.answer("❌ Страна не найдена.", show_alert=True)
        return
    if int(country["stock"]) <= 0:
        await call.answer(
            f"😔 {country['flag']} {country['name']} — сейчас нет в наличии. Загляните позже!",
            show_alert=True,
        )
        return

    await call.answer()
    u = await db.get_or_create_user(bot_info.db_id, call.from_user.id, call.from_user.username)
    text = (
        f"{country['flag']} <b>{country['name']}</b>\n\n"
        f"💰 <b>Цена:</b> {country['price']:g} ₽\n"
        f"📦 <b>В наличии:</b> {country['stock']} шт.\n"
        f"💳 <b>Ваш баланс:</b> {u['balance']:g} ₽\n\n"
        f"После покупки вы получите номер, 2FA-пароль (если есть), сможете получить код входа прямо в боте, скачать <code>.session</code> и удалить бота с аккаунта."
    )
    await smart_edit(call, text, country_buy_kb(country_id, country["price"]))


@router.callback_query(F.data.startswith("buy:"), StateFilter("*"))
async def cb_buy_account(call: CallbackQuery, state: FSMContext, bot: Bot, bot_info: BotInfo) -> None:
    await state.clear()
    country_id = int(call.data.split(":")[1])
    uid = call.from_user.id
    bid = bot_info.db_id

    country = await db.get_country(bid, country_id)
    if not country or country["stock"] <= 0:
        await call.answer("❌ Аккаунты этой страны закончились!", show_alert=True)
        return

    price = float(country["price"])

    # 1. Atomically deduct balance BEFORE reserving/checking accounts
    deducted = await db.deduct_balance_atomic(bid, uid, price)
    if not deducted:
        u = await db.get_or_create_user(bid, uid, call.from_user.username)
        await call.answer("❌ Недостаточно средств на балансе!", show_alert=True)
        await smart_edit(
            call,
            f"❌ <b>Недостаточно средств</b>\n\n"
            f"Требуется: <b>{price:g} ₽</b>\n"
            f"Ваш баланс: <b>{u['balance']:g} ₽</b>",
            insufficient_balance_kb(),
        )
        return

    await call.answer("⏳ Выдаю аккаунт...")
    await smart_edit(
        call,
        "🔄 <b>Подготавливаем аккаунт к выдаче...</b>\nПожалуйста, подождите пару секунд.",
        None,
    )

    current_reserved_id: int | None = None
    try:
        chosen = None
        dead_count = 0
        while True:
            acc = await db.reserve_next_account(bid, country_id)
            if not acc:
                break
            current_reserved_id = int(acc["id"])

            # Если аккаунт уже проверялся/добавлялся в последние 30 минут — НЕ дёргаем лишний раз сессию!
            if is_account_recently_checked(acc, max_age_minutes=30):
                chosen = acc
                current_reserved_id = None
                break

            sess_path, json_path = materialize_account_files(acc)
            is_valid, live_phone, err, is_dead = await tg_manager.validate_session(
                sess_path, json_path, account_id=acc["id"]
            )
            if is_valid:
                if live_phone and live_phone != "Не указан":
                    acc["phone"] = live_phone
                chosen = acc
                current_reserved_id = None
                break
            elif is_dead:
                dead_count += 1
                await db.set_account_status(acc["id"], "invalid")
                safe_delete_session_files(sess_path, json_path)
                current_reserved_id = None
                logger.warning("Невалидный акк #%s (%s) пропущен: %s", acc["id"], acc["phone"], err)
            else:
                await db.set_account_status(acc["id"], "available")
                current_reserved_id = None
                logger.warning("Временная ошибка сети при проверке #%s: %s", acc["id"], err)
                break

        if dead_count > 0:
            try:
                await bot.send_message(
                    bot_info.owner_id,
                    f"⚠️ При покупке в категории {country['flag']} {country['name']} "
                    f"отсеяно невалидных сессий: {dead_count} шт.",
                )
            except Exception:
                pass

        if not chosen:
            await db.add_balance(bid, uid, price)
            await smart_edit(
                call,
                "😔 <b>К сожалению, доступные аккаунты этой страны закончились (или временно недоступны).</b>\n\n"
                f"Средства (<b>{price:g} ₽</b>) полностью возвращены на ваш баланс.",
                back_to_main_kb(),
            )
            return

        await db.mark_account_sold(bid, chosen["id"], uid, price)
    except Exception as e:
        logger.exception("Критическая ошибка при покупке аккаунта: %s", e)
        if current_reserved_id is not None:
            try:
                await db.set_account_status(current_reserved_id, "available")
            except Exception:
                pass
        await db.add_balance(bid, uid, price)
        await smart_edit(
            call,
            f"❌ <b>Произошла ошибка при выдаче аккаунта.</b>\n\n"
            f"Средства (<b>{price:g} ₽</b>) автоматически возвращены на ваш баланс.",
            back_to_main_kb(),
        )
        return

    twofa_line = (
        f"🔐 <b>Облачный пароль (2FA):</b> <code>{chosen['twofa_password']}</code>\n"
        if chosen.get("twofa_password")
        else "🔐 <b>Облачный пароль (2FA):</b> не установлен\n"
    )
    twofa_step = (
        f"5️⃣ Если попросит облачный пароль (2FA) — введите: <code>{chosen['twofa_password']}</code>\n"
        if chosen.get("twofa_password")
        else ""
    )
    last_step_num = "6️⃣" if chosen.get("twofa_password") else "5️⃣"
    success_text = (
        f"✅ <b>Покупка успешно завершена!</b>\n\n"
        f"🌍 <b>Страна:</b> {country['flag']} {country['name']}\n"
        f"📱 <b>Номер для входа:</b> <code>{chosen['phone']}</code>  <i>(нажмите, чтобы скопировать)</i>\n"
        f"{twofa_line}\n"
        f"<b>📖 Как войти в аккаунт (читайте внимательно!):</b>\n"
        f"1️⃣ Откройте Telegram у себя (телефон или ПК) → «Добавить аккаунт».\n"
        f"2️⃣ Введите номер <code>{chosen['phone']}</code> и нажмите «Далее».\n"
        f"3️⃣ <b>Код придёт НЕ в СМС, а прямо СЮДА, в этого бота!</b>\n"
        f"4️⃣ Подождите 5–10 секунд и нажмите кнопку <b>«📩 Получить код входа»</b> ниже — бот выдаст вам 5-значный код.\n"
        f"{twofa_step}"
        f"{last_step_num} Как только зайдёте в аккаунт — нажмите <b>«🚪 Удалить бота с аккаунта»</b>."
    )
    await smart_edit(call, success_text, order_actions_kb(chosen["id"], session_closed=False))

    reqs = await db.get_requisites(bid)
    if reqs["reviews_url"] and call.message:
        try:
            await call.message.answer(
                f"💬 <b>Понравилась покупка?</b>\n\n"
                f"Оставьте короткий отзыв в комментариях под постом и укажите юзернейм бота: "
                f"<code>@{bot_info.username}</code> — это очень поможет магазину!",
                reply_markup=review_prompt_kb(reqs["reviews_url"]),
                parse_mode="HTML",
            )
        except Exception:
            pass

    try:
        uname = f"@{call.from_user.username}" if call.from_user.username else f"ID {uid}"
        await bot.send_message(
            bot_info.owner_id,
            f"🛒 <b>Новая покупка!</b>\n\n"
            f"👤 Покупатель: {uname} (<code>{uid}</code>)\n"
            f"🌍 Страна: {country['flag']} {country['name']}\n"
            f"📱 Номер: <code>{chosen['phone']}</code>\n"
            f"💰 Сумма: <b>{price:g} ₽</b>",
            parse_mode="HTML",
        )
    except Exception:
        pass


# ---------------- ORDERS: CODES, SESSION DOWNLOAD, LOGOUT ----------------


@router.callback_query(F.data == "my_orders", StateFilter("*"))
async def cb_my_orders(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    orders_photo = await db.get_bot_setting(bot_info.db_id, "photo_orders", "")
    orders = await db.get_user_orders(bot_info.db_id, call.from_user.id, limit=10)
    if not orders:
        await smart_edit(
            call,
            "📦 <b>Мои покупки</b>\n\nУ вас пока нет покупок.",
            back_to_main_kb(),
            photo=orders_photo or None,
        )
        return

    await smart_edit(
        call,
        "📦 <b>Мои покупки</b> (последние 10)\n\n"
        "🟢 — сессия бота активна (можно получить код)\n"
        "🔒 — бот вышел с аккаунта\n\n"
        "Выберите заказ:",
        my_orders_kb(orders),
        photo=orders_photo or None,
    )


@router.callback_query(F.data.startswith("order_view:"), StateFilter("*"))
async def cb_order_view(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return

    twofa = acc["twofa_password"] or "не установлен"
    status_str = (
        "🔒 Бот вышел с аккаунта и удалил сессию"
        if acc["session_closed"]
        else "🟢 Сессия активна (можно получить код)"
    )
    how_to = (
        ""
        if acc["session_closed"]
        else (
            "\n\n<b>Как войти:</b> введите номер в Telegram (код придёт <b>сюда в бота</b>, НЕ в СМС!), "
            "подождите 5–10 сек. и нажмите <b>«📩 Получить код входа»</b>."
        )
    )
    text = (
        f"📦 <b>Заказ #{acc['id']}</b>\n\n"
        f"🌍 <b>Страна:</b> {acc['country_flag']} {acc['country_name']}\n"
        f"📱 <b>Номер:</b> <code>{acc['phone']}</code>\n"
        f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>\n"
        f"💰 <b>Цена:</b> {acc['sold_price']:g} ₽\n"
        f"📅 <b>Дата:</b> {acc['sold_at']}\n"
        f"📡 <b>Статус сессии:</b> {status_str}{how_to}"
    )
    await smart_edit(call, text, order_actions_kb(acc_id, bool(acc["session_closed"])))


@router.callback_query(F.data.startswith("order_code:"), StateFilter("*"))
async def cb_order_code(call: CallbackQuery, bot_info: BotInfo) -> None:
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return
    if acc["session_closed"]:
        await call.answer("🔒 Бот уже вышел с этого аккаунта.", show_alert=True)
        return

    await call.answer("🔍 Ищу последний код в Telegram...")
    sess_path, json_path = materialize_account_files(acc)
    ok, latest, err = await tg_manager.get_latest_login_code(
        sess_path, json_path, max_age_seconds=86400, account_id=acc_id
    )
    twofa = acc["twofa_password"] or "не установлен"

    if not ok:
        await smart_edit(
            call,
            f"❌ <b>Не удалось получить код</b>\n\nПричина: {err}",
            order_actions_kb(acc_id, False),
        )
        return

    if latest:
        text = (
            f"✅ <b>Последний код входа в Telegram</b>\n\n"
            f"🔑 <b>Код:</b> <code>{latest['code']}</code>  <i>(нажмите, чтобы скопировать)</i>\n"
            f"🕒 <b>Пришёл:</b> {latest['age_text']}\n\n"
            f"📱 <b>Номер:</b> <code>{acc['phone']}</code>\n"
            f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>\n\n"
            f"<i>Если этот код старый — введите номер в Telegram заново, подождите 5–10 сек. и нажмите «🔄 Обновить код».</i>"
        )
    else:
        text = (
            f"📭 <b>Актуального кода пока нет</b>\n\n"
            f"<i>(Если код приходил больше суток назад — он уже устарел и не показывается.)</i>\n\n"
            f"<b>Как получить код:</b>\n"
            f"1️⃣ Откройте Telegram и введите номер <code>{acc['phone']}</code>.\n"
            f"2️⃣ Нажмите «Далее» — код придёт <b>НЕ в СМС, а сюда в бота!</b>\n"
            f"3️⃣ Подождите 5–10 секунд и нажмите <b>«🔄 Обновить код»</b> ниже.\n\n"
            f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>"
        )
    await smart_edit(call, text, order_code_kb(acc_id))


@router.callback_query(F.data.startswith("order_session:"), StateFilter("*"))
async def cb_order_session(call: CallbackQuery, bot_info: BotInfo) -> None:
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return
    if acc["session_closed"]:
        await call.answer("🔒 Сессия уже удалена после выхода бота.", show_alert=True)
        return

    sess_path, json_path = materialize_account_files(acc)
    session_file = Path(sess_path) if sess_path else None
    if not session_file or not session_file.exists():
        await call.answer("❌ Файл сессии не найден.", show_alert=True)
        return

    await call.answer("📦 Отправляю файл сессии...")
    safe_name = acc["phone"].replace("+", "")
    if call.message:
        await call.message.answer_document(
            FSInputFile(session_file, filename=f"{safe_name}.session"),
            caption=(
                f"📦 <b>Файл сессии (Telethon)</b>\n"
                f"📱 Номер: <code>{acc['phone']}</code>\n\n"
                f"⚠️ <i>Если вы скачали .session для использования, НЕ нажимайте «Удалить бота с аккаунта» — это разлогинит эту сессию!</i>"
            ),
            parse_mode="HTML",
        )
        json_file = Path(json_path) if json_path else None
        if json_file and json_file.exists():
            await call.message.answer_document(
                FSInputFile(json_file, filename=f"{safe_name}.json"),
                caption="📄 Файл параметров (.json)",
            )


@router.callback_query(F.data.startswith("order_logout_ask:"), StateFilter("*"))
async def cb_order_logout_ask(call: CallbackQuery, bot_info: BotInfo) -> None:
    await call.answer()
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return
    if acc["session_closed"]:
        await call.answer("🔒 Бот уже вышел с этого аккаунта.", show_alert=True)
        return

    text = (
        f"⚠️ <b>Подтверждение выхода бота</b>\n\n"
        f"Аккаунт: <code>{acc['phone']}</code>\n\n"
        f"После подтверждения бот <b>выйдет из аккаунта (завершит свою сессию)</b> и безвозвратно удалит файл <code>.session</code>.\n"
        f"Вы больше не сможете получать коды входа через бота.\n\n"
        f"<b>Убедитесь, что вы уже вошли в аккаунт на своём устройстве!</b>"
    )
    await smart_edit(call, text, order_logout_confirm_kb(acc_id))


@router.callback_query(F.data.startswith("order_logout_confirm:"), StateFilter("*"))
async def cb_order_logout_confirm(call: CallbackQuery, bot_info: BotInfo) -> None:
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return
    if acc["session_closed"]:
        await call.answer("🔒 Бот уже вышел с этого аккаунта.", show_alert=True)
        return

    await call.answer("⏳ Выхожу с аккаунта...")
    sess_path, json_path = materialize_account_files(acc)
    ok, err = await tg_manager.logout_and_delete(sess_path, json_path)
    await db.mark_session_closed(acc_id)

    note = "" if ok else f"\n<i>Примечание: {err} (файл сессии всё равно удалён)</i>"
    text = (
        f"✅ <b>Бот успешно вышел с аккаунта!</b>\n\n"
        f"📱 Номер: <code>{acc['phone']}</code>\n"
        f"🗑 Сессия завершена и удалена с сервера.{note}"
    )
    await smart_edit(call, text, order_actions_kb(acc_id, session_closed=True))


# Fallback для обычных сообщений пользователей вне состояний
@router.message(
    F.text.func(lambda t: isinstance(t, str) and t not in ADMIN_MENU_BUTTON_TEXTS)
)
async def msg_fallback_user(
    message: Message, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if is_bot_admin:
        return
    await message.answer(
        "Используйте меню ниже для навигации ⬇️",
        reply_markup=await _main_menu_markup(bot_info),
    )

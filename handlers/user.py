import logging
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot_manager import BotInfo
from config import REFERRAL_BONUS
from database import db
from handlers.utils import check_user_subscription, smart_edit
from keyboards import (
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
    materialize_account_files,
    safe_delete_session_files,
    tg_manager,
)

logger = logging.getLogger(__name__)
router = Router(name="user")


async def _main_menu_markup(bot_info: BotInfo):
    reqs = await db.get_requisites(bot_info.db_id)
    return main_menu_kb(
        support_username=reqs["support_username"],
        reviews_url=reqs["reviews_url"],
        is_main=bot_info.is_main,
    )


@router.message(CommandStart())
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


@router.callback_query(F.data == "check_subscription")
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


@router.callback_query(F.data == "main_menu")
async def cb_main_menu(call: CallbackQuery, state: FSMContext, bot_info: BotInfo) -> None:
    await state.clear()
    await call.answer()
    menu_photo = await db.get_bot_setting(bot_info.db_id, "photo_menu", "")
    await smart_edit(
        call,
        "<b>📱 Главное меню</b>\n\nВыберите действие:",
        await _main_menu_markup(bot_info),
        photo=menu_photo or None,
    )


@router.callback_query(F.data == "profile")
async def cb_profile(call: CallbackQuery, bot_info: BotInfo) -> None:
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


@router.callback_query(F.data == "shop")
async def cb_shop(call: CallbackQuery, bot_info: BotInfo) -> None:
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


@router.callback_query(F.data.startswith("country:"))
async def cb_country_detail(call: CallbackQuery, bot_info: BotInfo) -> None:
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


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy_account(call: CallbackQuery, bot: Bot, bot_info: BotInfo) -> None:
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

    await call.answer("⏳ Проверяю и выдаю аккаунт...")
    await smart_edit(
        call,
        "🔄 <b>Проверяем валидность аккаунта перед выдачей...</b>\nПожалуйста, подождите.",
        None,
    )

    # 2. Pick and validate live account; skip dead ones automatically
    chosen = None
    dead_count = 0
    while True:
        acc = await db.reserve_next_account(bid, country_id)
        if not acc:
            break
        sess_path, json_path = materialize_account_files(acc)
        is_valid, live_phone, err, is_dead = await tg_manager.validate_session(sess_path, json_path)
        if is_valid:
            if live_phone and live_phone != "Не указан":
                acc["phone"] = live_phone
            chosen = acc
            break
        elif is_dead:
            dead_count += 1
            await db.set_account_status(acc["id"], "invalid")
            safe_delete_session_files(sess_path, json_path)
            logger.warning("Невалидный акк #%s (%s) пропущен: %s", acc["id"], acc["phone"], err)
        else:
            # Временная ошибка сети/прокси — возвращаем акк в available и не удаляем!
            await db.set_account_status(acc["id"], "available")
            logger.warning("Временная ошибка при проверке #%s: %s", acc["id"], err)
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
            "😔 <b>К сожалению, живые аккаунты этой страны закончились.</b>\n\n"
            f"Средства (<b>{price:g} ₽</b>) возвращены на ваш баланс.",
            back_to_main_kb(),
        )
        return

    await db.mark_account_sold(bid, chosen["id"], uid, price)

    twofa_line = (
        f"🔐 <b>Облачный пароль (2FA):</b> <code>{chosen['twofa_password']}</code>\n"
        if chosen.get("twofa_password")
        else "🔐 <b>Облачный пароль (2FA):</b> не установлен\n"
    )
    success_text = (
        f"✅ <b>Покупка успешно завершена!</b>\n\n"
        f"🌍 <b>Страна:</b> {country['flag']} {country['name']}\n"
        f"📱 <b>Номер:</b> <code>{chosen['phone']}</code>\n"
        f"{twofa_line}\n"
        f"<b>Как войти:</b>\n"
        f"1. Введите номер в Telegram и запросите код.\n"
        f"2. Нажмите <b>«📩 Получить код входа»</b> ниже.\n"
        f"3. После успешного входа нажмите <b>«🚪 Удалить бота с аккаунта»</b>, чтобы бот вышел из сессии."
    )
    await smart_edit(call, success_text, order_actions_kb(chosen["id"], session_closed=False))

    # Review prompt (only if this bot has reviews_url configured!)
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

    # Notify this bot's owner about the purchase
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


@router.callback_query(F.data == "my_orders")
async def cb_my_orders(call: CallbackQuery, bot_info: BotInfo) -> None:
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


@router.callback_query(F.data.startswith("order_view:"))
async def cb_order_view(call: CallbackQuery, bot_info: BotInfo) -> None:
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
        else "🟢 Сессия активна (можно получать коды)"
    )
    text = (
        f"📦 <b>Заказ #{acc['id']}</b>\n\n"
        f"🌍 <b>Страна:</b> {acc['country_flag']} {acc['country_name']}\n"
        f"📱 <b>Номер:</b> <code>{acc['phone']}</code>\n"
        f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>\n"
        f"💰 <b>Цена:</b> {acc['sold_price']:g} ₽\n"
        f"📅 <b>Дата:</b> {acc['sold_at']}\n"
        f"📡 <b>Статус сессии:</b> {status_str}"
    )
    await smart_edit(call, text, order_actions_kb(acc_id, bool(acc["session_closed"])))


@router.callback_query(F.data.startswith("order_code:"))
async def cb_order_code(call: CallbackQuery, bot_info: BotInfo) -> None:
    acc_id = int(call.data.split(":")[1])
    acc = await db.get_account_by_id(bot_info.db_id, acc_id)
    if not acc or acc["buyer_id"] != call.from_user.id:
        await call.answer("❌ Заказ не найден.", show_alert=True)
        return
    if acc["session_closed"]:
        await call.answer("🔒 Бот уже вышел с этого аккаунта.", show_alert=True)
        return

    await call.answer("🔍 Получаю коды из Telegram...")
    sess_path, json_path = materialize_account_files(acc)
    ok, codes, err = await tg_manager.get_login_codes(sess_path, json_path)
    twofa = acc["twofa_password"] or "не установлен"

    if not ok:
        await smart_edit(
            call,
            f"❌ <b>Не удалось получить код</b>\n\nПричина: {err}",
            order_actions_kb(acc_id, False),
        )
        return

    if codes:
        lines = "\n".join(
            f"{i}. <code>{c['code']}</code>  <i>({c['date']})</i>"
            for i, c in enumerate(codes[:5], 1)
        )
        text = (
            f"✅ <b>Коды подтверждения Telegram</b>\n\n"
            f"📱 <b>Номер:</b> <code>{acc['phone']}</code>\n"
            f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>\n\n"
            f"<b>Последние коды:</b>\n{lines}"
        )
    else:
        text = (
            f"📭 <b>Коды пока не пришли</b>\n\n"
            f"1. Введите номер <code>{acc['phone']}</code> в Telegram.\n"
            f"2. Подождите 5–15 секунд.\n"
            f"3. Нажмите <b>«🔄 Обновить коды»</b>.\n\n"
            f"🔐 <b>Пароль 2FA:</b> <code>{twofa}</code>"
        )
    await smart_edit(call, text, order_code_kb(acc_id))


@router.callback_query(F.data.startswith("order_session:"))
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


@router.callback_query(F.data.startswith("order_logout_ask:"))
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


@router.callback_query(F.data.startswith("order_logout_confirm:"))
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

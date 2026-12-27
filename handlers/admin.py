import asyncio
import logging
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot_manager import BotInfo, bot_manager
from config import DB_PATH, REFERRAL_BONUS, SESSIONS_DIR, TG_API_HASH, TG_API_ID
from database import PHOTO_SLIDES, db
from handlers.utils import smart_edit
from keyboards import (
    admin_add_acc_method_kb,
    admin_broadcast_bots_kb,
    admin_cancel_kb,
    admin_channel_bots_kb,
    admin_channels_menu_kb,
    admin_clear_all_confirm_kb,
    admin_clear_country_confirm_kb,
    admin_countries_kb,
    admin_country_delete_confirm_kb,
    admin_country_manage_kb,
    admin_finish_upload_kb,
    admin_partner_del_confirm_kb,
    admin_partner_manage_kb,
    admin_partners_menu_kb,
    admin_photo_slide_kb,
    admin_photos_kb,
    admin_requisites_kb,
    admin_stock_menu_kb,
    admin_users_menu_kb,
    admin_vpn_del_all_confirm_kb,
    admin_vpn_list_kb,
    admin_vpn_menu_kb,
    back_to_main_kb,
    login_code_keypad_kb,
)
from telethon_manager import (
    ensure_session_meta,
    extract_twofa_from_json,
    is_account_recently_checked,
    materialize_account_files,
    safe_delete_session_files,
    tg_manager,
)
from vpn_manager import _find_xray_binary, fetch_subscription_or_parse, vpn_manager

logger = logging.getLogger(__name__)
router = Router(name="admin")


class AdminStates(StatesGroup):
    # Countries
    add_country_name = State()
    add_country_flag = State()
    add_country_price = State()
    edit_country_price = State()

    # Upload accounts via files
    upload_session_files = State()

    # Add account via phone + code + 2FA
    login_phone = State()
    login_code = State()
    login_password = State()

    # Requisites & links
    edit_requisite = State()

    # Picture slides
    upload_slide_photo = State()

    # Partner bots (super-admin)
    partner_name = State()
    partner_token = State()
    partner_owner_id = State()
    partner_percent = State()
    partner_edit_percent = State()

    # Users (super-admin)
    user_balance_id = State()
    user_balance_delta = State()
    user_ban_id = State()
    user_stats_id = State()

    # Broadcast & channels & VPN & API
    broadcast_select_bots = State()
    broadcast_content = State()
    add_channel = State()
    add_vpn_keys = State()
    set_api_id = State()
    set_api_hash = State()


def _format_bot_stats(title: str, s: dict, is_partner: bool = False) -> str:
    lines = [
        f"📊 <b>Статистика: {title}</b>\n",
        f"👥 Пользователей всего: <b>{s['users_total']}</b>",
        f"   • за 7 дней: <b>+{s['users_week']}</b> | за 24ч: <b>+{s['users_day']}</b>",
        f"🔗 Рефералов: <b>{s['referrals']}</b>",
        f"📦 Аккаунтов на складе: <b>{s['available_accounts']}</b>",
        f"🛒 Продано аккаунтов: <b>{s['sold_accounts']}</b> (на {s['sales_revenue']:g} ₽)",
        f"💳 Подтверждённых оплат: <b>{s['deposits_count']}</b> на <b>{s['deposits_total']:g} ₽</b>",
        f"   • за 7 дней: <b>{s['deposits_week_count']}</b> на <b>{s['deposits_week_total']:g} ₽</b>",
        f"⏳ Ожидают проверки: <b>{s['pending_deposits']}</b>",
    ]
    if is_partner:
        owner_pct = round(100.0 - s["partner_percent"], 2)
        lines.extend(
            [
                "",
                f"💼 <b>Финансы партнёра ({s['partner_percent']:g}% / {owner_pct:g}%):</b>",
                f"🟢 Доля партнёра: <b>{s['partner_share']:g} ₽</b>",
                f"🔴 <b>Долг владельцу к оплате: {s['owner_debt']:g} ₽</b>",
                f"✅ Уже выплачено владельцу: <b>{s['debt_paid_total']:g} ₽</b>",
            ]
        )
    return "\n".join(lines)


async def _requisites_text(bot_id: int) -> str:
    r = await db.get_requisites(bot_id)
    crypto = f"<code>{r['crypto_wallet']}</code>" if r["crypto_wallet"] else "<i>не указан (скрыто)</i>"
    sup = f"@{r['support_username'].lstrip('@')}" if r["support_username"] else "<i>не указана (скрыто)</i>"
    rev = r["reviews_url"] if r["reviews_url"] else "<i>не указана (скрыто)</i>"
    return (
        "💳 <b>Настройки и реквизиты бота</b>\n\n"
        f"🏦 <b>Банк СБП:</b> {r['sbp_bank']}\n"
        f"📞 <b>Номер СБП:</b> <code>{r['sbp_phone']}</code>\n"
        f"👤 <b>Получатель:</b> {r['sbp_receiver']}\n"
        f"💎 <b>Криптокошелёк:</b> {crypto}\n"
        f"❓ <b>Поддержка:</b> {sup}\n"
        f"💬 <b>Отзывы (пост/канал):</b> {rev}\n\n"
        "<i>Если ссылка на отзывы указана, после каждой покупки бот будет просить покупателя оставить отзыв с @юзернеймом бота.</i>"
    )


async def _vpn_menu_text() -> str:
    servers = await db.list_vpn_servers()
    xray_ok = "✅ установлен" if _find_xray_binary() else "ℹ️ не установлен (работают socks5/http)"
    c_id = TG_API_ID or await db.get_setting("custom_api_id", "")
    api_status = f"✅ Свой API ID (<code>{c_id}</code>)" if c_id else "🖥 Telegram Desktop (2040)"
    return (
        "🌐 <b>Управление VPN / Прокси и API</b>\n\n"
        f"📡 Загружено серверов: <b>{len(servers)}</b>\n"
        f"⚙️ Движок Xray: {xray_ok}\n"
        f"🔑 API для входа: {api_status}\n"
        f"🔄 Ротация: <b>по кругу</b> (автоудаление после 3 сбоев)\n\n"
        "Выберите действие:"
    )


async def _cleanup_admin_state(state: FSMContext, user_id: int) -> None:
    data = await state.get_data()
    for p in (data.get("pending_jsons") or {}).values():
        safe_delete_session_files("", p)
    await state.clear()
    await tg_manager.cancel_login(user_id)


# ==============================================================================
# 1. ВЕРХНИЙ ПРИОРИТЕТ: ВСЕ КНОПКИ ПАНЕЛИ И ОТМЕНЫ (РАБОТАЮТ ИЗ ЛЮБОГО СОСТОЯНИЯ!)
# ==============================================================================


@router.callback_query(F.data == "adm_cancel_any", StateFilter("*"))
async def cb_adm_cancel_any(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer("❌ Действие отменено.")
    await smart_edit(
        call,
        "❌ <b>Действие отменено.</b>\n\nВыберите нужный раздел на нижней панели:",
        None,
    )


@router.message(F.text == "📦 Товары и страны", StateFilter("*"))
async def msg_stock_menu(message: Message, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    await message.answer(
        "📦 <b>Управление товарами и странами</b>\n\nВыберите действие:",
        reply_markup=admin_stock_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_stock_menu", StateFilter("*"))
async def cb_stock_menu(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    await smart_edit(
        call,
        "📦 <b>Управление товарами и странами</b>\n\nВыберите действие:",
        admin_stock_menu_kb(),
    )


@router.message(F.text == "➕ Загрузить аккаунт", StateFilter("*"))
async def msg_add_acc_menu(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    countries = await db.list_countries(bot_info.db_id, only_in_stock=False)
    if not countries:
        await message.answer(
            "❌ Сначала добавьте хотя бы одну страну в разделе «📦 Товары и страны».",
            reply_markup=admin_stock_menu_kb(),
        )
        return
    await message.answer(
        "📤 <b>Выберите страну, в которую загрузить аккаунты:</b>",
        reply_markup=admin_countries_kb(countries, "adm_pick_method"),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_add_acc_menu", StateFilter("*"))
async def cb_add_acc_menu(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    countries = await db.list_countries(bot_info.db_id, only_in_stock=False)
    if not countries:
        await smart_edit(call, "❌ Сначала добавьте хотя бы одну страну.", admin_stock_menu_kb())
        return
    await smart_edit(
        call,
        "📤 <b>Выберите страну, в которую загрузить аккаунты:</b>",
        admin_countries_kb(countries, "adm_pick_method"),
    )


@router.message(F.text == "🖼 Картинки", StateFilter("*"))
async def msg_photos_menu(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    photos = await db.get_bot_photos(bot_info.db_id)
    await message.answer(
        "🖼 <b>Картинки экранов (слайдов)</b>\n\n"
        "✅ — картинка установлена\n"
        "❌ — только текст\n\n"
        "Выберите экран, чтобы загрузить или удалить фото:",
        reply_markup=admin_photos_kb(photos),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_photos_menu", StateFilter("*"))
async def cb_photos_menu(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    photos = await db.get_bot_photos(bot_info.db_id)
    await smart_edit(
        call,
        "🖼 <b>Картинки экранов (слайдов)</b>\n\nВыберите экран:",
        admin_photos_kb(photos),
    )


@router.message(F.text.in_({"💳 Настройки и реквизиты", "💳 Реквизиты оплаты"}), StateFilter("*"))
async def msg_requisites(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    await message.answer(
        await _requisites_text(bot_info.db_id),
        reply_markup=admin_requisites_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_reqs_menu", StateFilter("*"))
async def cb_requisites_menu(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    await smart_edit(call, await _requisites_text(bot_info.db_id), admin_requisites_kb())


@router.message(F.text == "🤝 Партнёрские боты", StateFilter("*"))
async def msg_partners_menu(
    message: Message, state: FSMContext, is_super_admin: bool
) -> None:
    if not is_super_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    partners = await db.list_bots(only_partners=True)
    await message.answer(
        f"🤝 <b>Партнёрские боты ({len(partners)} шт.)</b>\n\n"
        "Добавляйте ботов друзей, смотрите подробную статистику и контролируйте взаиморасчёты:",
        reply_markup=admin_partners_menu_kb(partners),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_partners_menu", StateFilter("*"))
async def cb_partners_menu(
    call: CallbackQuery, state: FSMContext, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    partners = await db.list_bots(only_partners=True)
    await smart_edit(
        call,
        f"🤝 <b>Партнёрские боты ({len(partners)} шт.)</b>\n\nВыберите бота или добавьте нового:",
        admin_partners_menu_kb(partners),
    )


@router.message(F.text == "👥 Пользователи", StateFilter("*"))
async def msg_users_menu(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    await message.answer(
        "👥 <b>Управление пользователями (главный бот)</b>\n\nВыберите действие:",
        reply_markup=admin_users_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_users_menu", StateFilter("*"))
async def cb_users_menu(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    await smart_edit(
        call,
        "👥 <b>Управление пользователями (главный бот)</b>\n\nВыберите действие:",
        admin_users_menu_kb(),
    )


@router.message(F.text == "📣 Рассылка", StateFilter("*"))
async def msg_broadcast_start(
    message: Message,
    state: FSMContext,
    bot_info: BotInfo,
    is_super_admin: bool,
    is_bot_admin: bool,
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    if is_super_admin:
        bots = await db.list_bots(only_active=True)
        selected = [bot_info.db_id]
        await state.set_state(AdminStates.broadcast_select_bots)
        await state.update_data(bc_bot_ids=selected)
        await message.answer(
            "📣 <b>Выберите ботов, по которым запустить рассылку:</b>",
            reply_markup=admin_broadcast_bots_kb(bots, set(selected)),
            parse_mode="HTML",
        )
    else:
        await state.set_state(AdminStates.broadcast_content)
        await state.update_data(bc_bot_ids=[bot_info.db_id])
        await message.answer(
            "📣 Отправьте сообщение для рассылки пользователям вашего бота (текст или фото с подписью):",
            reply_markup=admin_cancel_kb("adm_cancel_any"),
        )


@router.message(F.text == "📢 Каналы подписки", StateFilter("*"))
async def msg_channels(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    channels = await db.get_channels()
    text = (
        "📢 <b>Обязательная подписка</b>\n\n"
        + (
            "Нажмите на канал, чтобы выбрать, в каких ботах он обязателен, или удалить его:"
            if channels
            else "Каналы не добавлены."
        )
    )
    await message.answer(text, reply_markup=admin_channels_menu_kb(channels), parse_mode="HTML")


@router.callback_query(F.data == "adm_ch_list", StateFilter("*"))
async def cb_ch_list(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    channels = await db.get_channels()
    await smart_edit(
        call,
        "📢 <b>Обязательная подписка</b>\n\nВыберите канал для настройки по ботам:",
        admin_channels_menu_kb(channels),
    )


@router.message(F.text == "🌐 VPN / Прокси", StateFilter("*"))
async def msg_vpn_menu(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    await message.answer(
        await _vpn_menu_text(), reply_markup=admin_vpn_menu_kb(), parse_mode="HTML"
    )


@router.callback_query(F.data == "adm_vpn_menu", StateFilter("*"))
async def cb_vpn_menu(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    await smart_edit(call, await _vpn_menu_text(), admin_vpn_menu_kb())


@router.message(F.text == "📊 Статистика", StateFilter("*"))
async def msg_stats(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    await _cleanup_admin_state(state, message.from_user.id)
    stats = await db.get_bot_detailed_stats(bot_info.db_id)
    text = _format_bot_stats(bot_info.name, stats, is_partner=not bot_info.is_main)
    await message.answer(text, parse_mode="HTML")


@router.message(Command("export_db"), StateFilter("*"))
async def cmd_export_db(message: Message, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    if db.is_pg:
        await message.answer(
            "☁️ Бот работает на облачной PostgreSQL (Neon) — все данные, боты и .session хранятся там автоматически."
        )
        return
    if not Path(DB_PATH).exists():
        await message.answer("❌ Файл базы данных не найден.")
        return
    await message.answer_document(FSInputFile(DB_PATH), caption="📁 Резервная копия shop.db")


# ==============================================================================
# 2. DEPOSIT APPROVAL / REJECTION
# ==============================================================================


@router.callback_query(F.data.startswith("dep_approve:"), StateFilter("*"))
async def cb_dep_approve(
    call: CallbackQuery, bot: Bot, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    dep_id = int(call.data.split(":")[1])
    dep = await db.process_deposit_atomic(bot_info.db_id, dep_id, approve=True)
    if not dep:
        await call.answer("⚠️ Эта заявка уже была обработана!", show_alert=True)
        return

    uid = int(dep["user_id"])
    amount = float(dep["amount"])
    user = await db.get_user(bot_info.db_id, uid)
    new_balance = user["balance"] if user else amount

    if user and user.get("referrer_id") and REFERRAL_BONUS > 0:
        ref_id = int(user["referrer_id"])
        await db.add_referral_bonus(bot_info.db_id, ref_id, REFERRAL_BONUS)
        try:
            await bot.send_message(
                ref_id,
                f"💰 Ваш реферал пополнил баланс! Вам начислено <b>{REFERRAL_BONUS:g} ₽</b>.",
                parse_mode="HTML",
            )
        except Exception:
            pass

    try:
        await bot.send_message(
            uid,
            f"✅ <b>Оплата по заявке #{dep_id} подтверждена!</b>\n\n"
            f"💰 Зачислено: <b>{amount:g} ₽</b>\n"
            f"💳 Текущий баланс: <b>{new_balance:g} ₽</b>",
            reply_markup=back_to_main_kb(),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await call.answer("✅ Баланс зачислен!")
    if call.message and call.message.caption:
        try:
            await call.message.edit_caption(
                caption=call.message.caption + "\n\n✅ <b>ЗАЧИСЛЕНО</b>",
                reply_markup=None,
                parse_mode="HTML",
            )
        except Exception:
            pass


@router.callback_query(F.data.startswith("dep_reject:"), StateFilter("*"))
async def cb_dep_reject(
    call: CallbackQuery, bot: Bot, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    dep_id = int(call.data.split(":")[1])
    dep = await db.process_deposit_atomic(bot_info.db_id, dep_id, approve=False)
    if not dep:
        await call.answer("⚠️ Эта заявка уже была обработана!", show_alert=True)
        return

    uid = int(dep["user_id"])
    reqs = await db.get_requisites(bot_info.db_id)
    sup = f"\nПоддержка: @{reqs['support_username'].lstrip('@')}" if reqs["support_username"] else ""
    try:
        await bot.send_message(
            uid,
            f"❌ <b>Заявка на пополнение #{dep_id} отклонена администратором.</b>{sup}",
            parse_mode="HTML",
        )
    except Exception:
        pass

    await call.answer("🚫 Заявка отклонена.")
    if call.message and call.message.caption:
        try:
            await call.message.edit_caption(
                caption=call.message.caption + "\n\n🚫 <b>ОТКЛОНЕНО</b>",
                reply_markup=None,
                parse_mode="HTML",
            )
        except Exception:
            pass


# ==============================================================================
# 3. СТРАНЫ И СКЛАД
# ==============================================================================


@router.callback_query(F.data == "adm_add_country", StateFilter("*"))
async def cb_add_country(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.add_country_name)
    await smart_edit(
        call,
        "🌍 <b>Добавление страны (шаг 1/3)</b>\n\nВведите название страны (например: <code>США</code> или <code>Россия</code>):",
        admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.add_country_name)
async def msg_add_country_name(message: Message, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    name = (message.text or "").strip()
    if not name or len(name) > 40:
        await message.answer(
            "❌ Введите корректное название страны (до 40 символов):",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return
    await state.update_data(country_name=name)
    await state.set_state(AdminStates.add_country_flag)
    await message.answer(
        f"🏳️ <b>Добавление страны «{name}» (шаг 2/3)</b>\n\n"
        f"Отправьте эмодзи-флаг для этой страны (например: 🇺🇸 или 🇷🇺):",
        reply_markup=admin_cancel_kb("adm_stock_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.add_country_flag)
async def msg_add_country_flag(message: Message, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    flag = (message.text or "").strip()
    if not flag or len(flag) > 10:
        await message.answer(
            "❌ Отправьте эмодзи-флаг (например: 🇺🇸):",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return
    await state.update_data(country_flag=flag)
    await state.set_state(AdminStates.add_country_price)
    await message.answer(
        "💰 <b>Добавление страны (шаг 3/3)</b>\n\nВведите цену за 1 аккаунт в рублях (например: <code>120</code>):",
        reply_markup=admin_cancel_kb("adm_stock_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.add_country_price)
async def msg_add_country_price(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        price = round(float(raw), 2)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите положительное число (например: 120):",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return

    data = await state.get_data()
    name = data["country_name"]
    flag = data["country_flag"]
    await state.clear()

    try:
        cid = await db.add_country(bot_info.db_id, name, flag, price)
    except Exception as e:
        await message.answer(
            f"❌ Не удалось добавить страну (возможно, такое название уже есть): {e}",
            reply_markup=admin_stock_menu_kb(),
        )
        return

    await message.answer(
        f"✅ <b>Страна добавлена!</b>\n\n"
        f"{flag} <b>{name}</b> — <b>{price:g} ₽</b>\n\n"
        f"Можете сразу загрузить аккаунты или пропустить (страна будет видна со статусом «Нет в наличии»):",
        reply_markup=admin_add_acc_method_kb(cid),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_list_countries", StateFilter("*"))
async def cb_list_countries(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await state.clear()
    await call.answer()
    countries = await db.list_countries(bot_info.db_id, only_in_stock=False)
    if not countries:
        await smart_edit(
            call,
            "🌍 <b>Список стран пуст.</b>\n\nСначала добавьте хотя бы одну страну.",
            admin_stock_menu_kb(),
        )
        return
    await smart_edit(
        call,
        "🌍 <b>Выберите страну для управления:</b>",
        admin_countries_kb(countries, "adm_manage_country"),
    )


@router.callback_query(F.data.startswith("adm_manage_country:"), StateFilter("*"))
async def cb_manage_country(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await state.clear()
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        await smart_edit(call, "❌ Страна не найдена.", admin_stock_menu_kb())
        return
    text = (
        f"{c['flag']} <b>{c['name']}</b>\n\n"
        f"💰 Цена: <b>{c['price']:g} ₽</b>\n"
        f"📦 В наличии: <b>{c['stock']} шт.</b>"
    )
    await smart_edit(call, text, admin_country_manage_kb(cid))


@router.callback_query(F.data.startswith("adm_edit_price:"), StateFilter("*"))
async def cb_edit_price(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    cid = int(call.data.split(":")[1])
    await state.set_state(AdminStates.edit_country_price)
    await state.update_data(country_id=cid)
    await smart_edit(
        call,
        "💰 Введите новую цену в рублях:",
        admin_cancel_kb(f"adm_manage_country:{cid}"),
    )


@router.message(AdminStates.edit_country_price)
async def msg_edit_price(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    data = await state.get_data()
    cid = int(data["country_id"])
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        price = round(float(raw), 2)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите положительное число:",
            reply_markup=admin_cancel_kb(f"adm_manage_country:{cid}"),
        )
        return

    await state.clear()
    await db.update_country_price(bot_info.db_id, cid, price)
    await message.answer(
        f"✅ Цена обновлена: <b>{price:g} ₽</b>",
        reply_markup=admin_country_manage_kb(cid),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_del_country_ask:"), StateFilter("*"))
async def cb_del_country_ask(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        return
    await smart_edit(
        call,
        f"⚠️ Удалить страну {c['flag']} <b>{c['name']}</b> и все её загруженные аккаунты?",
        admin_country_delete_confirm_kb(cid),
    )


@router.callback_query(F.data.startswith("adm_del_country_yes:"), StateFilter("*"))
async def cb_del_country_yes(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    cid = int(call.data.split(":")[1])
    accounts = await db.delete_country(bot_info.db_id, cid)
    for a in accounts:
        safe_delete_session_files(a["session_path"], a["json_path"])
    await call.answer("🗑 Страна удалена.")
    await smart_edit(call, "✅ Страна и её файлы удалены.", admin_stock_menu_kb())


@router.callback_query(F.data.startswith("adm_clear_country_ask:"), StateFilter("*"))
async def cb_clear_country_ask(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        return
    await smart_edit(
        call,
        f"🧹 Очистить все непроданные аккаунты в стране {c['flag']} <b>{c['name']}</b>?\n"
        f"<i>Сама страна останется в каталоге со статусом «Нет в наличии».</i>",
        admin_clear_country_confirm_kb(cid),
    )


@router.callback_query(F.data.startswith("adm_clear_country_yes:"), StateFilter("*"))
async def cb_clear_country_yes(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    cid = int(call.data.split(":")[1])
    removed = await db.clear_country_accounts(bot_info.db_id, cid)
    for a in removed:
        safe_delete_session_files(a["session_path"], a["json_path"])
    await call.answer(f"🧹 Очищено: {len(removed)}")
    await smart_edit(
        call,
        f"✅ Очищено аккаунтов: <b>{len(removed)}</b>. Страна осталась в списке (Нет в наличии).",
        admin_country_manage_kb(cid),
    )


@router.callback_query(F.data == "adm_clear_all_ask", StateFilter("*"))
async def cb_clear_all_ask(call: CallbackQuery, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    await smart_edit(
        call,
        "🧹 Вы уверены, что хотите очистить <b>все непроданные аккаунты</b> на складе?\n"
        "<i>Все страны останутся в каталоге со статусом «Нет в наличии».</i>",
        admin_clear_all_confirm_kb(),
    )


@router.callback_query(F.data == "adm_clear_all_yes", StateFilter("*"))
async def cb_clear_all_yes(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    removed = await db.clear_all_available_accounts(bot_info.db_id)
    for a in removed:
        safe_delete_session_files(a["session_path"], a["json_path"])
    await call.answer(f"🧹 Очищено: {len(removed)}")
    await smart_edit(
        call,
        f"✅ Весь склад очищен! Удалено аккаунтов: <b>{len(removed)}</b>.",
        admin_stock_menu_kb(),
    )


# ==============================================================================
# 4. ЗАГРУЗКА АККАУНТОВ (ФАЙЛЫ ИЛИ ВХОД ПО НОМЕРУ + КНОПОЧНЫЙ КОД + 2FA)
# ==============================================================================


@router.callback_query(F.data.startswith("adm_pick_method:"), StateFilter("*"))
async def cb_pick_method(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        return
    await smart_edit(
        call,
        f"📤 <b>Загрузка аккаунта в {c['flag']} {c['name']}</b>\n\nВыберите способ:",
        admin_add_acc_method_kb(cid),
    )


@router.callback_query(F.data.startswith("adm_upload_file:"), StateFilter("*"))
async def cb_upload_file_start(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        return
    await state.set_state(AdminStates.upload_session_files)
    await state.update_data(country_id=cid, pending_jsons={})
    await smart_edit(
        call,
        f"📁 <b>Загрузка файлов в {c['flag']} {c['name']}</b>\n\n"
        f"Отправляйте сюда:\n"
        f"• файлы <code>.session</code> (Telethon)\n"
        f"• пары <code>.session</code> + <code>.json</code>\n"
        f"• или <code>.zip</code> архив с любым количеством сессий\n\n"
        f"Когда закончите или передумаете — нажмите кнопку ниже:",
        admin_finish_upload_kb(),
    )


async def _import_single_session(
    bot_id: int, country_id: int, src_session: Path, src_json: Path | None = None
) -> tuple[bool, str]:
    uid_hex = uuid.uuid4().hex
    dst_session = SESSIONS_DIR / f"acc_{uid_hex}.session"
    dst_json = SESSIONS_DIR / f"acc_{uid_hex}.json" if src_json and src_json.exists() else None

    shutil.copy2(src_session, dst_session)
    if dst_json and src_json:
        shutil.copy2(src_json, dst_json)

    json_path_str = str(dst_json) if dst_json else ""
    _, ensured_json_path = ensure_session_meta(str(dst_session), json_path_str)
    is_valid, phone, err, _ = await tg_manager.validate_session(str(dst_session), ensured_json_path)
    if not is_valid:
        safe_delete_session_files(str(dst_session), ensured_json_path)
        return False, err

    twofa = extract_twofa_from_json(ensured_json_path)
    await db.add_account(bot_id, country_id, phone, str(dst_session), ensured_json_path, twofa)
    return True, phone


@router.message(AdminStates.upload_session_files, F.document)
async def msg_upload_session_doc(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    doc = message.document
    if not doc or not doc.file_name:
        return

    data = await state.get_data()
    country_id = int(data["country_id"])
    pending_jsons: dict[str, str] = dict(data.get("pending_jsons") or {})

    fname = doc.file_name
    lower_name = fname.lower()
    if not (lower_name.endswith(".session") or lower_name.endswith(".json") or lower_name.endswith(".zip")):
        await message.answer(
            "❌ Поддерживаются только файлы `.session`, `.json` и `.zip`.",
            reply_markup=admin_finish_upload_kb(),
        )
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / fname
        await bot.download(doc, destination=tmp_path)

        if lower_name.endswith(".json"):
            saved_json = SESSIONS_DIR / f"tmp_{uuid.uuid4().hex}.json"
            shutil.copy2(tmp_path, saved_json)
            stem = Path(fname).stem
            pending_jsons[stem] = str(saved_json)
            await state.update_data(pending_jsons=pending_jsons)
            await message.answer(
                f"📄 Файл <code>{fname}</code> сохранён. Теперь отправьте <code>{stem}.session</code>.",
                reply_markup=admin_finish_upload_kb(),
                parse_mode="HTML",
            )
            return

        if lower_name.endswith(".session"):
            status_msg = await message.answer(f"⏳ Проверяю <code>{fname}</code>...", parse_mode="HTML")
            stem = Path(fname).stem
            paired_json_str = pending_jsons.pop(stem, "")
            paired_json = Path(paired_json_str) if paired_json_str else None
            await state.update_data(pending_jsons=pending_jsons)

            ok, info = await _import_single_session(bot_info.db_id, country_id, tmp_path, paired_json)
            if paired_json and paired_json.exists():
                try:
                    paired_json.unlink()
                except Exception:
                    pass

            if ok:
                await status_msg.edit_text(
                    f"✅ Аккаунт <code>{info}</code> проверен и добавлен на склад!",
                    reply_markup=admin_finish_upload_kb(),
                    parse_mode="HTML",
                )
            else:
                await status_msg.edit_text(
                    f"❌ Файл <code>{fname}</code> не прошёл проверку:\n<i>{info}</i>",
                    reply_markup=admin_finish_upload_kb(),
                    parse_mode="HTML",
                )
            return

        if lower_name.endswith(".zip"):
            status_msg = await message.answer("⏳ Распаковываю и проверяю архив...")
            extract_dir = Path(tmpdir) / "extracted"
            extract_dir.mkdir(exist_ok=True)
            try:
                with zipfile.ZipFile(tmp_path, "r") as zf:
                    zf.extractall(extract_dir)
            except Exception as e:
                await status_msg.edit_text(
                    f"❌ Ошибка распаковки ZIP: {e}",
                    reply_markup=admin_finish_upload_kb(),
                )
                return

            session_files = list(extract_dir.rglob("*.session"))
            if not session_files:
                await status_msg.edit_text(
                    "❌ В архиве не найдено ни одного файла `.session`.",
                    reply_markup=admin_finish_upload_kb(),
                )
                return

            added = 0
            failed = 0
            for sf in session_files:
                jf = sf.with_suffix(".json")
                ok, _ = await _import_single_session(
                    bot_info.db_id, country_id, sf, jf if jf.exists() else None
                )
                if ok:
                    added += 1
                else:
                    failed += 1
                await asyncio.sleep(0.8)

            await status_msg.edit_text(
                f"📦 <b>Импорт архива завершён!</b>\n\n"
                f"✅ Добавлено валидных: <b>{added}</b>\n"
                f"❌ Отклонено (невалид): <b>{failed}</b>",
                reply_markup=admin_finish_upload_kb(),
                parse_mode="HTML",
            )


@router.message(AdminStates.upload_session_files)
async def msg_upload_session_wrong_type(message: Message, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await message.answer(
        "📁 Ожидается файл `.session`, `.json` или `.zip` (как документ).\n"
        "Или нажмите кнопку ниже для выхода:",
        reply_markup=admin_finish_upload_kb(),
    )


@router.callback_query(F.data == "adm_finish_upload", StateFilter("*"))
async def cb_finish_upload(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await _cleanup_admin_state(state, call.from_user.id)
    await call.answer("✅ Завершено.")
    await smart_edit(call, "📦 <b>Управление товарами и странами</b>", admin_stock_menu_kb())


# --- ВХОД ПО НОМЕРУ + INLINE-КЛАВИАТУРА ДЛЯ КОДА (АНТИФРОД!) + 2FA ---


def _render_keypad_prompt(phone: str, device_label: str, vpn_name: str, entered: str, err: str = "") -> str:
    masked = " ".join(entered) if entered else "_ _ _ _ _"
    err_block = f"\n\n{err}" if err else ""
    return (
        f"📩 <b>Код отправлен на <code>{phone}</code></b>\n"
        f"💻 Профиль: <b>{device_label}</b>\n"
        f"🌐 Сеть: <code>{vpn_name}</code>\n\n"
        f"🔢 <b>Наберите код кнопками ниже</b> (так код НЕ отправляется сообщением в чат и Telegram не блокирует сессию!):\n\n"
        f"Код: <b><code>{masked}</code></b>{err_block}"
    )


@router.callback_query(F.data.startswith("adm_login_phone:"), StateFilter("*"))
async def cb_login_phone_start(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(bot_info.db_id, cid)
    if not c:
        return
    await state.set_state(AdminStates.login_phone)
    await state.update_data(country_id=cid)
    await smart_edit(
        call,
        f"📱 <b>Вход в аккаунт ({c['flag']} {c['name']})</b>\n\n"
        f"Введите номер телефона в международном формате (например: <code>+79991234567</code>):",
        admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.login_phone)
async def msg_login_phone(message: Message, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin or not message.from_user:
        return
    phone = (message.text or "").strip()
    if not phone or len(phone) < 7:
        await message.answer(
            "❌ Введите корректный номер телефона:",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return

    data = await state.get_data()
    cid = int(data["country_id"])

    wait_msg = await message.answer("⏳ Подключаюсь и запрашиваю код в Telegram...")
    ok, res, device_label, vpn_name = await tg_manager.start_phone_login(
        message.from_user.id, phone, cid
    )
    if not ok:
        await wait_msg.edit_text(
            f"❌ {res}\n\nПопробуйте ввести номер ещё раз или нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return

    await state.set_state(AdminStates.login_code)
    await state.update_data(
        login_phone=res,
        login_device=device_label,
        login_vpn=vpn_name,
        entered_code="",
    )
    await wait_msg.edit_text(
        _render_keypad_prompt(res, device_label, vpn_name, ""),
        reply_markup=login_code_keypad_kb("adm_stock_menu"),
        parse_mode="HTML",
    )


async def _process_submitted_code(
    admin_id: int,
    code: str,
    state: FSMContext,
    bot_info: BotInfo,
    call: CallbackQuery | None = None,
    message: Message | None = None,
) -> None:
    res = await tg_manager.submit_login_code(admin_id, code)
    status = res.get("status")
    data = await state.get_data()

    if status == "retry":
        await state.update_data(entered_code="")
        txt = _render_keypad_prompt(
            data.get("login_phone", ""),
            data.get("login_device", ""),
            data.get("login_vpn", ""),
            "",
            err=res["error"],
        )
        if call:
            await smart_edit(call, txt, login_code_keypad_kb("adm_stock_menu"))
        elif message:
            await message.answer(txt, reply_markup=login_code_keypad_kb("adm_stock_menu"), parse_mode="HTML")
        return

    if status == "need_password":
        await state.set_state(AdminStates.login_password)
        txt = (
            "🔐 <b>На аккаунте включён облачный пароль (2FA).</b>\n\n"
            "Отправьте пароль сообщением (бот сразу удалит ваше сообщение из чата и сохранит пароль для покупателя):"
        )
        if call:
            await smart_edit(call, txt, admin_cancel_kb("adm_stock_menu"))
        elif message:
            await message.answer(txt, reply_markup=admin_cancel_kb("adm_stock_menu"), parse_mode="HTML")
        return

    if status == "ok":
        await state.clear()
        await db.add_account(
            bot_id=bot_info.db_id,
            country_id=res["country_id"],
            phone=res["phone"],
            session_path=res["session_path"],
            json_path=res.get("json_path", ""),
            twofa_password=res.get("twofa_password", ""),
        )
        txt = (
            f"✅ <b>Аккаунт успешно добавлен на склад!</b>\n\n"
            f"📱 Номер: <code>{res['phone']}</code>\n"
            f"💻 Профиль входа: <b>{res.get('device_label', 'Desktop')}</b>\n"
            f"🔐 2FA: не установлен"
        )
        if call:
            await smart_edit(call, txt, admin_stock_menu_kb())
        elif message:
            await message.answer(txt, reply_markup=admin_stock_menu_kb(), parse_mode="HTML")
        return

    await state.clear()
    err_txt = f"❌ {res.get('error', 'Неизвестная ошибка')}"
    if call:
        await smart_edit(call, err_txt, admin_stock_menu_kb())
    elif message:
        await message.answer(err_txt, reply_markup=admin_stock_menu_kb())


@router.callback_query(AdminStates.login_code, F.data.startswith("lkp:"))
async def cb_login_keypad(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    key = call.data.split(":")[1]
    data = await state.get_data()
    entered = str(data.get("entered_code") or "")

    if key == "bs":
        entered = entered[:-1]
        await state.update_data(entered_code=entered)
        await call.answer()
        await smart_edit(
            call,
            _render_keypad_prompt(
                data.get("login_phone", ""),
                data.get("login_device", ""),
                data.get("login_vpn", ""),
                entered,
            ),
            login_code_keypad_kb("adm_stock_menu"),
        )
        return

    if key == "ok":
        if len(entered) < 4:
            await call.answer("Введите все цифры кода!", show_alert=True)
            return
        await call.answer("⏳ Выполняю вход...")
        await _process_submitted_code(call.from_user.id, entered, state, bot_info, call=call)
        return

    if key.isdigit() and len(entered) < 6:
        entered += key
        await state.update_data(entered_code=entered)
        await call.answer()
        await smart_edit(
            call,
            _render_keypad_prompt(
                data.get("login_phone", ""),
                data.get("login_device", ""),
                data.get("login_vpn", ""),
                entered,
            ),
            login_code_keypad_kb("adm_stock_menu"),
        )
    else:
        await call.answer()


@router.message(AdminStates.login_code)
async def msg_login_code_fallback(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    code = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    await _process_submitted_code(
        message.from_user.id, code, state, bot_info, message=message
    )


@router.message(AdminStates.login_password)
async def msg_login_password(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin or not message.from_user:
        return
    pwd = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass

    res = await tg_manager.submit_login_password(message.from_user.id, pwd)
    status = res.get("status")

    if status == "retry":
        await message.answer(res["error"], reply_markup=admin_cancel_kb("adm_stock_menu"))
        return

    if status == "ok":
        await state.clear()
        await db.add_account(
            bot_id=bot_info.db_id,
            country_id=res["country_id"],
            phone=res["phone"],
            session_path=res["session_path"],
            json_path=res.get("json_path", ""),
            twofa_password=res.get("twofa_password", ""),
        )
        await message.answer(
            f"✅ <b>Аккаунт с 2FA успешно добавлен на склад!</b>\n\n"
            f"📱 Номер: <code>{res['phone']}</code>\n"
            f"💻 Профиль входа: <b>{res.get('device_label', 'Desktop')}</b>\n"
            f"🔐 Пароль 2FA: <code>{res['twofa_password']}</code>",
            reply_markup=admin_stock_menu_kb(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    await message.answer(f"❌ {res.get('error', 'Ошибка 2FA')}", reply_markup=admin_stock_menu_kb())


@router.callback_query(F.data == "adm_check_all", StateFilter("*"))
async def cb_check_all(call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer("🔍 Запускаю проверку...")
    accounts = await db.get_available_accounts(bot_info.db_id)
    if not accounts:
        await smart_edit(call, "📦 На складе нет доступных аккаунтов.", admin_stock_menu_kb())
        return

    await smart_edit(
        call, f"🔍 <b>Бережная проверка склада...</b>\nВсего к проверке: {len(accounts)} шт.", None
    )

    alive = 0
    dead = 0
    net_err = 0
    for idx, acc in enumerate(accounts):
        # Не дёргаем повторно сессии, проверенные менее 3 минут назад (защита от антифрода!)
        if is_account_recently_checked(acc, max_age_minutes=3):
            alive += 1
            continue
        if idx > 0:
            await asyncio.sleep(1.2)
        sess_path, json_path = materialize_account_files(acc)
        is_valid, _, _, is_dead = await tg_manager.validate_session(
            sess_path, json_path, account_id=acc["id"]
        )
        if is_valid:
            alive += 1
        elif is_dead:
            dead += 1
            await db.set_account_status(acc["id"], "invalid")
            safe_delete_session_files(sess_path, json_path)
        else:
            net_err += 1

    extra = f"\n⚠️ Пропущено из-за ошибки сети (НЕ удалены): <b>{net_err}</b>" if net_err else ""
    await smart_edit(
        call,
        f"✅ <b>Проверка завершена!</b>\n\n🟢 Живых: <b>{alive}</b>\n🔴 Удалено невалидных: <b>{dead}</b>{extra}",
        admin_stock_menu_kb(),
    )


# ==============================================================================
# 5. КАРТИНКИ ЭКРАНОВ (6 СЛАЙДОВ)
# ==============================================================================


@router.callback_query(F.data.startswith("adm_photo:"), StateFilter("*"))
async def cb_photo_slide_view(
    call: CallbackQuery, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await state.clear()
    await call.answer()
    slide_key = call.data.split(":")[1]
    label = PHOTO_SLIDES.get(slide_key)
    if not label:
        return
    current_photo = await db.get_bot_setting(bot_info.db_id, slide_key, "")
    status = "✅ Фото установлено" if current_photo else "❌ Фото не задано"
    await smart_edit(
        call,
        f"🖼 <b>Экран: {label}</b>\n\nСтатус: {status}",
        admin_photo_slide_kb(slide_key, bool(current_photo)),
        photo=current_photo or None,
    )


@router.callback_query(F.data.startswith("adm_photo_set:"), StateFilter("*"))
async def cb_photo_slide_set(
    call: CallbackQuery, state: FSMContext, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    slide_key = call.data.split(":")[1]
    label = PHOTO_SLIDES.get(slide_key, slide_key)
    await state.set_state(AdminStates.upload_slide_photo)
    await state.update_data(slide_key=slide_key)
    await smart_edit(
        call,
        f"📸 Отправьте картинку (сжатым фото) для экрана <b>{label}</b>:",
        admin_cancel_kb("adm_photos_menu"),
    )


@router.message(AdminStates.upload_slide_photo)
async def msg_upload_slide_photo(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    if not message.photo:
        await message.answer(
            "❌ Отправьте именно сжатое изображение (фото, не файлом), или нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_photos_menu"),
        )
        return

    data = await state.get_data()
    slide_key = str(data.get("slide_key") or "")
    label = PHOTO_SLIDES.get(slide_key, slide_key)
    await state.clear()

    fid = message.photo[-1].file_id
    await db.set_bot_setting(bot_info.db_id, slide_key, fid)
    photos = await db.get_bot_photos(bot_info.db_id)
    await message.answer(
        f"✅ Картинка для экрана <b>{label}</b> сохранена!",
        reply_markup=admin_photos_kb(photos),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_photo_del:"), StateFilter("*"))
async def cb_photo_slide_del(
    call: CallbackQuery, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    slide_key = call.data.split(":")[1]
    await db.set_bot_setting(bot_info.db_id, slide_key, "")
    await call.answer("🗑 Фото удалено.")
    photos = await db.get_bot_photos(bot_info.db_id)
    await smart_edit(call, "✅ Фото удалено. Выберите экран:", admin_photos_kb(photos))


# ==============================================================================
# 6. РЕКВИЗИТЫ И ССЫЛКИ
# ==============================================================================


@router.callback_query(F.data.startswith("adm_req:"), StateFilter("*"))
async def cb_edit_req(call: CallbackQuery, state: FSMContext, is_bot_admin: bool) -> None:
    if not is_bot_admin:
        return
    await call.answer()
    key = call.data.split(":")[1]
    labels = {
        "sbp_bank": "название банка для СБП",
        "sbp_phone": "номер телефона для СБП",
        "sbp_receiver": "имя получателя (например: Иван И.)",
        "crypto_wallet": "адрес криптокошелька (или «-» чтобы скрыть)",
        "support_username": "юзернейм поддержки без @ (или «-» чтобы скрыть)",
        "reviews_url": "ссылку на пост/канал с отзывами https://t.me/... (или «-» чтобы скрыть)",
    }
    await state.set_state(AdminStates.edit_requisite)
    await state.update_data(req_key=key)
    await smart_edit(
        call,
        f"✏️ Введите {labels.get(key, key)}:",
        admin_cancel_kb("adm_reqs_menu"),
    )


@router.message(AdminStates.edit_requisite)
async def msg_save_req(
    message: Message, state: FSMContext, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    val = (message.text or "").strip()
    if not val:
        await message.answer(
            "❌ Введите текстовое значение (или «-» чтобы очистить):",
            reply_markup=admin_cancel_kb("adm_reqs_menu"),
        )
        return
    data = await state.get_data()
    key = data["req_key"]
    await state.clear()

    if val == "-" and key in ("crypto_wallet", "support_username", "reviews_url"):
        val = ""
    elif key == "support_username":
        val = val.lstrip("@")
    await db.set_bot_setting(bot_info.db_id, key, val)
    await message.answer(
        "✅ Сохранено!\n\n" + await _requisites_text(bot_info.db_id),
        reply_markup=admin_requisites_kb(),
        parse_mode="HTML",
    )


# ==============================================================================
# 7. ПАРТНЁРСКИЕ БОТЫ (SUPER-ADMIN)
# ==============================================================================


@router.callback_query(F.data == "adm_partner_add", StateFilter("*"))
async def cb_partner_add(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.partner_name)
    await smart_edit(
        call,
        "🤝 <b>Добавление партнёрского бота (шаг 1/4)</b>\n\nВведите название бота (для вас в списке):",
        admin_cancel_kb("adm_partners_menu"),
    )


@router.message(AdminStates.partner_name)
async def msg_partner_name(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    name = (message.text or "").strip()
    if not name or len(name) > 50:
        await message.answer(
            "❌ Введите название до 50 символов:",
            reply_markup=admin_cancel_kb("adm_partners_menu"),
        )
        return
    await state.update_data(p_name=name)
    await state.set_state(AdminStates.partner_token)
    await message.answer(
        f"🔑 <b>Шаг 2/4 — Токен бота «{name}»</b>\n\nОтправьте токен от @BotFather:",
        reply_markup=admin_cancel_kb("adm_partners_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.partner_token)
async def msg_partner_token(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    token = (message.text or "").strip()
    wait_msg = await message.answer("⏳ Проверяю токен в Telegram...")
    ok, tg_id, uname, err = await bot_manager.validate_token(token)
    if not ok:
        await wait_msg.edit_text(
            f"❌ {err}\n\nОтправьте корректный токен или нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_partners_menu"),
        )
        return

    await state.update_data(p_token=token, p_tg_id=tg_id, p_username=uname)
    await state.set_state(AdminStates.partner_owner_id)
    await wait_msg.edit_text(
        f"✅ <b>Бот найден по токену: @{uname}!</b>\n\n"
        f"👤 <b>Шаг 3/4:</b> Введите числовой Telegram ID админа (партнёра):",
        reply_markup=admin_cancel_kb("adm_partners_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.partner_owner_id)
async def msg_partner_owner_id(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "❌ Введите корректный числовой Telegram ID:",
            reply_markup=admin_cancel_kb("adm_partners_menu"),
        )
        return
    await state.update_data(p_owner_id=int(raw))
    await state.set_state(AdminStates.partner_percent)
    await message.answer(
        "💰 <b>Шаг 4/4 — Процент партнёра</b>\n\n"
        "Введите процент, который партнёр оставляет себе с каждой оплаты (например: <code>80</code> — тогда 20% будут капать вам в долг):",
        reply_markup=admin_cancel_kb("adm_partners_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.partner_percent)
async def msg_partner_percent(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    raw = (message.text or "").replace("%", "").replace(",", ".").strip()
    try:
        pct = round(float(raw), 2)
        if pct < 0 or pct > 100:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите число от 0 до 100:",
            reply_markup=admin_cancel_kb("adm_partners_menu"),
        )
        return

    data = await state.get_data()
    await state.clear()

    try:
        new_id = await db.add_partner_bot(
            name=data["p_name"],
            token=data["p_token"],
            tg_bot_id=data["p_tg_id"],
            username=data["p_username"],
            owner_id=data["p_owner_id"],
            partner_percent=pct,
        )
    except Exception as e:
        await message.answer(
            f"❌ Ошибка добавления (возможно, этот токен уже добавлен): {e}",
            reply_markup=admin_partners_menu_kb(await db.list_bots(only_partners=True)),
        )
        return

    row = await db.get_bot_by_id(new_id)
    started = await bot_manager.start_bot_from_row(row) if row else False
    owner_pct = round(100.0 - pct, 2)
    status_str = "🟢 Запущен и готов к работе!" if started else "⚠️ Добавлен, но не удалось запустить polling."

    partners = await db.list_bots(only_partners=True)
    await message.answer(
        f"✅ <b>Партнёрский бот успешно подключён!</b>\n\n"
        f"🤖 Бот: <b>{data['p_name']}</b> (@{data['p_username']})\n"
        f"👤 Админ партнёра: <code>{data['p_owner_id']}</code>\n"
        f"💼 Условия: партнёру <b>{pct:g}%</b> | вам в долг <b>{owner_pct:g}%</b>\n"
        f"📡 Статус: {status_str}\n\n"
        f"<i>Партнёр может написать /start своему боту @{data['p_username']} — у него сразу откроется его админ-панель!</i>",
        reply_markup=admin_partners_menu_kb(partners),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_partner_view:"), StateFilter("*"))
async def cb_partner_view(
    call: CallbackQuery, state: FSMContext, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    await state.clear()
    await call.answer()
    pid = int(call.data.split(":")[1])
    p = await db.get_bot_by_id(pid)
    if not p:
        await smart_edit(call, "❌ Бот не найден.", admin_partners_menu_kb(await db.list_bots(only_partners=True)))
        return

    stats = await db.get_bot_detailed_stats(pid)
    status_str = "🟢 Работает" if p["is_active"] else "⏸ Приостановлен"
    header = (
        f"🤖 <b>{p['name']}</b> (@{p['username']})\n"
        f"👤 ID админа: <code>{p['owner_id']}</code> | {status_str}\n\n"
    )
    text = header + _format_bot_stats(p["name"], stats, is_partner=True)
    await smart_edit(call, text, admin_partner_manage_kb(pid, bool(p["is_active"])))


@router.callback_query(F.data.startswith("adm_partner_paid:"), StateFilter("*"))
async def cb_partner_paid(
    call: CallbackQuery, state: FSMContext, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    pid = int(call.data.split(":")[1])
    cleared = await db.mark_partner_debt_paid(pid)
    await call.answer(f"✅ Долг сброшен ({cleared:g} ₽ отмечено как оплачено)!", show_alert=True)
    await cb_partner_view(call, state, is_super_admin)


@router.callback_query(F.data.startswith("adm_partner_pct:"), StateFilter("*"))
async def cb_partner_pct(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    pid = int(call.data.split(":")[1])
    await state.set_state(AdminStates.partner_edit_percent)
    await state.update_data(edit_pid=pid)
    await smart_edit(
        call,
        "✏️ Введите новый процент партнёра (от 0 до 100):",
        admin_cancel_kb(f"adm_partner_view:{pid}"),
    )


@router.message(AdminStates.partner_edit_percent)
async def msg_partner_edit_pct(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    data = await state.get_data()
    pid = int(data["edit_pid"])
    raw = (message.text or "").replace("%", "").replace(",", ".").strip()
    try:
        pct = round(float(raw), 2)
        if pct < 0 or pct > 100:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите число от 0 до 100:",
            reply_markup=admin_cancel_kb(f"adm_partner_view:{pid}"),
        )
        return

    await state.clear()
    await db.update_partner_percent(pid, pct)
    row = await db.get_bot_by_id(pid)
    if row:
        bot_manager.update_cached_info(row)
    await message.answer(
        f"✅ Процент партнёра обновлён: <b>{pct:g}%</b>",
        reply_markup=admin_partner_manage_kb(pid, bool(row["is_active"]) if row else True),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_partner_toggle:"), StateFilter("*"))
async def cb_partner_toggle(
    call: CallbackQuery, state: FSMContext, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    pid = int(call.data.split(":")[1])
    row = await db.get_bot_by_id(pid)
    if not row:
        return
    new_active = not bool(row["is_active"])
    await db.set_bot_active(pid, new_active)
    if new_active:
        row["is_active"] = 1
        await bot_manager.start_bot_from_row(row)
        await call.answer("▶️ Бот включён!")
    else:
        await bot_manager.stop_bot(pid)
        await call.answer("⏸ Бот приостановлен!")
    await cb_partner_view(call, state, is_super_admin)


@router.callback_query(F.data.startswith("adm_partner_del_ask:"), StateFilter("*"))
async def cb_partner_del_ask(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    pid = int(call.data.split(":")[1])
    p = await db.get_bot_by_id(pid)
    if not p:
        return
    await smart_edit(
        call,
        f"⚠️ Удалить партнёрского бота <b>{p['name']}</b> (@{p['username']}) и все его данные?",
        admin_partner_del_confirm_kb(pid),
    )


@router.callback_query(F.data.startswith("adm_partner_del_yes:"), StateFilter("*"))
async def cb_partner_del_yes(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    pid = int(call.data.split(":")[1])
    await bot_manager.stop_bot(pid)
    await db.delete_partner_bot(pid)
    await call.answer("🗑 Партнёрский бот удалён.")
    partners = await db.list_bots(only_partners=True)
    await smart_edit(call, "✅ Партнёрский бот удалён.", admin_partners_menu_kb(partners))


# ==============================================================================
# 8. УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ (SUPER-ADMIN, ВЕЗДЕ КНОПКА ОТМЕНЫ!)
# ==============================================================================


@router.callback_query(F.data == "adm_user_balance", StateFilter("*"))
async def cb_user_balance(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.user_balance_id)
    await smart_edit(
        call,
        "💰 Введите числовой Telegram ID пользователя:",
        admin_cancel_kb("adm_users_menu"),
    )


@router.message(AdminStates.user_balance_id)
async def msg_user_balance_id(
    message: Message, state: FSMContext, bot_info: BotInfo, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    if not message.text or not message.text.strip().isdigit():
        await message.answer(
            "❌ Введите корректный числовой ID:",
            reply_markup=admin_cancel_kb("adm_users_menu"),
        )
        return
    uid = int(message.text.strip())
    u = await db.get_or_create_user(bot_info.db_id, uid)
    await state.update_data(target_uid=uid)
    await state.set_state(AdminStates.user_balance_delta)
    await message.answer(
        f"Пользователь <code>{uid}</code>\nТекущий баланс: <b>{u['balance']:g} ₽</b>\n\n"
        f"Введите сумму изменения (например: <code>100</code> или <code>-50</code>):",
        reply_markup=admin_cancel_kb("adm_users_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.user_balance_delta)
async def msg_user_balance_delta(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        delta = round(float(raw), 2)
    except ValueError:
        await message.answer(
            "❌ Введите число (например: 100 или -50):",
            reply_markup=admin_cancel_kb("adm_users_menu"),
        )
        return

    data = await state.get_data()
    uid = int(data["target_uid"])
    await state.clear()
    new_bal = await db.add_balance(bot_info.db_id, uid, delta)

    try:
        sign = "+" if delta >= 0 else ""
        await bot.send_message(
            uid,
            f"💰 Администратор изменил ваш баланс на <b>{sign}{delta:g} ₽</b>.\n"
            f"Текущий баланс: <b>{new_bal:g} ₽</b>",
            parse_mode="HTML",
        )
    except Exception:
        pass

    await message.answer(
        f"✅ Баланс пользователя <code>{uid}</code> обновлён: <b>{new_bal:g} ₽</b>",
        reply_markup=admin_users_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_user_ban", StateFilter("*"))
async def cb_user_ban(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.user_ban_id)
    await smart_edit(
        call,
        "🚫 Введите числовой ID пользователя для бана / разбана:",
        admin_cancel_kb("adm_users_menu"),
    )


@router.message(AdminStates.user_ban_id)
async def msg_user_ban_id(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    if not message.text or not message.text.strip().isdigit():
        await message.answer(
            "❌ Введите корректный числовой ID:",
            reply_markup=admin_cancel_kb("adm_users_menu"),
        )
        return
    uid = int(message.text.strip())
    await state.clear()
    u = await db.get_or_create_user(bot_info.db_id, uid)
    new_ban = not bool(u["is_banned"])
    await db.set_user_ban(bot_info.db_id, uid, new_ban)

    try:
        if new_ban:
            await bot.send_message(uid, "🚫 Вы заблокированы администратором.")
        else:
            await bot.send_message(uid, "✅ Ваша блокировка снята администратором.")
    except Exception:
        pass

    status_text = "забанен 🚫" if new_ban else "разбанен ✅"
    await message.answer(
        f"Пользователь <code>{uid}</code> {status_text}.",
        reply_markup=admin_users_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_user_stats", StateFilter("*"))
async def cb_user_stats(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.user_stats_id)
    await smart_edit(
        call,
        "📊 Введите числовой ID пользователя:",
        admin_cancel_kb("adm_users_menu"),
    )


@router.message(AdminStates.user_stats_id)
async def msg_user_stats_id(
    message: Message, state: FSMContext, bot_info: BotInfo, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    if not message.text or not message.text.strip().isdigit():
        await message.answer(
            "❌ Введите корректный числовой ID:",
            reply_markup=admin_cancel_kb("adm_users_menu"),
        )
        return
    uid = int(message.text.strip())
    await state.clear()
    u = await db.get_user(bot_info.db_id, uid)
    if not u:
        await message.answer("❌ Пользователь не найден.", reply_markup=admin_users_menu_kb())
        return
    refs = await db.get_referrals_count(bot_info.db_id, uid)
    orders = await db.get_user_orders(bot_info.db_id, uid, limit=5)
    lines = [
        f"📊 <b>Статистика пользователя <code>{uid}</code></b>\n",
        f"👤 Юзернейм: @{u['username']}" if u.get("username") else "👤 Юзернейм: не указан",
        f"💰 Баланс: <b>{u['balance']:g} ₽</b>",
        f"🛒 Покупок: <b>{u['bought_count']}</b>",
        f"👥 Рефералов: <b>{refs}</b>",
        f"🚫 Статус: {'Забанен' if u['is_banned'] else 'Активен'}",
    ]
    if orders:
        lines.append("\n<b>Последние покупки:</b>")
        for i, o in enumerate(orders, 1):
            lines.append(
                f"{i}. {o['country_flag']} {o['country_name']} | <code>{o['phone']}</code> | {o['sold_price']:g} ₽"
            )
    await message.answer("\n".join(lines), reply_markup=admin_users_menu_kb(), parse_mode="HTML")


# ==============================================================================
# 9. РАССЫЛКА
# ==============================================================================


@router.callback_query(F.data.startswith("adm_bc_toggle:"), StateFilter("*"))
async def cb_bc_toggle(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    bid = int(call.data.split(":")[1])
    data = await state.get_data()
    selected = set(data.get("bc_bot_ids") or [])
    if bid in selected:
        selected.remove(bid)
    else:
        selected.add(bid)
    await state.update_data(bc_bot_ids=list(selected))
    bots = await db.list_bots(only_active=True)
    await smart_edit(
        call,
        "📣 <b>Выберите ботов, по которым запустить рассылку:</b>",
        admin_broadcast_bots_kb(bots, selected),
    )


@router.callback_query(F.data == "adm_bc_all", StateFilter("*"))
async def cb_bc_all(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    bots = await db.list_bots(only_active=True)
    selected = {int(b["id"]) for b in bots}
    await state.update_data(bc_bot_ids=list(selected))
    await smart_edit(
        call,
        "📣 <b>Выберите ботов, по которым запустить рассылку:</b>",
        admin_broadcast_bots_kb(bots, selected),
    )


@router.callback_query(F.data == "adm_bc_next", StateFilter("*"))
async def cb_bc_next(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    data = await state.get_data()
    selected = data.get("bc_bot_ids") or []
    if not selected:
        await call.answer("❌ Выберите хотя бы одного бота!", show_alert=True)
        return
    await call.answer()
    await state.set_state(AdminStates.broadcast_content)
    await smart_edit(
        call,
        f"📣 Выбрано ботов: <b>{len(selected)}</b>\n\n"
        f"Теперь отправьте сообщение для рассылки (текст или фото с подписью):",
        admin_cancel_kb("adm_cancel_any"),
    )


@router.message(AdminStates.broadcast_content)
async def msg_broadcast_send(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo, is_bot_admin: bool
) -> None:
    if not is_bot_admin:
        return
    if not (message.text or message.photo):
        await message.answer(
            "❌ Отправьте текст или фото с подписью, либо нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_cancel_any"),
        )
        return

    data = await state.get_data()
    target_bot_ids: list[int] = data.get("bc_bot_ids") or [bot_info.db_id]
    await state.clear()

    photo_bytes: bytes | None = None
    caption_html = message.html_text if message.caption else ""
    text_html = message.html_text if message.text else ""
    if message.photo:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "bc.jpg"
            await bot.download(message.photo[-1], destination=p)
            photo_bytes = p.read_bytes()

    status_msg = await message.answer(f"📤 Запускаю рассылку по ботам ({len(target_bot_ids)} шт.)...")
    total_ok = 0
    total_fail = 0
    total_users = 0

    for bid in target_bot_ids:
        target_bot = bot_manager.get_running_bot(bid)
        if target_bot is None:
            continue
        users = await db.get_all_user_ids(bid)
        total_users += len(users)
        cached_photo_fid: str | None = None

        for uid in users:
            try:
                if photo_bytes is not None:
                    if cached_photo_fid:
                        await target_bot.send_photo(
                            uid, photo=cached_photo_fid, caption=caption_html, parse_mode="HTML"
                        )
                    else:
                        from aiogram.types import BufferedInputFile

                        sent = await target_bot.send_photo(
                            uid,
                            photo=BufferedInputFile(photo_bytes, filename="broadcast.jpg"),
                            caption=caption_html,
                            parse_mode="HTML",
                        )
                        if sent.photo:
                            cached_photo_fid = sent.photo[-1].file_id
                elif bid == bot_info.db_id:
                    await target_bot.copy_message(
                        chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id
                    )
                else:
                    await target_bot.send_message(uid, text_html, parse_mode="HTML")
                total_ok += 1
            except Exception:
                total_fail += 1
            await asyncio.sleep(0.05)

    await status_msg.edit_text(
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"🤖 Ботов: <b>{len(target_bot_ids)}</b>\n"
        f"👥 Всего получателей: <b>{total_users}</b>\n"
        f"✅ Доставлено: <b>{total_ok}</b>\n"
        f"❌ Ошибок: <b>{total_fail}</b>",
        parse_mode="HTML",
    )


# ==============================================================================
# 10. КАНАЛЫ ПОДПИСКИ (SUPER-ADMIN)
# ==============================================================================


@router.callback_query(F.data == "adm_add_ch", StateFilter("*"))
async def cb_add_ch(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.add_channel)
    await smart_edit(
        call,
        "📢 Добавьте бота администратором в канал, затем <b>перешлите любое сообщение</b> из него или введите его ID (<code>-100...</code>):",
        admin_cancel_kb("adm_ch_list"),
    )


@router.message(AdminStates.add_channel)
async def msg_add_ch(
    message: Message, state: FSMContext, bot: Bot, bot_info: BotInfo, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    try:
        if message.forward_from_chat:
            ch_id = message.forward_from_chat.id
        elif message.text and message.text.strip().startswith("-100"):
            ch_id = int(message.text.strip())
        else:
            await message.answer(
                "❌ Перешлите сообщение из канала или введите ID вида `-100...`:",
                reply_markup=admin_cancel_kb("adm_ch_list"),
            )
            return

        me = await bot.get_me()
        member = await bot.get_chat_member(ch_id, me.id)
        if member.status not in ("administrator", "creator"):
            await message.answer(
                "❌ Бот должен быть администратором этого канала.",
                reply_markup=admin_cancel_kb("adm_ch_list"),
            )
            return

        chat = await bot.get_chat(ch_id)
        if chat.username:
            url = f"https://t.me/{chat.username}"
        elif chat.invite_link:
            url = chat.invite_link
        else:
            url = (await bot.create_chat_invite_link(ch_id)).invite_link

        await state.clear()
        await db.add_channel(ch_id, chat.title or str(ch_id), url, bot_ids=[bot_info.db_id])
        bots = await db.list_bots()
        enabled = await db.get_bot_ids_for_channel(ch_id)
        await message.answer(
            f"✅ Канал <b>{chat.title}</b> добавлен!\n\n"
            f"Выберите, в каких ботах этот канал будет обязателен для подписки:",
            reply_markup=admin_channel_bots_kb(ch_id, bots, enabled),
            parse_mode="HTML",
        )
    except Exception as e:
        await message.answer(
            f"❌ Ошибка добавления канала: {e}",
            reply_markup=admin_cancel_kb("adm_ch_list"),
        )


@router.callback_query(F.data.startswith("adm_ch_cfg:"), StateFilter("*"))
async def cb_ch_cfg(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    ch_id = int(call.data.split(":")[1])
    bots = await db.list_bots()
    enabled = await db.get_bot_ids_for_channel(ch_id)
    await smart_edit(
        call,
        f"📢 <b>Настройка канала <code>{ch_id}</code></b>\n\n"
        "Включите/выключите ботов, в которых требуется подписка на этот канал:",
        admin_channel_bots_kb(ch_id, bots, enabled),
    )


@router.callback_query(F.data.startswith("adm_ch_toggle:"), StateFilter("*"))
async def cb_ch_toggle(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    parts = call.data.split(":")
    ch_id, bid = int(parts[1]), int(parts[2])
    now_on = await db.toggle_channel_for_bot(ch_id, bid)
    await call.answer("✅ Включено" if now_on else "⬜ Выключено")
    bots = await db.list_bots()
    enabled = await db.get_bot_ids_for_channel(ch_id)
    await smart_edit(
        call,
        f"📢 <b>Настройка канала <code>{ch_id}</code></b>\n\n"
        "Включите/выключите ботов, в которых требуется подписка на этот канал:",
        admin_channel_bots_kb(ch_id, bots, enabled),
    )


@router.callback_query(F.data.startswith("adm_del_ch:"), StateFilter("*"))
async def cb_del_ch(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    ch_id = int(call.data.split(":")[1])
    await db.delete_channel(ch_id)
    await call.answer("🗑 Канал удалён.")
    channels = await db.get_channels()
    await smart_edit(call, "📢 <b>Обязательная подписка</b>", admin_channels_menu_kb(channels))


# ==============================================================================
# 11. VPN / ПРОКСИ И ПЕРСОНАЛЬНЫЙ API ID/HASH (SUPER-ADMIN)
# ==============================================================================


@router.callback_query(F.data == "adm_vpn_add", StateFilter("*"))
async def cb_vpn_add(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.add_vpn_keys)
    await smart_edit(
        call,
        "➕ <b>Загрузка прокси / VPN</b>\n\n"
        "Отправьте список `socks5://user:pass@ip:port` / `http://...` прокси (на Railway работают сразу!) "
        "или ключи/подписку Happ, либо `.txt` файл:",
        admin_cancel_kb("adm_vpn_menu"),
    )


@router.message(AdminStates.add_vpn_keys)
async def msg_vpn_add_input(
    message: Message, state: FSMContext, bot: Bot, is_super_admin: bool
) -> None:
    if not is_super_admin:
        return
    raw_text = ""
    if message.document:
        with tempfile.TemporaryDirectory() as tmpdir:
            dst = Path(tmpdir) / (message.document.file_name or "keys.txt")
            await bot.download(message.document, destination=dst)
            raw_text = dst.read_text(encoding="utf-8", errors="ignore")
    elif message.text:
        raw_text = message.text
    else:
        await message.answer(
            "❌ Отправьте текст или .txt файл:",
            reply_markup=admin_cancel_kb("adm_vpn_menu"),
        )
        return

    wait_msg = await message.answer("⏳ Разбираю ключи...")
    servers, err = await fetch_subscription_or_parse(raw_text)
    if err:
        await wait_msg.edit_text(f"❌ {err}", reply_markup=admin_cancel_kb("adm_vpn_menu"))
        return

    await state.clear()
    added, dupes = await db.add_vpn_servers(servers)
    await wait_msg.edit_text(
        f"✅ Загружено новых: <b>{added}</b> | Дублей: <b>{dupes}</b>",
        reply_markup=admin_vpn_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_set_api", StateFilter("*"))
async def cb_set_api(call: CallbackQuery, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await state.set_state(AdminStates.set_api_id)
    await smart_edit(
        call,
        "🔑 <b>Персональный API ID / API Hash (максимальная защита от вылетов)</b>\n\n"
        "Создайте бесплатное приложение на https://my.telegram.org/apps и введите числовой <b>App api_id</b>\n"
        "<i>(или отправьте «-», чтобы сбросить на стандартный Telegram Desktop 2040)</i>:",
        admin_cancel_kb("adm_vpn_menu"),
    )


@router.message(AdminStates.set_api_id)
async def msg_set_api_id(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    val = (message.text or "").strip()
    if val == "-":
        await state.clear()
        await db.set_setting("custom_api_id", "")
        await db.set_setting("custom_api_hash", "")
        await message.answer(
            "✅ Сброшено на стандартный Telegram Desktop (2040).\n\n" + await _vpn_menu_text(),
            reply_markup=admin_vpn_menu_kb(),
            parse_mode="HTML",
        )
        return
    if not val.isdigit() or int(val) <= 0:
        await message.answer(
            "❌ Введите числовой `api_id` (или «-» для сброса):",
            reply_markup=admin_cancel_kb("adm_vpn_menu"),
        )
        return
    await state.update_data(new_api_id=val)
    await state.set_state(AdminStates.set_api_hash)
    await message.answer(
        "🔑 Теперь отправьте <b>App api_hash</b> (32 символа):",
        reply_markup=admin_cancel_kb("adm_vpn_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.set_api_hash)
async def msg_set_api_hash(message: Message, state: FSMContext, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    val = (message.text or "").strip()
    if len(val) < 16:
        await message.answer(
            "❌ Некорректный `api_hash` (должен быть 32 символа). Введите ещё раз:",
            reply_markup=admin_cancel_kb("adm_vpn_menu"),
        )
        return
    data = await state.get_data()
    await state.clear()
    await db.set_setting("custom_api_id", str(data["new_api_id"]))
    await db.set_setting("custom_api_hash", val)
    await message.answer(
        "✅ Персональные `api_id` и `api_hash` сохранены!\n\n" + await _vpn_menu_text(),
        reply_markup=admin_vpn_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_vpn_list", StateFilter("*"))
async def cb_vpn_list(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    servers = await db.list_vpn_servers()
    if not servers:
        await smart_edit(call, "📋 Список VPN пуст.", admin_vpn_menu_kb())
        return
    await smart_edit(
        call,
        f"📋 <b>Серверы ({len(servers)} шт.)</b> — нажмите чтобы удалить:",
        admin_vpn_list_kb(servers),
    )


@router.callback_query(F.data.startswith("adm_vpn_del:"), StateFilter("*"))
async def cb_vpn_del_one(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    srv_id = int(call.data.split(":")[1])
    await db.delete_vpn_server(srv_id)
    await call.answer("🗑 Сервер удалён.")
    servers = await db.list_vpn_servers()
    if not servers:
        await smart_edit(call, "📋 Все серверы удалены.", admin_vpn_menu_kb())
    else:
        await smart_edit(call, f"📋 <b>Серверы ({len(servers)} шт.)</b>:", admin_vpn_list_kb(servers))


@router.callback_query(F.data == "adm_vpn_del_all_ask", StateFilter("*"))
async def cb_vpn_del_all_ask(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    await call.answer()
    await smart_edit(call, "⚠️ Удалить все VPN-серверы?", admin_vpn_del_all_confirm_kb())


@router.callback_query(F.data == "adm_vpn_del_all_yes", StateFilter("*"))
async def cb_vpn_del_all_yes(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    cnt = await db.delete_all_vpn_servers()
    await call.answer(f"🗑 Удалено: {cnt}")
    await smart_edit(call, f"✅ Удалено серверов: <b>{cnt}</b>.", admin_vpn_menu_kb())


@router.callback_query(F.data == "adm_vpn_check", StateFilter("*"))
async def cb_vpn_check_all(call: CallbackQuery, is_super_admin: bool) -> None:
    if not is_super_admin:
        return
    servers = await db.list_vpn_servers()
    if not servers:
        await call.answer("Список VPN пуст!", show_alert=True)
        return
    await call.answer("🧪 Проверяю...")
    await smart_edit(call, f"🧪 Проверяю серверы ({len(servers)} шт.)...", None)
    alive = 0
    removed = 0
    for srv in servers:
        ok, _ = await vpn_manager.test_single_server(srv)
        if ok:
            alive += 1
        else:
            await db.delete_vpn_server(int(srv["id"]))
            removed += 1
    await smart_edit(
        call,
        f"✅ Проверка завершена!\n🟢 Рабочих: <b>{alive}</b>\n🗑 Удалено: <b>{removed}</b>",
        admin_vpn_menu_kb(),
    )

from typing import Any
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import PRIVACY_URL, REVIEWS_URL, SUPPORT_USERNAME, TERMS_URL


def admin_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📦 Товары и страны"), KeyboardButton(text="➕ Загрузить аккаунт")],
            [KeyboardButton(text="🌐 VPN / Прокси"), KeyboardButton(text="💳 Реквизиты оплаты")],
            [KeyboardButton(text="👥 Пользователи"), KeyboardButton(text="📣 Рассылка")],
            [KeyboardButton(text="📊 Статистика"), KeyboardButton(text="📢 Каналы подписки")],
            [KeyboardButton(text="🖼 ID фото")],
        ],
        resize_keyboard=True,
    )


def welcome_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Открыть главное меню", callback_data="main_menu")
    return kb.as_markup()


def main_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="🛒 Купить аккаунт", callback_data="shop"),
        InlineKeyboardButton(text="📦 Мои покупки", callback_data="my_orders"),
    )
    kb.row(
        InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
        InlineKeyboardButton(text="💰 Пополнить баланс", callback_data="deposit"),
    )
    links_row = []
    if REVIEWS_URL:
        links_row.append(InlineKeyboardButton(text="💬 Отзывы", url=REVIEWS_URL))
    if SUPPORT_USERNAME:
        links_row.append(
            InlineKeyboardButton(text="❓ Помощь", url=f"https://t.me/{SUPPORT_USERNAME}")
        )
    if links_row:
        kb.row(*links_row)

    legal_row = []
    if TERMS_URL:
        legal_row.append(InlineKeyboardButton(text="📜 Соглашение", url=TERMS_URL))
    if PRIVACY_URL:
        legal_row.append(InlineKeyboardButton(text="🔒 Конфиденциальность", url=PRIVACY_URL))
    if legal_row:
        kb.row(*legal_row)

    return kb.as_markup()


def back_to_main_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Главное меню", callback_data="main_menu")
    return kb.as_markup()


def profile_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="💰 Пополнить баланс", callback_data="deposit"))
    kb.row(InlineKeyboardButton(text="📦 Мои покупки", callback_data="my_orders"))
    kb.row(InlineKeyboardButton(text="⬅️ Главное меню", callback_data="main_menu"))
    return kb.as_markup()


def force_subscribe_kb(channels: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ch in channels:
        kb.row(InlineKeyboardButton(text=f"📢 {ch['channel_name']}", url=ch["channel_url"]))
    kb.row(InlineKeyboardButton(text="✅ Я подписался", callback_data="check_subscription"))
    return kb.as_markup()


# ---------------- SHOP ----------------


def shop_countries_kb(countries: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in countries:
        price_str = f"{c['price']:g}"
        kb.row(
            InlineKeyboardButton(
                text=f"{c['flag']} {c['name']} — {price_str} ₽ ({c['stock']} шт.)",
                callback_data=f"country:{c['id']}",
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Главное меню", callback_data="main_menu"))
    return kb.as_markup()


def country_buy_kb(country_id: int, price: float) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=f"🛒 Купить за {price:g} ₽", callback_data=f"buy:{country_id}"
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ К странам", callback_data="shop"))
    return kb.as_markup()


def insufficient_balance_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="💰 Пополнить баланс", callback_data="deposit"))
    kb.row(InlineKeyboardButton(text="⬅️ Главное меню", callback_data="main_menu"))
    return kb.as_markup()


def order_actions_kb(account_id: int, session_closed: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if not session_closed:
        kb.row(
            InlineKeyboardButton(
                text="📩 Получить код входа", callback_data=f"order_code:{account_id}"
            )
        )
        kb.row(
            InlineKeyboardButton(
                text="📦 Скачать .session", callback_data=f"order_session:{account_id}"
            )
        )
        kb.row(
            InlineKeyboardButton(
                text="🚪 Удалить бота с аккаунта", callback_data=f"order_logout_ask:{account_id}"
            )
        )
    kb.row(
        InlineKeyboardButton(text="📦 Мои покупки", callback_data="my_orders"),
        InlineKeyboardButton(text="⬅️ Меню", callback_data="main_menu"),
    )
    return kb.as_markup()


def order_code_kb(account_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="🔄 Обновить коды", callback_data=f"order_code:{account_id}"
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="🚪 Удалить бота с аккаунта", callback_data=f"order_logout_ask:{account_id}"
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="⬅️ К заказу", callback_data=f"order_view:{account_id}"
        )
    )
    return kb.as_markup()


def order_logout_confirm_kb(account_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="✅ Да, выйти и удалить сессию",
            callback_data=f"order_logout_confirm:{account_id}",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="❌ Отмена", callback_data=f"order_view:{account_id}"
        )
    )
    return kb.as_markup()


def my_orders_kb(orders: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for o in orders:
        status_icon = "🔒" if o["session_closed"] else "🟢"
        kb.row(
            InlineKeyboardButton(
                text=f"{status_icon} {o['country_flag']} {o['phone']} ({o['country_name']})",
                callback_data=f"order_view:{o['id']}",
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Главное меню", callback_data="main_menu"))
    return kb.as_markup()


# ---------------- PAYMENTS ----------------


def deposit_amounts_kb(min_deposit: float) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="50 ₽", callback_data="dep_amt:50"),
        InlineKeyboardButton(text="100 ₽", callback_data="dep_amt:100"),
    )
    kb.row(
        InlineKeyboardButton(text="300 ₽", callback_data="dep_amt:300"),
        InlineKeyboardButton(text="500 ₽", callback_data="dep_amt:500"),
    )
    kb.row(
        InlineKeyboardButton(text="1000 ₽", callback_data="dep_amt:1000"),
        InlineKeyboardButton(
            text=f"📝 Своя (от {min_deposit:g} ₽)", callback_data="dep_amt:custom"
        ),
    )
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data="profile"))
    return kb.as_markup()


def payment_methods_kb(has_crypto: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🏦 СБП (по номеру телефона)", callback_data="pay_method:sbp"))
    if has_crypto:
        kb.row(
            InlineKeyboardButton(text="💎 TON", callback_data="pay_method:ton"),
            InlineKeyboardButton(text="💵 USDT", callback_data="pay_method:usdt"),
        )
    kb.row(InlineKeyboardButton(text="⬅️ Изменить сумму", callback_data="deposit"))
    return kb.as_markup()


def confirm_paid_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✅ Я оплатил(-а), отправить чек", callback_data="dep_send_receipt"))
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="deposit"))
    return kb.as_markup()


def admin_deposit_review_kb(deposit_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Зачислить", callback_data=f"dep_approve:{deposit_id}"),
        InlineKeyboardButton(text="🚫 Отклонить", callback_data=f"dep_reject:{deposit_id}"),
    )
    return kb.as_markup()


# ---------------- ADMIN ----------------


def admin_stock_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Добавить страну", callback_data="adm_add_country"))
    kb.row(InlineKeyboardButton(text="🌍 Список стран / цены / удаление", callback_data="adm_list_countries"))
    kb.row(InlineKeyboardButton(text="📤 Загрузить аккаунты", callback_data="adm_add_acc_menu"))
    kb.row(InlineKeyboardButton(text="🔍 Проверить валидность всех акков", callback_data="adm_check_all"))
    return kb.as_markup()


def admin_countries_kb(countries: list[dict[str, Any]], action_prefix: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in countries:
        kb.row(
            InlineKeyboardButton(
                text=f"{c['flag']} {c['name']} — {c['price']:g} ₽ ({c['stock']} шт.)",
                callback_data=f"{action_prefix}:{c['id']}",
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_stock_menu"))
    return kb.as_markup()


def admin_country_manage_kb(country_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="💰 Изменить цену", callback_data=f"adm_edit_price:{country_id}"
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="📤 Загрузить акк в эту страну", callback_data=f"adm_pick_method:{country_id}"
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="🗑 Удалить страну", callback_data=f"adm_del_country_ask:{country_id}"
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ К списку стран", callback_data="adm_list_countries"))
    return kb.as_markup()


def admin_country_delete_confirm_kb(country_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="✅ Да, удалить страну и её акки",
            callback_data=f"adm_del_country_yes:{country_id}",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="❌ Отмена", callback_data=f"adm_manage_country:{country_id}"
        )
    )
    return kb.as_markup()


def admin_add_acc_method_kb(country_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="📁 Загрузить .session / .zip файл",
            callback_data=f"adm_upload_file:{country_id}",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="📱 Войти по номеру + коду (+2FA)",
            callback_data=f"adm_login_phone:{country_id}",
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_stock_menu"))
    return kb.as_markup()


def admin_cancel_kb(back_cb: str = "adm_stock_menu") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=back_cb))
    return kb.as_markup()


def admin_finish_upload_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✅ Завершить загрузку", callback_data="adm_finish_upload"))
    return kb.as_markup()


def admin_requisites_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🏦 Изменить банк СБП", callback_data="adm_req:sbp_bank"))
    kb.row(InlineKeyboardButton(text="📞 Изменить номер СБП", callback_data="adm_req:sbp_phone"))
    kb.row(InlineKeyboardButton(text="👤 Изменить получателя", callback_data="adm_req:sbp_receiver"))
    kb.row(InlineKeyboardButton(text="💎 Изменить криптокошелёк", callback_data="adm_req:crypto_wallet"))
    return kb.as_markup()


def admin_users_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="💰 Изменить баланс", callback_data="adm_user_balance"))
    kb.row(InlineKeyboardButton(text="🚫 Бан / Разбан", callback_data="adm_user_ban"))
    kb.row(InlineKeyboardButton(text="📊 Статистика пользователя", callback_data="adm_user_stats"))
    return kb.as_markup()


def admin_channels_menu_kb(channels: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ch in channels:
        kb.row(
            InlineKeyboardButton(
                text=f"❌ Удалить: {ch['channel_name']}",
                callback_data=f"adm_del_ch:{ch['channel_id']}",
            )
        )
    kb.row(InlineKeyboardButton(text="➕ Добавить канал", callback_data="adm_add_ch"))
    return kb.as_markup()


def admin_vpn_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Добавить ключи / подписку Happ", callback_data="adm_vpn_add"))
    kb.row(InlineKeyboardButton(text="📋 Список серверов (удалить)", callback_data="adm_vpn_list"))
    kb.row(InlineKeyboardButton(text="🧪 Проверить и удалить мёртвые", callback_data="adm_vpn_check"))
    kb.row(InlineKeyboardButton(text="🗑 Удалить все серверы", callback_data="adm_vpn_del_all_ask"))
    return kb.as_markup()


def admin_vpn_list_kb(servers: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in servers:
        fails = int(s.get("fail_count") or 0)
        badge = f"⚠️{fails}/3 " if fails > 0 else "🟢 "
        proto = str(s["protocol"]).upper()
        title = f"❌ {badge}[{proto}] {s['name']}"
        if len(title) > 58:
            title = title[:55] + "..."
        kb.row(InlineKeyboardButton(text=title, callback_data=f"adm_vpn_del:{s['id']}"))
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_vpn_menu"))
    return kb.as_markup()


def admin_vpn_del_all_confirm_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✅ Да, удалить все VPN", callback_data="adm_vpn_del_all_yes"))
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="adm_vpn_menu"))
    return kb.as_markup()

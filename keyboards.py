from typing import Any
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import PRIVACY_URL, TERMS_URL
from database import PHOTO_SLIDES

ADMIN_MENU_BUTTON_TEXTS = {
    "📦 Товары и страны",
    "➕ Загрузить аккаунт",
    "🤝 Партнёрские боты",
    "🖼 Картинки",
    "💳 Настройки и реквизиты",
    "💳 Реквизиты оплаты",
    "👥 Пользователи",
    "📣 Рассылка",
    "📊 Статистика",
    "📢 Каналы подписки",
    "🌐 VPN / Прокси",
}


def admin_reply_kb(is_super_admin: bool = True) -> ReplyKeyboardMarkup:
    if is_super_admin:
        return ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="📦 Товары и страны"), KeyboardButton(text="➕ Загрузить аккаунт")],
                [KeyboardButton(text="🤝 Партнёрские боты"), KeyboardButton(text="🖼 Картинки")],
                [KeyboardButton(text="💳 Настройки и реквизиты"), KeyboardButton(text="👥 Пользователи")],
                [KeyboardButton(text="📣 Рассылка"), KeyboardButton(text="📊 Статистика")],
                [KeyboardButton(text="📢 Каналы подписки"), KeyboardButton(text="🌐 VPN / Прокси")],
            ],
            resize_keyboard=True,
        )
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📦 Товары и страны"), KeyboardButton(text="➕ Загрузить аккаунт")],
            [KeyboardButton(text="💳 Настройки и реквизиты"), KeyboardButton(text="🖼 Картинки")],
            [KeyboardButton(text="📣 Рассылка"), KeyboardButton(text="📊 Статистика")],
        ],
        resize_keyboard=True,
    )


def welcome_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Открыть главное меню", callback_data="main_menu")
    return kb.as_markup()


def main_menu_kb(
    support_username: str = "",
    reviews_url: str = "",
    is_main: bool = True,
) -> InlineKeyboardMarkup:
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
    if reviews_url:
        links_row.append(InlineKeyboardButton(text="💬 Отзывы", url=reviews_url))
    if support_username:
        clean_sup = support_username.lstrip("@")
        links_row.append(
            InlineKeyboardButton(text="❓ Помощь", url=f"https://t.me/{clean_sup}")
        )
    if links_row:
        kb.row(*links_row)

    if is_main:
        legal_row = []
        if TERMS_URL:
            legal_row.append(InlineKeyboardButton(text="📜 Соглашение", url=TERMS_URL))
        if PRIVACY_URL:
            legal_row.append(InlineKeyboardButton(text="🔒 Конфиденциальность", url=PRIVACY_URL))
        if legal_row:
            kb.row(*legal_row)

    return kb.as_markup()


def review_prompt_kb(reviews_url: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="💬 Оставить отзыв", url=reviews_url))
    return kb.as_markup()


def back_to_main_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Главное меню", callback_data="main_menu")
    return kb.as_markup()


def user_cancel_kb(back_cb: str = "deposit") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=back_cb))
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
        stock = int(c["stock"])
        if stock > 0:
            label = f"{c['flag']} {c['name']} — {price_str} ₽ ({stock} шт.)"
        else:
            label = f"{c['flag']} {c['name']} — {price_str} ₽ (Нет в наличии)"
        kb.row(
            InlineKeyboardButton(
                text=label,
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
    kb.row(InlineKeyboardButton(text="❌ Отмена / Изменить сумму", callback_data="deposit"))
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


# ---------------- ADMIN: STOCK & COUNTRIES ----------------


def admin_stock_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Добавить страну", callback_data="adm_add_country"))
    kb.row(InlineKeyboardButton(text="🌍 Список стран / цены / удаление", callback_data="adm_list_countries"))
    kb.row(InlineKeyboardButton(text="📤 Загрузить аккаунты", callback_data="adm_add_acc_menu"))
    kb.row(InlineKeyboardButton(text="🔍 Проверить валидность всех акков", callback_data="adm_check_all"))
    kb.row(InlineKeyboardButton(text="🧹 Очистить весь склад", callback_data="adm_clear_all_ask"))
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
            text="🧹 Очистить аккаунты страны", callback_data=f"adm_clear_country_ask:{country_id}"
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="🗑 Удалить страну", callback_data=f"adm_del_country_ask:{country_id}"
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ К списку стран", callback_data="adm_list_countries"))
    return kb.as_markup()


def admin_clear_country_confirm_kb(country_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="✅ Да, очистить аккаунты страны",
            callback_data=f"adm_clear_country_yes:{country_id}",
        )
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm_manage_country:{country_id}"))
    return kb.as_markup()


def admin_clear_all_confirm_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="✅ Да, очистить весь склад",
            callback_data="adm_clear_all_yes",
        )
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="adm_stock_menu"))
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
    kb.row(InlineKeyboardButton(text="⏭ Пропустить (добавить акки позже)", callback_data="adm_stock_menu"))
    return kb.as_markup()


def login_code_keypad_kb(back_cb: str = "adm_stock_menu") -> InlineKeyboardMarkup:
    """Inline numeric keypad so the 5-digit Telegram login code is NEVER sent as a chat message
    (prevents Telegram anti-phishing scanner from revoking code & kicking sessions)."""
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="1", callback_data="lkp:1"),
        InlineKeyboardButton(text="2", callback_data="lkp:2"),
        InlineKeyboardButton(text="3", callback_data="lkp:3"),
    )
    kb.row(
        InlineKeyboardButton(text="4", callback_data="lkp:4"),
        InlineKeyboardButton(text="5", callback_data="lkp:5"),
        InlineKeyboardButton(text="6", callback_data="lkp:6"),
    )
    kb.row(
        InlineKeyboardButton(text="7", callback_data="lkp:7"),
        InlineKeyboardButton(text="8", callback_data="lkp:8"),
        InlineKeyboardButton(text="9", callback_data="lkp:9"),
    )
    kb.row(
        InlineKeyboardButton(text="⌫ Стереть", callback_data="lkp:bs"),
        InlineKeyboardButton(text="0", callback_data="lkp:0"),
        InlineKeyboardButton(text="✅ Войти", callback_data="lkp:ok"),
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=back_cb))
    return kb.as_markup()


def admin_cancel_kb(back_cb: str = "adm_stock_menu") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=back_cb))
    return kb.as_markup()


def admin_finish_upload_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="✅ Завершить загрузку", callback_data="adm_finish_upload"))
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="adm_finish_upload"))
    return kb.as_markup()


# ---------------- ADMIN: REQUISITES & LINKS ----------------


def admin_requisites_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🏦 Изменить банк СБП", callback_data="adm_req:sbp_bank"))
    kb.row(InlineKeyboardButton(text="📞 Изменить номер СБП", callback_data="adm_req:sbp_phone"))
    kb.row(InlineKeyboardButton(text="👤 Изменить получателя", callback_data="adm_req:sbp_receiver"))
    kb.row(InlineKeyboardButton(text="💎 Изменить криптокошелёк", callback_data="adm_req:crypto_wallet"))
    kb.row(InlineKeyboardButton(text="❓ Изменить @поддержку", callback_data="adm_req:support_username"))
    kb.row(InlineKeyboardButton(text="💬 Изменить ссылку на отзывы", callback_data="adm_req:reviews_url"))
    return kb.as_markup()


# ---------------- ADMIN: PICTURES (6 SLIDES) ----------------


def admin_photos_kb(photos: dict[str, str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for key, label in PHOTO_SLIDES.items():
        badge = "✅" if photos.get(key) else "❌"
        kb.row(InlineKeyboardButton(text=f"{badge} {label}", callback_data=f"adm_photo:{key}"))
    return kb.as_markup()


def admin_photo_slide_kb(slide_key: str, has_photo: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="📤 Загрузить / заменить фото",
            callback_data=f"adm_photo_set:{slide_key}",
        )
    )
    if has_photo:
        kb.row(
            InlineKeyboardButton(
                text="🗑 Удалить фото",
                callback_data=f"adm_photo_del:{slide_key}",
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ К списку картинок", callback_data="adm_photos_menu"))
    return kb.as_markup()


# ---------------- ADMIN: USERS ----------------


def admin_users_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="💰 Изменить баланс", callback_data="adm_user_balance"))
    kb.row(InlineKeyboardButton(text="🚫 Бан / Разбан", callback_data="adm_user_ban"))
    kb.row(InlineKeyboardButton(text="📊 Статистика пользователя", callback_data="adm_user_stats"))
    return kb.as_markup()


# ---------------- SUPER-ADMIN: CHANNELS (PER-BOT) ----------------


def admin_channels_menu_kb(channels: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ch in channels:
        kb.row(
            InlineKeyboardButton(
                text=f"⚙️ {ch['channel_name']}",
                callback_data=f"adm_ch_cfg:{ch['channel_id']}",
            )
        )
    kb.row(InlineKeyboardButton(text="➕ Добавить канал", callback_data="adm_add_ch"))
    return kb.as_markup()


def admin_channel_bots_kb(
    channel_id: int, bots: list[dict[str, Any]], enabled_bot_ids: set[int]
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for b in bots:
        bid = int(b["id"])
        icon = "✅" if bid in enabled_bot_ids else "⬜"
        uname = f" (@{b['username']})" if b.get("username") else ""
        kb.row(
            InlineKeyboardButton(
                text=f"{icon} {b['name']}{uname}",
                callback_data=f"adm_ch_toggle:{channel_id}:{bid}",
            )
        )
    kb.row(
        InlineKeyboardButton(
            text="🗑 Удалить канал полностью",
            callback_data=f"adm_del_ch:{channel_id}",
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ К списку каналов", callback_data="adm_ch_list"))
    return kb.as_markup()


# ---------------- SUPER-ADMIN: PARTNER BOTS ----------------


def admin_partners_menu_kb(partners: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Добавить партнёрского бота", callback_data="adm_partner_add"))
    for p in partners:
        icon = "🟢" if p["is_active"] else "⏸"
        uname = f" (@{p['username']})" if p.get("username") else ""
        kb.row(
            InlineKeyboardButton(
                text=f"{icon} {p['name']}{uname} — {p['partner_percent']:g}%",
                callback_data=f"adm_partner_view:{p['id']}",
            )
        )
    return kb.as_markup()


def admin_partner_manage_kb(bot_id: int, is_active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="💸 Сбросить долг (Оплачено)",
            callback_data=f"adm_partner_paid:{bot_id}",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="✏️ Изменить % партнёра",
            callback_data=f"adm_partner_pct:{bot_id}",
        )
    )
    toggle_text = "⏸ Приостановить бота" if is_active else "▶️ Включить бота"
    kb.row(
        InlineKeyboardButton(
            text=toggle_text,
            callback_data=f"adm_partner_toggle:{bot_id}",
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="🗑 Удалить бота",
            callback_data=f"adm_partner_del_ask:{bot_id}",
        )
    )
    kb.row(InlineKeyboardButton(text="⬅️ К списку ботов", callback_data="adm_partners_menu"))
    return kb.as_markup()


def admin_partner_del_confirm_kb(bot_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="✅ Да, удалить бота и его данные",
            callback_data=f"adm_partner_del_yes:{bot_id}",
        )
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm_partner_view:{bot_id}"))
    return kb.as_markup()


# ---------------- SUPER-ADMIN: MULTI-BOT BROADCAST ----------------


def admin_broadcast_bots_kb(
    bots: list[dict[str, Any]], selected_ids: set[int]
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for b in bots:
        bid = int(b["id"])
        icon = "✅" if bid in selected_ids else "⬜"
        uname = f" (@{b['username']})" if b.get("username") else ""
        kb.row(
            InlineKeyboardButton(
                text=f"{icon} {b['name']}{uname}",
                callback_data=f"adm_bc_toggle:{bid}",
            )
        )
    kb.row(
        InlineKeyboardButton(text="✅ Выбрать все", callback_data="adm_bc_all"),
        InlineKeyboardButton(text="➡️ Далее", callback_data="adm_bc_next"),
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="adm_cancel_any"))
    return kb.as_markup()


# ---------------- SUPER-ADMIN: VPN & API ----------------


def admin_vpn_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Добавить прокси / подписку", callback_data="adm_vpn_add"))
    kb.row(InlineKeyboardButton(text="📋 Список серверов (удалить)", callback_data="adm_vpn_list"))
    kb.row(InlineKeyboardButton(text="🧪 Проверить и удалить мёртвые", callback_data="adm_vpn_check"))
    kb.row(InlineKeyboardButton(text="🔑 Задать свой API ID / Hash", callback_data="adm_set_api"))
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

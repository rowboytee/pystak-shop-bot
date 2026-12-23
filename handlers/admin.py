import asyncio
import logging
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import ADMIN_ID, DB_PATH, REFERRAL_BONUS, SESSIONS_DIR, SUPPORT_USERNAME
from database import db
from handlers.utils import smart_edit
from keyboards import (
    admin_add_acc_method_kb,
    admin_cancel_kb,
    admin_channels_menu_kb,
    admin_countries_kb,
    admin_country_delete_confirm_kb,
    admin_country_manage_kb,
    admin_finish_upload_kb,
    admin_requisites_kb,
    admin_stock_menu_kb,
    admin_users_menu_kb,
    admin_vpn_del_all_confirm_kb,
    admin_vpn_list_kb,
    admin_vpn_menu_kb,
    back_to_main_kb,
)
from telethon_manager import (
    ensure_session_meta,
    extract_twofa_from_json,
    materialize_account_files,
    safe_delete_session_files,
    tg_manager,
)
from vpn_manager import _find_xray_binary, fetch_subscription_or_parse, vpn_manager

logger = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(F.from_user.id == ADMIN_ID)
router.callback_query.filter(F.from_user.id == ADMIN_ID)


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

    # Requisites
    edit_requisite = State()

    # Users
    user_balance_id = State()
    user_balance_delta = State()
    user_ban_id = State()
    user_stats_id = State()

    # Broadcast & channels & photo id
    broadcast_content = State()
    add_channel = State()
    get_photo_id = State()

    # VPN / Proxy
    add_vpn_keys = State()


# ---------------- DEPOSIT APPROVAL / REJECTION ----------------


@router.callback_query(F.data.startswith("dep_approve:"))
async def cb_dep_approve(call: CallbackQuery, bot: Bot) -> None:
    dep_id = int(call.data.split(":")[1])
    dep = await db.process_deposit_atomic(dep_id, approve=True)
    if not dep:
        await call.answer("⚠️ Эта заявка уже была обработана!", show_alert=True)
        return

    uid = int(dep["user_id"])
    amount = float(dep["amount"])
    user = await db.get_user(uid)
    new_balance = user["balance"] if user else amount

    # Referral bonus
    if user and user.get("referrer_id") and REFERRAL_BONUS > 0:
        ref_id = int(user["referrer_id"])
        await db.add_referral_bonus(ref_id, REFERRAL_BONUS)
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


@router.callback_query(F.data.startswith("dep_reject:"))
async def cb_dep_reject(call: CallbackQuery, bot: Bot) -> None:
    dep_id = int(call.data.split(":")[1])
    dep = await db.process_deposit_atomic(dep_id, approve=False)
    if not dep:
        await call.answer("⚠️ Эта заявка уже была обработана!", show_alert=True)
        return

    uid = int(dep["user_id"])
    try:
        await bot.send_message(
            uid,
            f"❌ <b>Заявка на пополнение #{dep_id} отклонена администратором.</b>\n\n"
            f"Если считаете, что произошла ошибка, напишите в поддержку: @{SUPPORT_USERNAME}",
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


# ---------------- STOCK & COUNTRIES ----------------


@router.message(F.text == "📦 Товары и страны")
async def msg_stock_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await tg_manager.cancel_login(ADMIN_ID)
    await message.answer(
        "📦 <b>Управление товарами и странами</b>\n\nВыберите действие:",
        reply_markup=admin_stock_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_stock_menu")
async def cb_stock_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await tg_manager.cancel_login(ADMIN_ID)
    await call.answer()
    await smart_edit(
        call,
        "📦 <b>Управление товарами и странами</b>\n\nВыберите действие:",
        admin_stock_menu_kb(),
    )


@router.callback_query(F.data == "adm_add_country")
async def cb_add_country(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.add_country_name)
    await smart_edit(
        call,
        "🌍 <b>Добавление страны (шаг 1/3)</b>\n\nВведите название страны (например: <code>США</code> или <code>Россия</code>):",
        admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.add_country_name)
async def msg_add_country_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name or len(name) > 40:
        await message.answer("❌ Введите корректное название (до 40 символов):")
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
async def msg_add_country_flag(message: Message, state: FSMContext) -> None:
    flag = (message.text or "").strip()
    if not flag or len(flag) > 10:
        await message.answer("❌ Отправьте эмодзи-флаг (например: 🇺🇸):")
        return
    await state.update_data(country_flag=flag)
    await state.set_state(AdminStates.add_country_price)
    await message.answer(
        "💰 <b>Добавление страны (шаг 3/3)</b>\n\nВведите цену за 1 аккаунт в рублях (например: <code>120</code>):",
        reply_markup=admin_cancel_kb("adm_stock_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.add_country_price)
async def msg_add_country_price(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        price = round(float(raw), 2)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите положительное число (например: 120):")
        return

    data = await state.get_data()
    name = data["country_name"]
    flag = data["country_flag"]
    await state.clear()

    try:
        cid = await db.add_country(name, flag, price)
    except Exception as e:
        await message.answer(
            f"❌ Не удалось добавить страну (возможно, такое название уже есть): {e}",
            reply_markup=admin_stock_menu_kb(),
        )
        return

    await message.answer(
        f"✅ <b>Страна добавлена!</b>\n\n"
        f"{flag} <b>{name}</b> — <b>{price:g} ₽</b>\n\n"
        f"Теперь вы можете загрузить в неё аккаунты:",
        reply_markup=admin_add_acc_method_kb(cid),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_list_countries")
async def cb_list_countries(call: CallbackQuery) -> None:
    await call.answer()
    countries = await db.list_countries(only_in_stock=False)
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


@router.callback_query(F.data.startswith("adm_manage_country:"))
async def cb_manage_country(call: CallbackQuery) -> None:
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(cid)
    if not c:
        await smart_edit(call, "❌ Страна не найдена.", admin_stock_menu_kb())
        return
    text = (
        f"{c['flag']} <b>{c['name']}</b>\n\n"
        f"💰 Цена: <b>{c['price']:g} ₽</b>\n"
        f"📦 В наличии: <b>{c['stock']} шт.</b>"
    )
    await smart_edit(call, text, admin_country_manage_kb(cid))


@router.callback_query(F.data.startswith("adm_edit_price:"))
async def cb_edit_price(call: CallbackQuery, state: FSMContext) -> None:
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
async def msg_edit_price(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        price = round(float(raw), 2)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите положительное число:")
        return

    data = await state.get_data()
    cid = int(data["country_id"])
    await state.clear()
    await db.update_country_price(cid, price)
    await message.answer(
        f"✅ Цена обновлена: <b>{price:g} ₽</b>",
        reply_markup=admin_country_manage_kb(cid),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm_del_country_ask:"))
async def cb_del_country_ask(call: CallbackQuery) -> None:
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(cid)
    if not c:
        return
    await smart_edit(
        call,
        f"⚠️ Удалить страну {c['flag']} <b>{c['name']}</b> и все её загруженные аккаунты?",
        admin_country_delete_confirm_kb(cid),
    )


@router.callback_query(F.data.startswith("adm_del_country_yes:"))
async def cb_del_country_yes(call: CallbackQuery) -> None:
    cid = int(call.data.split(":")[1])
    accounts = await db.delete_country(cid)
    for a in accounts:
        safe_delete_session_files(a["session_path"], a["json_path"])
    await call.answer("🗑 Страна удалена.")
    await smart_edit(call, "✅ Страна и её файлы удалены.", admin_stock_menu_kb())


# ---------------- ADD ACCOUNTS (FILE UPLOAD OR PHONE+CODE+2FA) ----------------


@router.message(F.text == "➕ Загрузить аккаунт")
async def msg_add_acc_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await tg_manager.cancel_login(ADMIN_ID)
    countries = await db.list_countries(only_in_stock=False)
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


@router.callback_query(F.data == "adm_add_acc_menu")
async def cb_add_acc_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer()
    countries = await db.list_countries(only_in_stock=False)
    if not countries:
        await smart_edit(
            call,
            "❌ Сначала добавьте хотя бы одну страну.",
            admin_stock_menu_kb(),
        )
        return
    await smart_edit(
        call,
        "📤 <b>Выберите страну, в которую загрузить аккаунты:</b>",
        admin_countries_kb(countries, "adm_pick_method"),
    )


@router.callback_query(F.data.startswith("adm_pick_method:"))
async def cb_pick_method(call: CallbackQuery) -> None:
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(cid)
    if not c:
        return
    await smart_edit(
        call,
        f"📤 <b>Загрузка аккаунта в {c['flag']} {c['name']}</b>\n\nВыберите способ:",
        admin_add_acc_method_kb(cid),
    )


# --- METHOD 1: FILE UPLOAD (.session / .json / .zip) ---


@router.callback_query(F.data.startswith("adm_upload_file:"))
async def cb_upload_file_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(cid)
    if not c:
        return
    await state.set_state(AdminStates.upload_session_files)
    await state.update_data(country_id=cid, pending_jsons={})
    await smart_edit(
        call,
        f"📁 <b>Загрузка файлов в {c['flag']} {c['name']}</b>\n\n"
        f"Отправляйте сюда:\n"
        f"• файлы <code>.session</code> (Telethon)\n"
        f"• пары <code>.session</code> + <code>.json</code> (можно с одинаковым именем)\n"
        f"• или <code>.zip</code> архив с любым количеством сессий\n\n"
        f"Бот сам проверит каждый аккаунт на валидность, вытащит номер и 2FA (из .json) и добавит в наличие.\n"
        f"Когда закончите — нажмите кнопку ниже.",
        admin_finish_upload_kb(),
    )


async def _import_single_session(
    country_id: int, src_session: Path, src_json: Path | None = None
) -> tuple[bool, str]:
    uid_hex = uuid.uuid4().hex
    dst_session = SESSIONS_DIR / f"acc_{uid_hex}.session"
    dst_json = SESSIONS_DIR / f"acc_{uid_hex}.json" if src_json and src_json.exists() else None

    shutil.copy2(src_session, dst_session)
    if dst_json and src_json:
        shutil.copy2(src_json, dst_json)

    json_path_str = str(dst_json) if dst_json else ""
    _, ensured_json_path = ensure_session_meta(str(dst_session), json_path_str)
    is_valid, phone, err = await tg_manager.validate_session(str(dst_session), ensured_json_path)
    if not is_valid:
        safe_delete_session_files(str(dst_session), ensured_json_path)
        return False, err

    twofa = extract_twofa_from_json(ensured_json_path)
    await db.add_account(country_id, phone, str(dst_session), ensured_json_path, twofa)
    return True, phone


@router.message(AdminStates.upload_session_files, F.document)
async def msg_upload_session_doc(message: Message, state: FSMContext, bot: Bot) -> None:
    doc = message.document
    if not doc or not doc.file_name:
        return

    data = await state.get_data()
    country_id = int(data["country_id"])
    pending_jsons: dict[str, str] = dict(data.get("pending_jsons") or {})

    fname = doc.file_name
    lower_name = fname.lower()

    if not (lower_name.endswith(".session") or lower_name.endswith(".json") or lower_name.endswith(".zip")):
        await message.answer("❌ Поддерживаются только файлы `.session`, `.json` и `.zip`.")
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
                f"📄 Файл <code>{fname}</code> сохранён. Теперь отправьте соответствующий <code>{stem}.session</code>.",
                parse_mode="HTML",
            )
            return

        if lower_name.endswith(".session"):
            status_msg = await message.answer(f"⏳ Проверяю <code>{fname}</code>...", parse_mode="HTML")
            stem = Path(fname).stem
            paired_json_str = pending_jsons.pop(stem, "")
            paired_json = Path(paired_json_str) if paired_json_str else None
            await state.update_data(pending_jsons=pending_jsons)

            ok, info = await _import_single_session(country_id, tmp_path, paired_json)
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
                await status_msg.edit_text(f"❌ Ошибка распаковки ZIP: {e}")
                return

            session_files = list(extract_dir.rglob("*.session"))
            if not session_files:
                await status_msg.edit_text("❌ В архиве не найдено ни одного файла `.session`.")
                return

            added = 0
            failed = 0
            for sf in session_files:
                jf = sf.with_suffix(".json")
                ok, _ = await _import_single_session(
                    country_id, sf, jf if jf.exists() else None
                )
                if ok:
                    added += 1
                else:
                    failed += 1

            await status_msg.edit_text(
                f"📦 <b>Импорт архива завершён!</b>\n\n"
                f"✅ Добавлено валидных: <b>{added}</b>\n"
                f"❌ Отклонено (невалид): <b>{failed}</b>",
                reply_markup=admin_finish_upload_kb(),
                parse_mode="HTML",
            )


@router.callback_query(F.data == "adm_finish_upload")
async def cb_finish_upload(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    for p in (data.get("pending_jsons") or {}).values():
        safe_delete_session_files("", p)
    await state.clear()
    await call.answer("✅ Загрузка завершена.")
    await smart_edit(call, "✅ Загрузка завершена.", admin_stock_menu_kb())


# --- METHOD 2: INTERACTIVE LOGIN BY PHONE + CODE (+ 2FA) ---


@router.callback_query(F.data.startswith("adm_login_phone:"))
async def cb_login_phone_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    cid = int(call.data.split(":")[1])
    c = await db.get_country(cid)
    if not c:
        return
    await state.set_state(AdminStates.login_phone)
    await state.update_data(country_id=cid)
    await smart_edit(
        call,
        f"📱 <b>Вход в аккаунт ({c['flag']} {c['name']})</b>\n\n"
        f"Введите номер телефона в международном формате (например: <code>+79991234567</code> или <code>+12025550123</code>):",
        admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.login_phone)
async def msg_login_phone(message: Message, state: FSMContext) -> None:
    phone = (message.text or "").strip()
    if not phone or len(phone) < 7:
        await message.answer("❌ Введите корректный номер телефона:")
        return

    data = await state.get_data()
    cid = int(data["country_id"])

    wait_msg = await message.answer("⏳ Подключаюсь через VPN и отправляю код в Telegram...")
    ok, res, device_label, vpn_name = await tg_manager.start_phone_login(ADMIN_ID, phone, cid)
    if not ok:
        await wait_msg.edit_text(
            f"❌ {res}\n\nПопробуйте ввести номер ещё раз или нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
        )
        return

    await state.set_state(AdminStates.login_code)
    await wait_msg.edit_text(
        f"📩 <b>Код отправлен на номер <code>{res}</code>!</b>\n"
        f"📱 Устройство: <b>{device_label}</b>\n"
        f"🌐 VPN: <code>{vpn_name}</code>\n\n"
        f"Введите полученный код из Telegram/SMS.\n"
        f"<i>Совет: вводите код через пробел (например <code>1 2 3 4 5</code>), чтобы Telegram не аннулировал его при пересылке.</i>",
        reply_markup=admin_cancel_kb("adm_stock_menu"),
        parse_mode="HTML",
    )


@router.message(AdminStates.login_code)
async def msg_login_code(message: Message, state: FSMContext) -> None:
    code = (message.text or "").strip()
    res = await tg_manager.submit_login_code(ADMIN_ID, code)
    status = res.get("status")

    if status == "retry":
        await message.answer(res["error"], reply_markup=admin_cancel_kb("adm_stock_menu"))
        return

    if status == "need_password":
        await state.set_state(AdminStates.login_password)
        await message.answer(
            "🔐 <b>На аккаунте включён облачный пароль (2FA).</b>\n\n"
            "Введите пароль (он также сохранится в базе, чтобы выдаваться покупателю):",
            reply_markup=admin_cancel_kb("adm_stock_menu"),
            parse_mode="HTML",
        )
        return

    if status == "ok":
        await state.clear()
        await db.add_account(
            country_id=res["country_id"],
            phone=res["phone"],
            session_path=res["session_path"],
            json_path=res.get("json_path", ""),
            twofa_password=res.get("twofa_password", ""),
        )
        await message.answer(
            f"✅ <b>Аккаунт успешно добавлен на склад!</b>\n\n"
            f"📱 Номер: <code>{res['phone']}</code>\n"
            f"💻 Профиль входа: <b>{res.get('device_label', 'Official')}</b>\n"
            f"🌐 VPN: <code>{res.get('vpn_name', '-')}</code>\n"
            f"🔐 2FA: не установлен",
            reply_markup=admin_stock_menu_kb(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    await message.answer(
        f"❌ {res.get('error', 'Неизвестная ошибка')}",
        reply_markup=admin_stock_menu_kb(),
    )


@router.message(AdminStates.login_password)
async def msg_login_password(message: Message, state: FSMContext) -> None:
    pwd = (message.text or "").strip()
    res = await tg_manager.submit_login_password(ADMIN_ID, pwd)
    status = res.get("status")

    if status == "retry":
        await message.answer(res["error"], reply_markup=admin_cancel_kb("adm_stock_menu"))
        return

    if status == "ok":
        await state.clear()
        await db.add_account(
            country_id=res["country_id"],
            phone=res["phone"],
            session_path=res["session_path"],
            json_path=res.get("json_path", ""),
            twofa_password=res.get("twofa_password", ""),
        )
        await message.answer(
            f"✅ <b>Аккаунт с 2FA успешно добавлен на склад!</b>\n\n"
            f"📱 Номер: <code>{res['phone']}</code>\n"
            f"💻 Профиль входа: <b>{res.get('device_label', 'Official')}</b>\n"
            f"🌐 VPN: <code>{res.get('vpn_name', '-')}</code>\n"
            f"🔐 Пароль 2FA: <code>{res['twofa_password']}</code>",
            reply_markup=admin_stock_menu_kb(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    await message.answer(
        f"❌ {res.get('error', 'Ошибка 2FA')}",
        reply_markup=admin_stock_menu_kb(),
    )


# ---------------- BULK CHECKER ----------------


@router.callback_query(F.data == "adm_check_all")
async def cb_check_all(call: CallbackQuery) -> None:
    await call.answer("🔍 Запускаю проверку...")
    accounts = await db.get_available_accounts()
    if not accounts:
        await smart_edit(call, "📦 На складе нет доступных аккаунтов.", admin_stock_menu_kb())
        return

    await smart_edit(
        call,
        f"🔍 <b>Проверка склада...</b>\nВсего к проверке: {len(accounts)} шт.",
        None,
    )

    alive = 0
    dead = 0
    for acc in accounts:
        sess_path, json_path = materialize_account_files(acc)
        is_valid, _, _ = await tg_manager.validate_session(sess_path, json_path)
        if is_valid:
            alive += 1
        else:
            dead += 1
            await db.set_account_status(acc["id"], "invalid")
            safe_delete_session_files(sess_path, json_path)

    await smart_edit(
        call,
        f"✅ <b>Проверка завершена!</b>\n\n"
        f"🟢 Живых: <b>{alive}</b>\n"
        f"🔴 Удалено невалидных: <b>{dead}</b>",
        admin_stock_menu_kb(),
    )


# ---------------- REQUISITES ----------------


async def _requisites_text() -> str:
    r = await db.get_requisites()
    crypto = f"<code>{r['crypto_wallet']}</code>" if r["crypto_wallet"] else "<i>не указан (скрыто)</i>"
    return (
        "💳 <b>Текущие реквизиты оплаты</b>\n\n"
        f"🏦 <b>Банк СБП:</b> {r['sbp_bank']}\n"
        f"📞 <b>Номер СБП:</b> <code>{r['sbp_phone']}</code>\n"
        f"👤 <b>Получатель:</b> {r['sbp_receiver']}\n"
        f"💎 <b>Криптокошелёк:</b> {crypto}\n\n"
        "Нажмите кнопку ниже, чтобы изменить:"
    )


@router.message(F.text == "💳 Реквизиты оплаты")
async def msg_requisites(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        await _requisites_text(), reply_markup=admin_requisites_kb(), parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("adm_req:"))
async def cb_edit_req(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    key = call.data.split(":")[1]
    labels = {
        "sbp_bank": "название банка для СБП",
        "sbp_phone": "номер телефона для СБП",
        "sbp_receiver": "имя получателя (например: Иван И.)",
        "crypto_wallet": "адрес криптокошелька (или отправьте «-» чтобы скрыть крипту)",
    }
    await state.set_state(AdminStates.edit_requisite)
    await state.update_data(req_key=key)
    await smart_edit(call, f"✏️ Введите {labels.get(key, key)}:", admin_cancel_kb("adm_stock_menu"))


@router.message(AdminStates.edit_requisite)
async def msg_save_req(message: Message, state: FSMContext) -> None:
    val = (message.text or "").strip()
    data = await state.get_data()
    key = data["req_key"]
    await state.clear()

    if key == "crypto_wallet" and val == "-":
        val = ""
    await db.set_setting(key, val)
    await message.answer(
        "✅ Реквизиты обновлены!\n\n" + await _requisites_text(),
        reply_markup=admin_requisites_kb(),
        parse_mode="HTML",
    )


# ---------------- USERS MANAGEMENT ----------------


@router.message(F.text == "👥 Пользователи")
async def msg_users_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "👥 <b>Управление пользователями</b>\n\nВыберите действие:",
        reply_markup=admin_users_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_user_balance")
async def cb_user_balance(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.user_balance_id)
    await smart_edit(call, "💰 Введите числовой Telegram ID пользователя:")


@router.message(AdminStates.user_balance_id)
async def msg_user_balance_id(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.strip().isdigit():
        await message.answer("❌ Введите числовой ID:")
        return
    uid = int(message.text.strip())
    u = await db.get_or_create_user(uid)
    await state.update_data(target_uid=uid)
    await state.set_state(AdminStates.user_balance_delta)
    await message.answer(
        f"Пользователь <code>{uid}</code>\nТекущий баланс: <b>{u['balance']:g} ₽</b>\n\n"
        f"Введите сумму изменения (например: <code>100</code> чтобы добавить или <code>-50</code> чтобы списать):",
        parse_mode="HTML",
    )


@router.message(AdminStates.user_balance_delta)
async def msg_user_balance_delta(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", ".")
    try:
        delta = round(float(raw), 2)
    except ValueError:
        await message.answer("❌ Введите число (например: 100 или -50):")
        return

    data = await state.get_data()
    uid = int(data["target_uid"])
    await state.clear()
    new_bal = await db.add_balance(uid, delta)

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


@router.callback_query(F.data == "adm_user_ban")
async def cb_user_ban(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.user_ban_id)
    await smart_edit(call, "🚫 Введите числовой ID пользователя для бана / разбана:")


@router.message(AdminStates.user_ban_id)
async def msg_user_ban_id(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text or not message.text.strip().isdigit():
        await message.answer("❌ Введите числовой ID:")
        return
    uid = int(message.text.strip())
    await state.clear()
    u = await db.get_or_create_user(uid)
    new_ban = not bool(u["is_banned"])
    await db.set_user_ban(uid, new_ban)

    try:
        if new_ban:
            await bot.send_message(uid, f"🚫 Вы заблокированы. Поддержка: @{SUPPORT_USERNAME}")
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


@router.callback_query(F.data == "adm_user_stats")
async def cb_user_stats(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.user_stats_id)
    await smart_edit(call, "📊 Введите числовой ID пользователя:")


@router.message(AdminStates.user_stats_id)
async def msg_user_stats_id(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.strip().isdigit():
        await message.answer("❌ Введите числовой ID:")
        return
    uid = int(message.text.strip())
    await state.clear()
    u = await db.get_user(uid)
    if not u:
        await message.answer("❌ Пользователь не найден.", reply_markup=admin_users_menu_kb())
        return
    refs = await db.get_referrals_count(uid)
    orders = await db.get_user_orders(uid, limit=5)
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
    await message.answer(
        "\n".join(lines), reply_markup=admin_users_menu_kb(), parse_mode="HTML"
    )


# ---------------- BROADCAST ----------------


@router.message(F.text == "📣 Рассылка")
async def msg_broadcast_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AdminStates.broadcast_content)
    await message.answer(
        "📣 Отправьте сообщение для рассылки (текст или фото с подписью):",
        reply_markup=admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.broadcast_content)
async def msg_broadcast_send(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    users = await db.get_all_user_ids()
    if not users:
        await message.answer("❌ В базе нет пользователей.")
        return

    status_msg = await message.answer(f"📤 Начинаю рассылку для {len(users)} пользователей...")
    ok_cnt = 0
    fail_cnt = 0

    for idx, uid in enumerate(users, 1):
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            ok_cnt += 1
        except Exception:
            fail_cnt += 1
        await asyncio.sleep(0.05)

        if idx % 20 == 0:
            try:
                await status_msg.edit_text(
                    f"📤 Рассылка: {idx}/{len(users)}\n✅ Успешно: {ok_cnt} | ❌ Ошибок: {fail_cnt}"
                )
            except Exception:
                pass

    await status_msg.edit_text(
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"Всего: {len(users)}\n"
        f"✅ Доставлено: {ok_cnt}\n"
        f"❌ Ошибок: {fail_cnt}",
        parse_mode="HTML",
    )


# ---------------- FORCE-SUBSCRIBE CHANNELS ----------------


@router.message(F.text == "📢 Каналы подписки")
async def msg_channels(message: Message, state: FSMContext) -> None:
    await state.clear()
    channels = await db.get_channels()
    text = (
        "📢 <b>Обязательная подписка</b>\n\n"
        + ("Нажмите на канал, чтобы удалить его, или добавьте новый:" if channels else "Каналы не добавлены.")
    )
    await message.answer(text, reply_markup=admin_channels_menu_kb(channels), parse_mode="HTML")


@router.callback_query(F.data == "adm_add_ch")
async def cb_add_ch(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.add_channel)
    await smart_edit(
        call,
        "📢 Добавьте бота администратором в канал, затем <b>перешлите любое сообщение</b> из него или введите его ID (<code>-100...</code>):",
        admin_cancel_kb("adm_stock_menu"),
    )


@router.message(AdminStates.add_channel)
async def msg_add_ch(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    try:
        if message.forward_from_chat:
            ch_id = message.forward_from_chat.id
        elif message.text and message.text.strip().startswith("-100"):
            ch_id = int(message.text.strip())
        else:
            await message.answer("❌ Перешлите сообщение из канала или введите ID вида `-100...`.")
            return

        me = await bot.get_me()
        member = await bot.get_chat_member(ch_id, me.id)
        if member.status not in ("administrator", "creator"):
            await message.answer("❌ Бот должен быть администратором этого канала.")
            return

        chat = await bot.get_chat(ch_id)
        if chat.username:
            url = f"https://t.me/{chat.username}"
        elif chat.invite_link:
            url = chat.invite_link
        else:
            url = (await bot.create_chat_invite_link(ch_id)).invite_link

        await db.add_channel(ch_id, chat.title or str(ch_id), url)
        channels = await db.get_channels()
        await message.answer(
            f"✅ Канал <b>{chat.title}</b> добавлен!",
            reply_markup=admin_channels_menu_kb(channels),
            parse_mode="HTML",
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка добавления канала: {e}")


@router.callback_query(F.data.startswith("adm_del_ch:"))
async def cb_del_ch(call: CallbackQuery) -> None:
    ch_id = int(call.data.split(":")[1])
    await db.delete_channel(ch_id)
    await call.answer("🗑 Канал удалён.")
    channels = await db.get_channels()
    await smart_edit(
        call,
        "📢 <b>Обязательная подписка</b>",
        admin_channels_menu_kb(channels),
    )


# ---------------- VPN / PROXY (HAPP) ----------------


async def _vpn_menu_text() -> str:
    servers = await db.list_vpn_servers()
    xray_ok = "✅ установлен" if _find_xray_binary() else "❌ не найден (bin/xray.exe)"
    return (
        "🌐 <b>Управление VPN / Прокси (Happ)</b>\n\n"
        f"📡 Загружено серверов: <b>{len(servers)}</b>\n"
        f"⚙️ Движок Xray: {xray_ok}\n"
        f"🔄 Ротация: <b>по кругу</b> (1 → 2 → … → N → 1)\n"
        f"🛡 Автоудаление: после <b>3 сбоев подряд</b> сервер удаляется сам\n\n"
        "Выберите действие:"
    )


@router.message(F.text == "🌐 VPN / Прокси")
async def msg_vpn_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        await _vpn_menu_text(), reply_markup=admin_vpn_menu_kb(), parse_mode="HTML"
    )


@router.callback_query(F.data == "adm_vpn_menu")
async def cb_vpn_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer()
    await smart_edit(call, await _vpn_menu_text(), admin_vpn_menu_kb())


@router.callback_query(F.data == "adm_vpn_add")
async def cb_vpn_add(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminStates.add_vpn_keys)
    await smart_edit(
        call,
        "➕ <b>Загрузка VPN-ключей из Happ</b>\n\n"
        "Отправьте сюда:\n"
        "• один или несколько ключей (<code>vless://...</code>, <code>vmess://...</code>, <code>trojan://...</code>, <code>ss://...</code>, <code>socks5://...</code>)\n"
        "• ИЛИ ссылку на подписку Happ (<code>https://...</code>)\n"
        "• ИЛИ текстовый <code>.txt</code> файл с ключами\n\n"
        "Бот сам распарсит все страны/серверы и добавит их в круговую ротацию.",
        admin_cancel_kb("adm_vpn_menu"),
    )


@router.message(AdminStates.add_vpn_keys)
async def msg_vpn_add_input(message: Message, state: FSMContext, bot: Bot) -> None:
    raw_text = ""
    if message.document:
        with tempfile.TemporaryDirectory() as tmpdir:
            dst = Path(tmpdir) / (message.document.file_name or "keys.txt")
            await bot.download(message.document, destination=dst)
            raw_text = dst.read_text(encoding="utf-8", errors="ignore")
    elif message.text:
        raw_text = message.text
    else:
        await message.answer("❌ Отправьте текст с ключами/подпиской или .txt файл.")
        return

    wait_msg = await message.answer("⏳ Разбираю ключи / подписку...")
    servers, err = await fetch_subscription_or_parse(raw_text)
    if err:
        await wait_msg.edit_text(
            f"❌ {err}\n\nПопробуйте ещё раз или нажмите «Отмена»:",
            reply_markup=admin_cancel_kb("adm_vpn_menu"),
        )
        return

    await state.clear()
    added, dupes = await db.add_vpn_servers(servers)
    preview = "\n".join(f"• [{p.upper()}] {n}" for n, _, p in servers[:10])
    if len(servers) > 10:
        preview += f"\n<i>…и ещё {len(servers) - 10}</i>"

    await wait_msg.edit_text(
        f"✅ <b>VPN-серверы загружены!</b>\n\n"
        f"➕ Добавлено новых: <b>{added}</b>\n"
        f"🔁 Пропущено дублей: <b>{dupes}</b>\n\n"
        f"<b>Список:</b>\n{preview}",
        reply_markup=admin_vpn_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm_vpn_list")
async def cb_vpn_list(call: CallbackQuery) -> None:
    await call.answer()
    servers = await db.list_vpn_servers()
    if not servers:
        await smart_edit(
            call,
            "📋 <b>Список VPN пуст.</b>\n\nДобавьте ключи или подписку Happ.",
            admin_vpn_menu_kb(),
        )
        return
    await smart_edit(
        call,
        f"📋 <b>Загруженные VPN-серверы ({len(servers)} шт.)</b>\n\n"
        "Нажмите на любой сервер/страну, чтобы удалить его:",
        admin_vpn_list_kb(servers),
    )


@router.callback_query(F.data.startswith("adm_vpn_del:"))
async def cb_vpn_del_one(call: CallbackQuery) -> None:
    srv_id = int(call.data.split(":")[1])
    await db.delete_vpn_server(srv_id)
    await call.answer("🗑 Сервер удалён.")
    servers = await db.list_vpn_servers()
    if not servers:
        await smart_edit(call, "📋 Все VPN-серверы удалены.", admin_vpn_menu_kb())
    else:
        await smart_edit(
            call,
            f"📋 <b>Загруженные VPN-серверы ({len(servers)} шт.)</b>\n\n"
            "Нажмите на сервер, чтобы удалить его:",
            admin_vpn_list_kb(servers),
        )


@router.callback_query(F.data == "adm_vpn_del_all_ask")
async def cb_vpn_del_all_ask(call: CallbackQuery) -> None:
    await call.answer()
    await smart_edit(
        call,
        "⚠️ Вы уверены, что хотите удалить <b>все</b> загруженные VPN-серверы?",
        admin_vpn_del_all_confirm_kb(),
    )


@router.callback_query(F.data == "adm_vpn_del_all_yes")
async def cb_vpn_del_all_yes(call: CallbackQuery) -> None:
    cnt = await db.delete_all_vpn_servers()
    await call.answer(f"🗑 Удалено: {cnt}")
    await smart_edit(call, f"✅ Удалено серверов: <b>{cnt}</b>.", admin_vpn_menu_kb())


@router.callback_query(F.data == "adm_vpn_check")
async def cb_vpn_check_all(call: CallbackQuery) -> None:
    servers = await db.list_vpn_servers()
    if not servers:
        await call.answer("Список VPN пуст!", show_alert=True)
        return
    await call.answer("🧪 Запускаю проверку серверов...")
    await smart_edit(
        call,
        f"🧪 <b>Проверяю VPN-серверы ({len(servers)} шт.)...</b>\n"
        "Нерабочие будут удалены автоматически.",
        None,
    )

    alive = 0
    removed = 0
    removed_names: list[str] = []
    for srv in servers:
        ok, _ = await vpn_manager.test_single_server(srv)
        if ok:
            alive += 1
        else:
            await db.delete_vpn_server(int(srv["id"]))
            removed += 1
            removed_names.append(srv["name"])

    rem_block = ""
    if removed_names:
        shown = "\n".join(f"• {n}" for n in removed_names[:10])
        rem_block = f"\n\n<b>Удалённые нерабочие:</b>\n{shown}"

    await smart_edit(
        call,
        f"✅ <b>Проверка VPN завершена!</b>\n\n"
        f"🟢 Рабочих: <b>{alive}</b>\n"
        f"🗑 Удалено мёртвых: <b>{removed}</b>{rem_block}",
        admin_vpn_menu_kb(),
    )


# ---------------- STATS, PHOTO ID, EXPORT DB ----------------


@router.message(F.text == "📊 Статистика")
async def msg_stats(message: Message) -> None:
    s = await db.get_stats()
    text = (
        "📊 <b>Статистика магазина</b>\n\n"
        f"👥 Пользователей: <b>{s['users']}</b>\n"
        f"🔗 Рефералов: <b>{s['referrals']}</b>\n"
        f"📦 Аккаунтов на складе: <b>{s['available_accounts']}</b>\n"
        f"🛒 Продано аккаунтов: <b>{s['sold_accounts']}</b>\n"
        f"💰 Общая выручка: <b>{s['revenue']:g} ₽</b>\n"
        f"⏳ Заявок на пополнение в ожидании: <b>{s['pending_deposits']}</b>\n"
        f"📢 Каналов подписки: <b>{s['channels']}</b>"
    )
    await message.answer(text, parse_mode="HTML")


@router.message(F.text == "🖼 ID фото")
async def msg_photo_id_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AdminStates.get_photo_id)
    await message.answer("📸 Пришлите фото, чтобы узнать его `file_id`:")


@router.message(AdminStates.get_photo_id, F.photo)
async def msg_photo_id_got(message: Message, state: FSMContext) -> None:
    await state.clear()
    fid = message.photo[-1].file_id  # type: ignore[index]
    await message.answer(f"✅ ID фото:\n<code>{fid}</code>", parse_mode="HTML")


@router.message(Command("export_db"))
async def cmd_export_db(message: Message) -> None:
    if db.is_pg:
        await message.answer(
            "☁️ Бот работает на облачной PostgreSQL (Neon / Supabase) — все данные и .session хранятся там автоматически."
        )
        return
    if not Path(DB_PATH).exists():
        await message.answer("❌ Файл базы данных не найден.")
        return
    await message.answer_document(FSInputFile(DB_PATH), caption="📁 Резервная копия shop.db")

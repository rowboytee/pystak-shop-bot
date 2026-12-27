import asyncio
import json
import logging
import os
import random
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from telethon import TelegramClient
from telethon.errors import (
    AuthKeyDuplicatedError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
    SessionRevokedError,
    UserDeactivatedBanError,
    UserDeactivatedError,
)
from telethon.tl.types import JsonNumber, JsonObject, JsonObjectValue

from config import SESSIONS_DIR, TG_API_HASH, TG_API_ID
from database import db
from vpn_manager import XrayTunnel, vpn_manager

logger = logging.getLogger(__name__)

CODE_REGEX = re.compile(r"(?:code|код)[^0-9]{0,20}(\d{5,6})|\b(\d{5})\b", re.IGNORECASE)

# Согласованные с MTProto Layer 233 (Telethon 1.46) профили Telegram Desktop + tz_offset.
# Если в настройках задан персональный API_ID / API_HASH с my.telegram.org — используется он
# (для персональных API Telegram вообще не применяет проверку сигнатуры официального клиента).
SAFE_DESKTOP_PROFILES: list[dict[str, Any]] = [
    {
        "label": "MacBook Pro (Telegram Desktop)",
        "app_id": 2040,
        "app_hash": "b18441a1ff607e10a989891a5462e627",
        "device": "MacBook Pro",
        "sdk": "macOS 15.1",
        "app_version": "6.6.2 x64",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
        "lang_pack": "tdesktop",
    },
    {
        "label": "MacBook Air (Telegram Desktop)",
        "app_id": 2040,
        "app_hash": "b18441a1ff607e10a989891a5462e627",
        "device": "MacBook Air",
        "sdk": "macOS 14.7",
        "app_version": "6.6.2 x64",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
        "lang_pack": "tdesktop",
    },
    {
        "label": "Desktop PC (Telegram Desktop)",
        "app_id": 2040,
        "app_hash": "b18441a1ff607e10a989891a5462e627",
        "device": "Desktop",
        "sdk": "Windows 11 x64",
        "app_version": "6.6.2 x64",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
        "lang_pack": "tdesktop",
    },
]

DEFINITELY_DEAD_ERRORS = (
    AuthKeyUnregisteredError,
    AuthKeyDuplicatedError,
    SessionRevokedError,
    UserDeactivatedError,
    UserDeactivatedBanError,
)


async def _get_custom_api_creds() -> tuple[int, str]:
    if TG_API_ID and TG_API_HASH:
        return int(TG_API_ID), str(TG_API_HASH)
    raw_id = await db.get_setting("custom_api_id", "")
    raw_hash = await db.get_setting("custom_api_hash", "")
    if raw_id.isdigit() and int(raw_id) > 0 and len(raw_hash) >= 16:
        return int(raw_id), raw_hash.strip()
    return 0, ""


async def _pick_safe_profile_async() -> dict[str, Any]:
    profile = dict(random.choice(SAFE_DESKTOP_PROFILES))
    c_id, c_hash = await _get_custom_api_creds()
    if c_id and c_hash:
        profile["app_id"] = c_id
        profile["app_hash"] = c_hash
        profile["lang_pack"] = ""
        profile["label"] = f"{profile['device']} (Personal API)"
    return profile


def _pick_safe_profile_sync() -> dict[str, Any]:
    profile = dict(random.choice(SAFE_DESKTOP_PROFILES))
    if TG_API_ID and TG_API_HASH:
        profile["app_id"] = int(TG_API_ID)
        profile["app_hash"] = str(TG_API_HASH)
        profile["lang_pack"] = ""
        profile["label"] = f"{profile['device']} (Personal API)"
    return profile


def _load_json_meta(json_path: str) -> dict[str, Any]:
    if not json_path:
        return {}
    p = Path(json_path)
    if not p.exists():
        return {}
    try:
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.warning("Не удалось прочитать JSON %s: %s", json_path, e)
        return {}


def ensure_session_meta(session_path: str, json_path: str = "") -> tuple[dict[str, Any], str]:
    """Ensures every .session has a persistent .json device fingerprint so parameters NEVER
    mutate between connections. Preserves original .json untouched if present."""
    target_json = Path(json_path) if json_path else Path(session_path).with_suffix(".json")
    meta = _load_json_meta(str(target_json))

    if meta.get("app_id") and meta.get("app_hash") and meta.get("device"):
        return meta, str(target_json)

    profile = _pick_safe_profile_sync()
    merged = {
        "app_id": int(meta.get("app_id") or meta.get("api_id") or profile["app_id"]),
        "app_hash": str(meta.get("app_hash") or meta.get("api_hash") or profile["app_hash"]),
        "device": str(meta.get("device") or profile["device"]),
        "sdk": str(meta.get("sdk") or profile["sdk"]),
        "app_version": str(meta.get("app_version") or profile["app_version"]),
        "lang_code": str(meta.get("lang_code") or profile["lang_code"]),
        "system_lang_code": str(meta.get("system_lang_code") or profile["system_lang_code"]),
        "lang_pack": str(meta.get("lang_pack", profile.get("lang_pack", ""))),
    }
    for k, v in meta.items():
        if k not in merged:
            merged[k] = v

    try:
        target_json.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("Не удалось сохранить метаданные сессии %s: %s", target_json, e)

    return merged, str(target_json)


def extract_twofa_from_json(json_path: str) -> str:
    meta = _load_json_meta(json_path)
    for key in ("twoFA", "twofa", "password", "cloud_password", "2fa"):
        val = meta.get(key)
        if val:
            return str(val).strip()
    return ""


def is_account_recently_checked(acc: dict[str, Any], max_age_minutes: int = 30) -> bool:
    """Returns True if account was already checked/logged-in recently so we don't spam
    redundant MTProto connections on the account right before purchase."""
    raw = acc.get("last_checked_at")
    if not raw:
        return False
    try:
        if isinstance(raw, datetime):
            dt = raw
        else:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
        else:
            now = datetime.now(timezone.utc)
        age_sec = (now - dt).total_seconds()
        return 0 <= age_sec <= (max_age_minutes * 60)
    except Exception:
        return False


def _build_client(
    session_path: str,
    meta: dict[str, Any],
    proxy_tuple: Optional[tuple] = None,
) -> TelegramClient:
    api_id = int(meta["app_id"])
    api_hash = str(meta["app_hash"])

    session_str = str(session_path)
    if session_str.endswith(".session"):
        session_str = session_str[:-8]

    kwargs: dict[str, Any] = {
        "device_model": str(meta["device"]),
        "system_version": str(meta["sdk"]),
        "app_version": str(meta["app_version"]),
        "lang_code": str(meta.get("lang_code", "ru")),
        "system_lang_code": str(meta.get("system_lang_code", "ru-RU")),
        "connection_retries": 1,
        "retry_delay": 1,
        "timeout": 10,
        "use_ipv6": False,
        "receive_updates": False,
    }
    if proxy_tuple:
        kwargs["proxy"] = proxy_tuple

    client = TelegramClient(session_str, api_id, api_hash, **kwargs)

    lang_pack = str(meta.get("lang_pack") or "")
    if not lang_pack and api_id == 2040:
        lang_pack = "tdesktop"
    if hasattr(client, "_init_request"):
        try:
            if lang_pack:
                client._init_request.lang_pack = lang_pack
            if api_id == 2040:
                client._init_request.params = JsonObject(
                    [JsonObjectValue("tz_offset", JsonNumber(10800))]
                )
        except Exception:
            pass

    return client


async def _safe_disconnect(client: Optional[TelegramClient]) -> None:
    if client is None:
        return
    try:
        await asyncio.wait_for(client.disconnect(), timeout=4.0)
    except Exception:
        pass
    try:
        if getattr(client, "session", None) is not None and hasattr(client.session, "close"):
            client.session.close()
    except Exception:
        pass


def _is_network_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError)):
        return True
    if any(k in name for k in ("proxy", "socks", "timeout", "connection")):
        return True
    if any(k in msg for k in ("proxy", "socks", "timed out", "unreachable", "connection")):
        return True
    return False


def safe_delete_session_files(session_path: str, json_path: str = "") -> None:
    candidates = []
    if session_path:
        p = Path(session_path)
        candidates.append(p)
        candidates.append(Path(f"{session_path}-journal"))
        candidates.append(p.with_suffix(".json"))
        if not session_path.endswith(".session"):
            candidates.append(Path(f"{session_path}.session"))
            candidates.append(Path(f"{session_path}.session-journal"))
    if json_path:
        candidates.append(Path(json_path))

    for path in candidates:
        try:
            if path.exists():
                path.unlink()
        except Exception as e:
            logger.warning("Не удалось удалить файл %s: %s", path, e)


def materialize_account_files(acc: dict[str, Any]) -> tuple[str, str]:
    """Ensures .session and .json files exist locally on disk by restoring them from DB blobs
    if the container filesystem was wiped."""
    sess_path = str(acc.get("session_path") or "")
    json_path = str(acc.get("json_path") or "")
    sess_bytes = acc.get("session_data")
    json_text = str(acc.get("json_data") or "")

    if not sess_path or not Path(sess_path).exists():
        if sess_bytes:
            target_sess = SESSIONS_DIR / f"db_acc_{acc['id']}.session"
            target_sess.write_bytes(bytes(sess_bytes))
            sess_path = str(target_sess)

    if (not json_path or not Path(json_path).exists()) and json_text:
        target_json = (
            Path(sess_path).with_suffix(".json")
            if sess_path
            else SESSIONS_DIR / f"db_acc_{acc['id']}.json"
        )
        target_json.write_text(json_text, encoding="utf-8")
        json_path = str(target_json)

    return sess_path, json_path


@dataclass
class PendingLogin:
    client: TelegramClient
    phone: str
    phone_code_hash: str
    session_path: str
    json_path: str
    device_label: str
    country_id: int
    vpn_name: str
    tunnel: Optional[XrayTunnel] = None


class TelethonManager:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._pending_logins: dict[int, PendingLogin] = {}

    def _get_lock(self, session_path: str) -> asyncio.Lock:
        key = os.path.abspath(session_path)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def validate_session(
        self, session_path: str, json_path: str = "", account_id: Optional[int] = None
    ) -> tuple[bool, str, str, bool]:
        """Checks whether a .session file is alive and authorized.
        Returns (is_valid, phone, error_message, is_definitely_dead)."""
        if not session_path or not Path(session_path).exists():
            return False, "", "Файл сессии не найден на диске", True

        meta, ensured_json = ensure_session_meta(session_path, json_path)

        async def _op(proxy_tuple: Optional[tuple]) -> tuple[bool, str, str, bool]:
            client: Optional[TelegramClient] = None
            try:
                client = _build_client(session_path, meta, proxy_tuple)
                await asyncio.wait_for(client.connect(), timeout=12)
                if not await asyncio.wait_for(client.is_user_authorized(), timeout=8):
                    return False, "", "Сессия не авторизована (вылетела или удалена)", True
                me = await asyncio.wait_for(client.get_me(), timeout=8)
                phone = f"+{me.phone}" if me and me.phone else "Не указан"
                return True, phone, "", False
            except DEFINITELY_DEAD_ERRORS as e:
                return False, "", f"Сессия отозвана/забанена: {e}", True
            finally:
                await _safe_disconnect(client)

        async def _locked() -> tuple[bool, str, str, bool]:
            async with self._get_lock(session_path):
                res = await vpn_manager.run_with_rotation(_op, _is_network_error)
                if res[0] and account_id:
                    await db.sync_account_session_from_disk(
                        account_id, session_path, ensured_json, touch_checked=True
                    )
                return res

        try:
            return await asyncio.wait_for(_locked(), timeout=25)
        except Exception as e:
            logger.warning("Временная ошибка проверки сессии %s: %s", session_path, e)
            return False, "", str(e), False

    async def get_login_codes(
        self,
        session_path: str,
        json_path: str = "",
        limit: int = 8,
        account_id: Optional[int] = None,
    ) -> tuple[bool, list[dict[str, str]], str]:
        """Reads recent login codes from Telegram service chat (777000)."""
        if not session_path or not Path(session_path).exists():
            return False, [], "Файл сессии уже удалён."

        meta, ensured_json = ensure_session_meta(session_path, json_path)

        async def _op(proxy_tuple: Optional[tuple]) -> tuple[bool, list[dict[str, str]], str]:
            client: Optional[TelegramClient] = None
            try:
                client = _build_client(session_path, meta, proxy_tuple)
                await asyncio.wait_for(client.connect(), timeout=12)
                if not await asyncio.wait_for(client.is_user_authorized(), timeout=8):
                    return False, [], "Сессия больше не авторизована."

                codes: list[dict[str, str]] = []
                messages = await asyncio.wait_for(client.get_messages(777000, limit=limit), timeout=10)
                for msg in messages:
                    text = msg.message or ""
                    match = CODE_REGEX.search(text)
                    if match:
                        code_val = match.group(1) or match.group(2)
                        if code_val:
                            dt = msg.date.strftime("%d.%m %H:%M:%S") if msg.date else ""
                            codes.append({"code": code_val, "date": dt})
                return True, codes, ""
            finally:
                await _safe_disconnect(client)

        async def _locked() -> tuple[bool, list[dict[str, str]], str]:
            async with self._get_lock(session_path):
                res = await vpn_manager.run_with_rotation(_op, _is_network_error)
                if res[0] and account_id:
                    await db.sync_account_session_from_disk(
                        account_id, session_path, ensured_json, touch_checked=True
                    )
                return res

        try:
            return await asyncio.wait_for(_locked(), timeout=25)
        except Exception as e:
            logger.warning("Ошибка чтения кодов %s: %s", session_path, e)
            return False, [], str(e)

    async def logout_and_delete(
        self, session_path: str, json_path: str = ""
    ) -> tuple[bool, str]:
        """Logs out the bot's Telethon session from the Telegram account and deletes local files."""
        async def _locked() -> tuple[bool, str]:
            async with self._get_lock(session_path):
                logged_out = False
                err_msg = ""

                if session_path and Path(session_path).exists():
                    meta, _ = ensure_session_meta(session_path, json_path)

                    async def _op(proxy_tuple: Optional[tuple]) -> bool:
                        client: Optional[TelegramClient] = None
                        try:
                            client = _build_client(session_path, meta, proxy_tuple)
                            await asyncio.wait_for(client.connect(), timeout=12)
                            if await asyncio.wait_for(client.is_user_authorized(), timeout=8):
                                await asyncio.wait_for(client.log_out(), timeout=8)
                            return True
                        finally:
                            await _safe_disconnect(client)

                    try:
                        logged_out = await vpn_manager.run_with_rotation(_op, _is_network_error)
                    except Exception as e:
                        logger.warning("Ошибка log_out для %s: %s", session_path, e)
                        err_msg = str(e)
                else:
                    logged_out = True

                safe_delete_session_files(session_path, json_path)
                return logged_out, err_msg

        try:
            return await asyncio.wait_for(_locked(), timeout=25)
        except Exception as e:
            safe_delete_session_files(session_path, json_path)
            return False, str(e)

    # ---------------- INTERACTIVE ADMIN LOGIN (PHONE -> CODE -> 2FA) ----------------

    async def cancel_login(self, admin_id: int) -> None:
        pending = self._pending_logins.pop(admin_id, None)
        if pending is None:
            return
        await _safe_disconnect(pending.client)
        if pending.tunnel:
            await pending.tunnel.stop()
        safe_delete_session_files(pending.session_path, pending.json_path)

    async def start_phone_login(
        self, admin_id: int, phone: str, country_id: int
    ) -> tuple[bool, str, str, str]:
        """Starts login on one persistent VPN/proxy tunnel + safe Desktop/Personal API profile."""
        await self.cancel_login(admin_id)

        clean_phone = re.sub(r"[^\d+]", "", phone.strip())
        if not clean_phone.startswith("+"):
            clean_phone = f"+{clean_phone}"

        uid_hex = uuid.uuid4().hex
        session_file = SESSIONS_DIR / f"acc_{uid_hex}.session"
        json_file = SESSIONS_DIR / f"acc_{uid_hex}.json"

        profile = await _pick_safe_profile_async()
        device_label = str(profile.pop("label", profile["device"]))
        json_file.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")

        client: Optional[TelegramClient] = None
        tunnel: Optional[XrayTunnel] = None
        try:
            proxy_tuple, srv, tunnel = await vpn_manager.start_persistent_tunnel()
            vpn_name = srv["name"] if srv else "Прямое подключение (сервер)"

            client = _build_client(str(session_file), profile, proxy_tuple)
            await asyncio.wait_for(client.connect(), timeout=15)
            sent = await asyncio.wait_for(client.send_code_request(clean_phone), timeout=15)

            self._pending_logins[admin_id] = PendingLogin(
                client=client,
                phone=clean_phone,
                phone_code_hash=sent.phone_code_hash,
                session_path=str(session_file),
                json_path=str(json_file),
                device_label=device_label,
                country_id=country_id,
                vpn_name=vpn_name,
                tunnel=tunnel,
            )
            return True, clean_phone, device_label, vpn_name
        except PhoneNumberInvalidError:
            await self._cleanup_failed_client(client, tunnel, str(session_file), str(json_file))
            return False, "Неверный формат номера телефона.", "", ""
        except PhoneNumberBannedError:
            await self._cleanup_failed_client(client, tunnel, str(session_file), str(json_file))
            return False, "Этот номер забанен в Telegram.", "", ""
        except FloodWaitError as e:
            await self._cleanup_failed_client(client, tunnel, str(session_file), str(json_file))
            return False, f"Флуд-лимит Telegram. Подождите {e.seconds} сек.", "", ""
        except Exception as e:
            await self._cleanup_failed_client(client, tunnel, str(session_file), str(json_file))
            return False, f"Ошибка отправки кода: {e}", "", ""

    async def submit_login_code(
        self, admin_id: int, code: str
    ) -> dict[str, Any]:
        pending = self._pending_logins.get(admin_id)
        if not pending:
            return {"status": "error", "error": "Сессия входа не найдена. Начните заново."}

        clean_code = re.sub(r"\D", "", code)
        if not clean_code:
            return {"status": "retry", "error": "Код должен состоять из цифр. Попробуйте ещё раз:"}

        try:
            await asyncio.wait_for(
                pending.client.sign_in(
                    phone=pending.phone,
                    code=clean_code,
                    phone_code_hash=pending.phone_code_hash,
                ),
                timeout=15,
            )
            await asyncio.sleep(0.8)
            me = await asyncio.wait_for(pending.client.get_me(), timeout=10)
            phone = f"+{me.phone}" if me and me.phone else pending.phone
            return await self._finish_login(admin_id, pending, phone, twofa_password="")
        except SessionPasswordNeededError:
            return {"status": "need_password"}
        except PhoneCodeInvalidError:
            return {"status": "retry", "error": "❌ Неверный код. Проверьте цифры и попробуйте ещё раз:"}
        except PhoneCodeExpiredError:
            await self.cancel_login(admin_id)
            return {
                "status": "error",
                "error": "❌ Код аннулирован Telegram (возможно, код был переслан текстом в чате). Используйте кнопочную клавиатуру ниже!",
            }
        except FloodWaitError as e:
            await self.cancel_login(admin_id)
            return {"status": "error", "error": f"Флуд-лимит Telegram ({e.seconds} сек)."}
        except Exception as e:
            await self.cancel_login(admin_id)
            return {"status": "error", "error": f"Ошибка входа: {e}"}

    async def submit_login_password(
        self, admin_id: int, password: str
    ) -> dict[str, Any]:
        pending = self._pending_logins.get(admin_id)
        if not pending:
            return {"status": "error", "error": "Сессия входа не найдена. Начните заново."}

        try:
            await asyncio.wait_for(pending.client.sign_in(password=password), timeout=15)
            await asyncio.sleep(0.8)
            me = await asyncio.wait_for(pending.client.get_me(), timeout=10)
            phone = f"+{me.phone}" if me and me.phone else pending.phone
            meta = _load_json_meta(pending.json_path)
            meta["twoFA"] = password
            Path(pending.json_path).write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return await self._finish_login(admin_id, pending, phone, twofa_password=password)
        except PasswordHashInvalidError:
            return {"status": "retry", "error": "❌ Неверный облачный пароль (2FA). Введите ещё раз:"}
        except Exception as e:
            await self.cancel_login(admin_id)
            return {"status": "error", "error": f"Ошибка 2FA: {e}"}

    async def _finish_login(
        self,
        admin_id: int,
        pending: PendingLogin,
        phone: str,
        twofa_password: str,
    ) -> dict[str, Any]:
        await _safe_disconnect(pending.client)
        if pending.tunnel:
            await pending.tunnel.stop()
        self._pending_logins.pop(admin_id, None)
        return {
            "status": "ok",
            "phone": phone,
            "session_path": pending.session_path,
            "json_path": pending.json_path,
            "country_id": pending.country_id,
            "twofa_password": twofa_password,
            "device_label": pending.device_label,
            "vpn_name": pending.vpn_name,
        }

    async def close_all_pending(self) -> None:
        for admin_id in list(self._pending_logins.keys()):
            await self.cancel_login(admin_id)

    @staticmethod
    async def _cleanup_failed_client(
        client: Optional[TelegramClient],
        tunnel: Optional[XrayTunnel],
        session_path: str,
        json_path: str,
    ) -> None:
        await _safe_disconnect(client)
        if tunnel is not None:
            await tunnel.stop()
        safe_delete_session_files(session_path, json_path)


tg_manager = TelethonManager()

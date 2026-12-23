import asyncio
import json
import logging
import os
import random
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from telethon import TelegramClient
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)

from config import SESSIONS_DIR, TG_API_HASH, TG_API_ID
from vpn_manager import XrayTunnel, vpn_manager

logger = logging.getLogger(__name__)

CODE_REGEX = re.compile(r"(?:code|код)[^0-9]{0,20}(\d{5,6})|\b(\d{5})\b", re.IGNORECASE)

# Официальные открытые клиенты Telegram с реалистичными и согласованными профилями устройств.
# Критично для антифрода: профиль генерируется ОДИН раз и сохраняется в .json рядом с .session,
# чтобы при каждом подключении auth_key использовал одни и те же api_id/device/sdk/app_version!
OFFICIAL_DEVICE_PROFILES: list[dict[str, Any]] = [
    # --- iPhone (Telegram iOS) ---
    {
        "label": "iPhone 15 Pro",
        "app_id": 8,
        "app_hash": "7245de8e747a0d6fbe11f7cc14fcc0bb",
        "device": "iPhone 15 Pro",
        "sdk": "17.6.1",
        "app_version": "11.1",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    {
        "label": "iPhone 14 Pro",
        "app_id": 8,
        "app_hash": "7245de8e747a0d6fbe11f7cc14fcc0bb",
        "device": "iPhone 14 Pro",
        "sdk": "17.5.1",
        "app_version": "11.0.2",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    {
        "label": "iPhone 15",
        "app_id": 8,
        "app_hash": "7245de8e747a0d6fbe11f7cc14fcc0bb",
        "device": "iPhone 15",
        "sdk": "18.0.1",
        "app_version": "11.2",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    # --- MacBook (Telegram macOS) ---
    {
        "label": "MacBook Pro",
        "app_id": 2834,
        "app_hash": "68875f756c9b437a8b916ca3de215815",
        "device": "MacBook Pro",
        "sdk": "macOS 14.6.1",
        "app_version": "10.15.2",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    {
        "label": "MacBook Air",
        "app_id": 2834,
        "app_hash": "68875f756c9b437a8b916ca3de215815",
        "device": "MacBook Air",
        "sdk": "macOS 14.5",
        "app_version": "10.14.4",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    # --- MacBook Desktop (Telegram Desktop) ---
    {
        "label": "MacBook Pro (Desktop)",
        "app_id": 2040,
        "app_hash": "b18441a1ff607e10a989891a5462e627",
        "device": "MacBook Pro",
        "sdk": "macOS 14.6.1",
        "app_version": "5.5.5 x64",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    # --- Android (Telegram Android) ---
    {
        "label": "Samsung Galaxy S23 Ultra",
        "app_id": 6,
        "app_hash": "eb06d4abfb49dc3eeb1aeb98ae0f581e",
        "device": "Samsung SM-S918B",
        "sdk": "SDK 34",
        "app_version": "11.1.0",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
    {
        "label": "Google Pixel 8 Pro",
        "app_id": 6,
        "app_hash": "eb06d4abfb49dc3eeb1aeb98ae0f581e",
        "device": "Google Pixel 8 Pro",
        "sdk": "SDK 34",
        "app_version": "11.1.2",
        "lang_code": "ru",
        "system_lang_code": "ru-RU",
    },
]


def _pick_random_device_profile() -> dict[str, Any]:
    return dict(random.choice(OFFICIAL_DEVICE_PROFILES))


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
    mutate between connections (prevents Telegram antifraud session kickouts)."""
    target_json = Path(json_path) if json_path else Path(session_path).with_suffix(".json")
    meta = _load_json_meta(str(target_json))

    if meta.get("app_id") and meta.get("app_hash") and meta.get("device"):
        return meta, str(target_json)

    # Create or fill missing fields with one consistent official profile
    profile = _pick_random_device_profile()
    merged = {
        "app_id": int(meta.get("app_id") or meta.get("api_id") or TG_API_ID or profile["app_id"]),
        "app_hash": str(meta.get("app_hash") or meta.get("api_hash") or TG_API_HASH or profile["app_hash"]),
        "device": str(meta.get("device") or profile["device"]),
        "sdk": str(meta.get("sdk") or profile["sdk"]),
        "app_version": str(meta.get("app_version") or profile["app_version"]),
        "lang_code": str(meta.get("lang_code") or profile["lang_code"]),
        "system_lang_code": str(meta.get("system_lang_code") or profile["system_lang_code"]),
    }
    # Preserve any extra keys (like twoFA, phone, etc.)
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
        "connection_retries": 2,
        "retry_delay": 1,
        "timeout": 15,
        "use_ipv6": False,
        "receive_updates": False,  # Не флудим update-запросами при коротких подключениях
    }
    if proxy_tuple:
        kwargs["proxy"] = proxy_tuple

    return TelegramClient(session_str, api_id, api_hash, **kwargs)


def _is_network_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError)):
        return True
    if any(k in name for k in ("proxy", "socks", "timeout", "connection")):
        return True
    if any(k in msg for k in ("proxy", "socks", "timed out", "unreachable", "connection", "xray")):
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
    if the container filesystem was wiped (e.g. Render / Koyeb restart)."""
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
        self, session_path: str, json_path: str = ""
    ) -> tuple[bool, str, str]:
        """Checks whether a .session file is alive and authorized using VPN round-robin.
        Returns (is_valid, phone, error_message)."""
        if not Path(session_path).exists():
            return False, "", "Файл сессии не найден на диске"

        meta, _ = ensure_session_meta(session_path, json_path)

        async def _op(proxy_tuple: Optional[tuple]) -> tuple[bool, str, str]:
            client: Optional[TelegramClient] = None
            try:
                client = _build_client(session_path, meta, proxy_tuple)
                await asyncio.wait_for(client.connect(), timeout=15)
                if not await client.is_user_authorized():
                    return False, "", "Сессия не авторизована (вылетела или удалена)"
                me = await client.get_me()
                phone = f"+{me.phone}" if me and me.phone else "Не указан"
                return True, phone, ""
            finally:
                if client is not None:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

        async with self._get_lock(session_path):
            try:
                return await vpn_manager.run_with_rotation(_op, _is_network_error)
            except Exception as e:
                logger.warning("Ошибка проверки сессии %s: %s", session_path, e)
                return False, "", str(e)

    async def get_login_codes(
        self, session_path: str, json_path: str = "", limit: int = 8
    ) -> tuple[bool, list[dict[str, str]], str]:
        """Reads recent login codes from Telegram service chat (777000)."""
        if not Path(session_path).exists():
            return False, [], "Файл сессии уже удалён."

        meta, _ = ensure_session_meta(session_path, json_path)

        async def _op(proxy_tuple: Optional[tuple]) -> tuple[bool, list[dict[str, str]], str]:
            client: Optional[TelegramClient] = None
            try:
                client = _build_client(session_path, meta, proxy_tuple)
                await asyncio.wait_for(client.connect(), timeout=15)
                if not await client.is_user_authorized():
                    return False, [], "Сессия больше не авторизована."

                codes: list[dict[str, str]] = []
                messages = await client.get_messages(777000, limit=limit)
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
                if client is not None:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

        async with self._get_lock(session_path):
            try:
                return await vpn_manager.run_with_rotation(_op, _is_network_error)
            except Exception as e:
                logger.warning("Ошибка чтения кодов %s: %s", session_path, e)
                return False, [], str(e)

    async def logout_and_delete(
        self, session_path: str, json_path: str = ""
    ) -> tuple[bool, str]:
        """Logs out the bot's Telethon session from the Telegram account and deletes local files."""
        async with self._get_lock(session_path):
            logged_out = False
            err_msg = ""

            if Path(session_path).exists():
                meta, _ = ensure_session_meta(session_path, json_path)

                async def _op(proxy_tuple: Optional[tuple]) -> bool:
                    client: Optional[TelegramClient] = None
                    try:
                        client = _build_client(session_path, meta, proxy_tuple)
                        await asyncio.wait_for(client.connect(), timeout=15)
                        if await client.is_user_authorized():
                            await client.log_out()
                        return True
                    finally:
                        if client is not None:
                            try:
                                await client.disconnect()
                            except Exception:
                                pass

                try:
                    logged_out = await vpn_manager.run_with_rotation(_op, _is_network_error)
                except Exception as e:
                    logger.warning("Ошибка log_out для %s: %s", session_path, e)
                    err_msg = str(e)
            else:
                logged_out = True

            safe_delete_session_files(session_path, json_path)
            return logged_out, err_msg

    # ---------------- INTERACTIVE ADMIN LOGIN (PHONE -> CODE -> 2FA) ----------------

    async def cancel_login(self, admin_id: int) -> None:
        pending = self._pending_logins.pop(admin_id, None)
        if pending is None:
            return
        try:
            await pending.client.disconnect()
        except Exception:
            pass
        if pending.tunnel:
            await pending.tunnel.stop()
        safe_delete_session_files(pending.session_path, pending.json_path)

    async def start_phone_login(
        self, admin_id: int, phone: str, country_id: int
    ) -> tuple[bool, str, str, str]:
        """Starts login on one persistent VPN tunnel + one official device profile.
        Returns (ok, phone_or_error, device_label, vpn_name)."""
        await self.cancel_login(admin_id)

        clean_phone = re.sub(r"[^\d+]", "", phone.strip())
        if not clean_phone.startswith("+"):
            clean_phone = f"+{clean_phone}"

        uid_hex = uuid.uuid4().hex
        session_file = SESSIONS_DIR / f"acc_{uid_hex}.session"
        json_file = SESSIONS_DIR / f"acc_{uid_hex}.json"

        profile = _pick_random_device_profile()
        device_label = str(profile.pop("label", profile["device"]))
        json_file.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")

        client: Optional[TelegramClient] = None
        tunnel: Optional[XrayTunnel] = None
        try:
            proxy_tuple, srv, tunnel = await vpn_manager.start_persistent_tunnel()
            vpn_name = srv["name"] if srv else "Прямое подключение"

            client = _build_client(str(session_file), profile, proxy_tuple)
            await asyncio.wait_for(client.connect(), timeout=15)
            sent = await client.send_code_request(clean_phone)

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
        """Returns dict with keys: status ('ok'|'need_password'|'retry'|'error'), ..."""
        pending = self._pending_logins.get(admin_id)
        if not pending:
            return {"status": "error", "error": "Сессия входа не найдена. Начните заново."}

        clean_code = re.sub(r"\D", "", code)
        if not clean_code:
            return {"status": "retry", "error": "Код должен состоять из цифр. Попробуйте ещё раз:"}

        try:
            await pending.client.sign_in(
                phone=pending.phone,
                code=clean_code,
                phone_code_hash=pending.phone_code_hash,
            )
            # Небольшая естественная пауза, один лёгкий get_me() и аккуратный disconnect
            await asyncio.sleep(0.5)
            me = await pending.client.get_me()
            phone = f"+{me.phone}" if me and me.phone else pending.phone
            return await self._finish_login(admin_id, pending, phone, twofa_password="")
        except SessionPasswordNeededError:
            return {"status": "need_password"}
        except PhoneCodeInvalidError:
            return {"status": "retry", "error": "❌ Неверный код. Введите код ещё раз:"}
        except PhoneCodeExpiredError:
            await self.cancel_login(admin_id)
            return {"status": "error", "error": "❌ Код истёк. Начните вход заново."}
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
            await pending.client.sign_in(password=password)
            await asyncio.sleep(0.5)
            me = await pending.client.get_me()
            phone = f"+{me.phone}" if me and me.phone else pending.phone
            # Save twoFA in json metadata as well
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
        try:
            await pending.client.disconnect()
        except Exception:
            pass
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
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        if tunnel is not None:
            await tunnel.stop()
        safe_delete_session_files(session_path, json_path)


tg_manager = TelethonManager()

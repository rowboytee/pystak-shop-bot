import asyncio
import base64
import json
import logging
import os
import shutil
import socket
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
from urllib.parse import parse_qs, unquote, urlparse

import aiohttp
import python_socks

from config import BASE_DIR, PROXY_URL
from database import db

logger = logging.getLogger(__name__)

SUPPORTED_SCHEMES = ("vless", "vmess", "trojan", "ss", "xray_json", "socks5", "socks5h", "socks4", "http", "https")
XRAY_SCHEMES = ("vless", "vmess", "trojan", "ss", "xray_json")
PROXY_OUTBOUND_PROTOCOLS = ("vless", "vmess", "trojan", "shadowsocks", "hysteria")
MAX_CONSECUTIVE_FAILS = 3


def _find_xray_binary() -> Optional[str]:
    local_bin = BASE_DIR / "bin" / ("xray.exe" if os.name == "nt" else "xray")
    if local_bin.exists():
        return str(local_bin)
    found = shutil.which("xray")
    return found


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _b64_decode_str(data: str) -> str:
    s = data.strip().replace("-", "+").replace("_", "/")
    pad = len(s) % 4
    if pad:
        s += "=" * (4 - pad)
    return base64.b64decode(s).decode("utf-8", errors="ignore")


def parse_direct_proxy_tuple(proxy_url: str) -> Optional[tuple]:
    if not proxy_url:
        return None
    try:
        parsed = urlparse(proxy_url)
        scheme = (parsed.scheme or "").lower()
        proxy_type_map = {
            "socks5": python_socks.ProxyType.SOCKS5,
            "socks5h": python_socks.ProxyType.SOCKS5,
            "socks4": python_socks.ProxyType.SOCKS4,
            "http": python_socks.ProxyType.HTTP,
            "https": python_socks.ProxyType.HTTP,
        }
        p_type = proxy_type_map.get(scheme)
        if not p_type or not parsed.hostname or not parsed.port:
            return None
        return (
            p_type,
            parsed.hostname,
            int(parsed.port),
            True,
            unquote(parsed.username) if parsed.username else None,
            unquote(parsed.password) if parsed.password else None,
        )
    except Exception as e:
        logger.warning("Ошибка разбора прокси %s: %s", proxy_url, e)
        return None


def _extract_name_from_uri(uri: str, protocol: str) -> str:
    if protocol == "vmess":
        try:
            raw = _b64_decode_str(uri[len("vmess://") :])
            obj = json.loads(raw)
            ps = str(obj.get("ps") or "").strip()
            if ps:
                return ps
            host = obj.get("add", "vmess")
            return f"VMess ({host})"
        except Exception:
            return "VMess Server"

    parsed = urlparse(uri)
    if parsed.fragment:
        name = unquote(parsed.fragment).strip()
        if name:
            return name
    host = parsed.hostname or "server"
    port = parsed.port or ""
    return f"{protocol.upper()} {host}:{port}".strip(":")


def parse_xray_json_subscription(text: str) -> list[tuple[str, str, str]]:
    """Parses Happ / Xray JSON subscription (list of Xray config objects with 'remarks' & 'outbounds')."""
    stripped = text.strip()
    if not (stripped.startswith("[") or stripped.startswith("{")):
        return []
    try:
        data = json.loads(stripped)
    except Exception:
        return []

    items = data if isinstance(data, list) else [data]
    results: list[tuple[str, str, str]] = []
    seen_names: set[str] = set()

    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue
        outbounds = item.get("outbounds")
        if not isinstance(outbounds, list):
            continue

        chosen_ob = None
        for ob in outbounds:
            if isinstance(ob, dict) and str(ob.get("protocol", "")).lower() in PROXY_OUTBOUND_PROTOCOLS:
                chosen_ob = dict(ob)
                break
        if not chosen_ob:
            continue

        chosen_ob["tag"] = "proxy"
        name = str(item.get("remarks") or f"Server #{idx}").strip()
        # Avoid empty or duplicate names
        if name in seen_names:
            name = f"{name} ({idx})"
        seen_names.add(name)

        uri = "xray_json://" + json.dumps(chosen_ob, separators=(",", ":"), ensure_ascii=False)
        results.append((name, uri, "xray_json"))

    return results


def parse_vpn_lines(text: str) -> list[tuple[str, str, str]]:
    """Extracts (name, uri, protocol) tuples from raw text, Happ JSON config, or base64 subscription."""
    json_servers = parse_xray_json_subscription(text)
    if json_servers:
        return json_servers

    stripped = text.strip()
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]

    # If the whole payload looks like base64 subscription content, decode it
    if len(lines) == 1 and "://" not in lines[0]:
        try:
            decoded = _b64_decode_str(lines[0])
            if "://" in decoded:
                lines = [ln.strip() for ln in decoded.splitlines() if ln.strip()]
        except Exception:
            pass

    results: list[tuple[str, str, str]] = []
    for line in lines:
        if "://" not in line:
            continue
        scheme = line.split("://", 1)[0].lower().strip()
        if scheme not in SUPPORTED_SCHEMES:
            continue
        # Ignore http/https subscription URLs here (handled by fetch_subscription_links)
        if scheme in ("http", "https") and ("@" not in line and ":" not in urlparse(line).netloc):
            continue
        name = _extract_name_from_uri(line, scheme)
        results.append((name, line, scheme))
    return results


async def fetch_subscription_or_parse(raw_input: str) -> tuple[list[tuple[str, str, str]], str]:
    """Accepts raw VPN links OR a Happ/Xray subscription URL (https://...).
    Returns (servers_list, error_message)."""
    text = raw_input.strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Check if single line is an http(s) subscription URL (no proxy credentials, has path/domain)
    if len(lines) == 1 and (lines[0].startswith("https://") or lines[0].startswith("http://")):
        parsed = urlparse(lines[0])
        if not parsed.username and not parsed.port:
            try:
                headers = {"User-Agent": "Happ/2.0 (Windows; Xray)"}
                timeout = aiohttp.ClientTimeout(total=15)
                async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                    async with session.get(lines[0]) as resp:
                        if resp.status != 200:
                            return [], f"Подписка вернула HTTP {resp.status}"
                        body = await resp.text()
                servers = parse_vpn_lines(body)
                if not servers:
                    return [], "В подписке не найдено поддерживаемых ключей (vless/vmess/trojan/ss)."
                return servers, ""
            except Exception as e:
                return [], f"Не удалось загрузить подписку: {e}"

    servers = parse_vpn_lines(text)
    if not servers:
        return [], "Не найдено ни одного валидного ключа (поддерживаются vless://, vmess://, trojan://, ss://, socks5://, http:// и ссылки подписок Happ)."
    return servers, ""


# ---------------- XRAY OUTBOUND BUILDER ----------------


def _build_stream_settings(params: dict[str, list[str]], server_host: str) -> dict[str, Any]:
    def gp(key: str, default: str = "") -> str:
        vals = params.get(key)
        return vals[0] if vals else default

    network = gp("type", "tcp").lower()
    security = gp("security", "none").lower()

    stream: dict[str, Any] = {"network": network, "security": security}

    if security == "tls":
        sni = gp("sni") or gp("peer") or server_host
        fp = gp("fp", "chrome")
        alpn_raw = gp("alpn")
        tls_cfg: dict[str, Any] = {
            "serverName": sni,
            "allowInsecure": gp("allowInsecure", "0") in ("1", "true"),
        }
        if fp:
            tls_cfg["fingerprint"] = fp
        if alpn_raw:
            tls_cfg["alpn"] = [a.strip() for a in alpn_raw.split(",") if a.strip()]
        stream["tlsSettings"] = tls_cfg
    elif security == "reality":
        stream["realitySettings"] = {
            "serverName": gp("sni") or server_host,
            "fingerprint": gp("fp", "chrome"),
            "publicKey": gp("pbk"),
            "shortId": gp("sid"),
            "spiderX": gp("spx", "/"),
        }

    if network == "ws":
        ws_cfg: dict[str, Any] = {"path": gp("path", "/")}
        host_hdr = gp("host")
        if host_hdr:
            ws_cfg["headers"] = {"Host": host_hdr}
        stream["wsSettings"] = ws_cfg
    elif network == "grpc":
        stream["grpcSettings"] = {
            "serviceName": gp("serviceName") or gp("path"),
            "multiMode": gp("mode") == "multi",
        }
    elif network == "httpupgrade":
        hu_cfg: dict[str, Any] = {"path": gp("path", "/")}
        host_hdr = gp("host")
        if host_hdr:
            hu_cfg["host"] = host_hdr
        stream["httpupgradeSettings"] = hu_cfg
    elif network == "xhttp" or network == "splithttp":
        xh_cfg: dict[str, Any] = {"path": gp("path", "/")}
        host_hdr = gp("host")
        if host_hdr:
            xh_cfg["host"] = host_hdr
        stream["xhttpSettings"] = xh_cfg
    elif network == "tcp" and gp("headerType") == "http":
        stream["tcpSettings"] = {
            "header": {
                "type": "http",
                "request": {
                    "path": [gp("path", "/")],
                    "headers": {"Host": [gp("host") or server_host]},
                },
            }
        }

    return stream


def _normalize_xray_outbound(outbound: dict[str, Any]) -> dict[str, Any]:
    """Normalizes legacy Xray vnext format for Xray 26.x (flat VLESS settings)."""
    ob = dict(outbound)
    proto = str(ob.get("protocol", "")).lower()
    settings = ob.get("settings")
    if proto == "vless" and isinstance(settings, dict) and "vnext" in settings:
        vnext = settings.get("vnext")
        if isinstance(vnext, list) and vnext:
            node = vnext[0]
            users = node.get("users") or [{}]
            user = users[0] if isinstance(users, list) and users else {}
            flat: dict[str, Any] = {
                "address": node.get("address", ""),
                "port": int(node.get("port", 443)),
                "id": user.get("id", ""),
                "encryption": user.get("encryption", "none"),
            }
            if user.get("flow"):
                flat["flow"] = user["flow"]
            if user.get("level") is not None:
                flat["level"] = user["level"]
            ob["settings"] = flat
    # Remove any unknown/custom fields that newer Xray might reject
    stream = ob.get("streamSettings")
    if isinstance(stream, dict):
        stream = dict(stream)
        sockopt = stream.get("sockopt")
        if isinstance(sockopt, dict) and "dialerProxy" in sockopt:
            sockopt = dict(sockopt)
            sockopt.pop("dialerProxy", None)
            stream["sockopt"] = sockopt
        ob["streamSettings"] = stream
    return ob


def build_xray_outbound(uri: str) -> dict[str, Any]:
    scheme = uri.split("://", 1)[0].lower()

    if scheme == "xray_json":
        return _normalize_xray_outbound(json.loads(uri[len("xray_json://") :]))

    if scheme == "vless":
        parsed = urlparse(uri)
        params = parse_qs(parsed.query)
        user_id = unquote(parsed.username or "")
        host = parsed.hostname or ""
        port = int(parsed.port or 443)
        flat_settings: dict[str, Any] = {
            "address": host,
            "port": port,
            "id": user_id,
            "encryption": (params.get("encryption") or ["none"])[0],
        }
        flow = (params.get("flow") or [""])[0]
        if flow:
            flat_settings["flow"] = flow
        return {
            "protocol": "vless",
            "settings": flat_settings,
            "streamSettings": _build_stream_settings(params, host),
        }

    if scheme == "trojan":
        parsed = urlparse(uri)
        params = parse_qs(parsed.query)
        password = unquote(parsed.username or "")
        host = parsed.hostname or ""
        port = int(parsed.port or 443)
        if "security" not in params:
            params["security"] = ["tls"]
        return {
            "protocol": "trojan",
            "settings": {"servers": [{"address": host, "port": port, "password": password}]},
            "streamSettings": _build_stream_settings(params, host),
        }

    if scheme == "vmess":
        raw = _b64_decode_str(uri[len("vmess://") :])
        obj = json.loads(raw)
        host = str(obj["add"])
        port = int(obj["port"])
        params: dict[str, list[str]] = {
            "type": [str(obj.get("net") or "tcp")],
            "security": ["tls" if str(obj.get("tls") or "").lower() == "tls" else "none"],
            "sni": [str(obj.get("sni") or obj.get("host") or host)],
            "host": [str(obj.get("host") or "")],
            "path": [str(obj.get("path") or "/")],
            "fp": [str(obj.get("fp") or "chrome")],
            "headerType": [str(obj.get("type") or "")],
        }
        return {
            "protocol": "vmess",
            "settings": {
                "vnext": [
                    {
                        "address": host,
                        "port": port,
                        "users": [
                            {
                                "id": str(obj["id"]),
                                "alterId": int(obj.get("aid") or 0),
                                "security": str(obj.get("scy") or "auto"),
                            }
                        ],
                    }
                ]
            },
            "streamSettings": _build_stream_settings(params, host),
        }

    if scheme == "ss":
        # SIP002: ss://base64(method:pass)@host:port#name OR legacy ss://base64(method:pass@host:port)#name
        body = uri[len("ss://") :].split("#", 1)[0].split("?", 1)[0]
        if "@" in body:
            creds_part, addr_part = body.rsplit("@", 1)
            creds = unquote(creds_part)
            if ":" not in creds:
                creds = _b64_decode_str(creds)
            method, password = creds.split(":", 1)
        else:
            decoded = _b64_decode_str(body)
            creds, addr_part = decoded.rsplit("@", 1)
            method, password = creds.split(":", 1)
        host, port_s = addr_part.rsplit(":", 1)
        host = host.strip("[]")
        return {
            "protocol": "shadowsocks",
            "settings": {
                "servers": [
                    {
                        "address": host,
                        "port": int(port_s),
                        "method": method,
                        "password": password,
                    }
                ]
            },
        }

    raise ValueError(f"Неподдерживаемый протокол Xray: {scheme}")


# ---------------- TUNNEL LIFECYCLE & ROUND-ROBIN MANAGER ----------------


class XrayTunnel:
    def __init__(self, uri: str) -> None:
        self.uri = uri
        self.port: int = 0
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._cfg_path: Optional[Path] = None

    async def start(self) -> tuple:
        xray_bin = _find_xray_binary()
        if not xray_bin:
            raise RuntimeError(
                "Не найден бинарник xray (bin/xray.exe). Установите Xray-core для работы с ключами Happ."
            )

        outbound = build_xray_outbound(self.uri)
        self.port = _find_free_port()

        config = {
            "log": {"loglevel": "none"},
            "inbounds": [
                {
                    "listen": "127.0.0.1",
                    "port": self.port,
                    "protocol": "socks",
                    "settings": {"auth": "noauth", "udp": True},
                }
            ],
            "outbounds": [outbound],
        }

        fd, tmp_name = tempfile.mkstemp(prefix="xray_", suffix=".json")
        os.close(fd)
        self._cfg_path = Path(tmp_name)
        self._cfg_path.write_text(json.dumps(config), encoding="utf-8")

        creationflags = getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0)
        if os.name == "nt":
            import subprocess
            creationflags = subprocess.CREATE_NO_WINDOW

        self._proc = await asyncio.create_subprocess_exec(
            xray_bin,
            "run",
            "-c",
            str(self._cfg_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )

        # Wait up to 3.5s for SOCKS5 port to open
        for _ in range(35):
            if self._proc.returncode is not None:
                rc = self._proc.returncode
                err_bytes = await self._proc.stderr.read() if self._proc.stderr else b""
                err_txt = err_bytes.decode("utf-8", errors="ignore").strip()[:300]
                await self.stop()
                raise RuntimeError(f"Xray завершился с ошибкой ({rc}): {err_txt}")
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection("127.0.0.1", self.port), timeout=0.2
                )
                writer.close()
                await writer.wait_closed()
                return (python_socks.ProxyType.SOCKS5, "127.0.0.1", self.port, True, None, None)
            except Exception:
                await asyncio.sleep(0.1)

        await self.stop()
        raise RuntimeError("Таймаут запуска локального туннеля Xray")

    async def stop(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.returncode is None:
                    self._proc.terminate()
                    try:
                        await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        self._proc.kill()
            except Exception:
                pass
            self._proc = None

        if self._cfg_path is not None:
            try:
                if self._cfg_path.exists():
                    self._cfg_path.unlink()
            except Exception:
                pass
            self._cfg_path = None


class VPNManager:
    def __init__(self) -> None:
        self._rr_lock = asyncio.Lock()
        self._notify_callback: Optional[Callable[[str], Awaitable[None]]] = None

    def set_notifier(self, callback: Callable[[str], Awaitable[None]]) -> None:
        self._notify_callback = callback

    async def _notify_admin(self, text: str) -> None:
        if self._notify_callback:
            try:
                await self._notify_callback(text)
            except Exception:
                pass

    async def get_round_robin_servers(self) -> list[dict[str, Any]]:
        """Returns VPN servers rotated so the server right after last used comes first.
        Automatically skips Xray-based servers if xray binary is not installed (e.g. Railway PaaS)."""
        async with self._rr_lock:
            all_servers = await db.list_vpn_servers()
            if not all_servers:
                return []

            has_xray = bool(_find_xray_binary())
            servers = [
                s for s in all_servers
                if has_xray or str(s["protocol"]).lower() not in XRAY_SCHEMES
            ]
            if not servers:
                return []

            cursor_raw = await db.get_setting("vpn_rr_cursor", "0")
            try:
                last_id = int(cursor_raw)
            except ValueError:
                last_id = 0

            # Find first server with id > last_id; wrap around to index 0 if none
            start_idx = 0
            for idx, srv in enumerate(servers):
                if int(srv["id"]) > last_id:
                    start_idx = idx
                    break

            ordered = servers[start_idx:] + servers[:start_idx]
            # Advance cursor immediately so concurrent tasks pick different servers in a circle!
            await db.set_setting("vpn_rr_cursor", str(ordered[0]["id"]))
            return ordered

    @asynccontextmanager
    async def open_server_tunnel(
        self, server: dict[str, Any]
    ) -> AsyncIterator[tuple]:
        protocol = str(server["protocol"]).lower()
        uri = str(server["uri"])
        if protocol in XRAY_SCHEMES:
            tunnel = XrayTunnel(uri)
            proxy_tuple = await tunnel.start()
            try:
                yield proxy_tuple
            finally:
                await tunnel.stop()
        else:
            proxy_tuple = parse_direct_proxy_tuple(uri)
            if not proxy_tuple:
                raise RuntimeError(f"Некорректный прокси URI: {uri}")
            yield proxy_tuple

    async def start_persistent_tunnel(
        self,
    ) -> tuple[Optional[tuple], Optional[dict[str, Any]], Optional[XrayTunnel]]:
        """Picks the next working VPN server in round-robin order and keeps tunnel open
        (used for multi-step phone -> code -> 2FA login so IP never jumps mid-login!)."""
        servers = await self.get_round_robin_servers()
        if not servers:
            fallback = parse_direct_proxy_tuple(PROXY_URL) if PROXY_URL else None
            return fallback, None, None

        last_err = ""
        for srv in servers:
            protocol = str(srv["protocol"]).lower()
            tunnel: Optional[XrayTunnel] = None
            try:
                if protocol in XRAY_SCHEMES:
                    tunnel = XrayTunnel(srv["uri"])
                    proxy_tuple = await tunnel.start()
                else:
                    proxy_tuple = parse_direct_proxy_tuple(srv["uri"])
                    if not proxy_tuple:
                        raise RuntimeError("Некорректный прокси URI")

                # Quick TCP probe through proxy to Telegram DC2 (149.154.167.50:443)
                ok = await self._probe_proxy_to_telegram(proxy_tuple)
                if not ok:
                    raise ConnectionError("Туннель не отвечает до серверов Telegram")

                await db.record_vpn_success(int(srv["id"]))
                await db.set_setting("vpn_rr_cursor", str(srv["id"]))
                return proxy_tuple, srv, tunnel
            except Exception as e:
                last_err = str(e)
                if tunnel:
                    await tunnel.stop()
                fails, deleted = await db.record_vpn_failure(
                    int(srv["id"]), max_fails=MAX_CONSECUTIVE_FAILS
                )
                logger.warning(
                    "VPN '%s' (#%s) сбой %d/%d: %s",
                    srv["name"], srv["id"], fails, MAX_CONSECUTIVE_FAILS, e,
                )
                if deleted:
                    await self._notify_admin(
                        f"🗑 <b>VPN-сервер автоматически удалён</b> после {MAX_CONSECUTIVE_FAILS} сбоев подряд:\n"
                        f"🌍 <code>{srv['name']}</code>"
                    )

        raise ConnectionError(f"Все VPN-серверы недоступны. Последняя ошибка: {last_err}")

    async def run_with_rotation(
        self,
        operation: Callable[[Optional[tuple]], Awaitable[Any]],
        is_network_error: Callable[[Exception], bool],
    ) -> Any:
        """Executes an async Telethon operation using round-robin VPN rotation.
        Skips failing servers and auto-deletes any server after 3 consecutive failures."""
        servers = await self.get_round_robin_servers()
        if not servers:
            fallback = parse_direct_proxy_tuple(PROXY_URL) if PROXY_URL else None
            return await operation(fallback)

        last_err: Optional[Exception] = None
        for srv in servers:
            try:
                async with self.open_server_tunnel(srv) as proxy_tuple:
                    result = await operation(proxy_tuple)
                await db.record_vpn_success(int(srv["id"]))
                await db.set_setting("vpn_rr_cursor", str(srv["id"]))
                return result
            except Exception as e:
                if not is_network_error(e):
                    # Telethon business error (e.g. unauthorized session) — VPN itself worked!
                    await db.record_vpn_success(int(srv["id"]))
                    raise
                last_err = e
                fails, deleted = await db.record_vpn_failure(
                    int(srv["id"]), max_fails=MAX_CONSECUTIVE_FAILS
                )
                logger.warning(
                    "VPN '%s' (#%s) затупил (%d/%d): %s",
                    srv["name"], srv["id"], fails, MAX_CONSECUTIVE_FAILS, e,
                )
                if deleted:
                    await self._notify_admin(
                        f"🗑 <b>VPN-сервер автоматически удалён</b> после {MAX_CONSECUTIVE_FAILS} сбоев подряд:\n"
                        f"🌍 <code>{srv['name']}</code>"
                    )
                continue

        raise ConnectionError(f"Все VPN-серверы не ответили: {last_err}")

    async def test_single_server(self, server: dict[str, Any]) -> tuple[bool, str]:
        try:
            async with self.open_server_tunnel(server) as proxy_tuple:
                ok = await self._probe_proxy_to_telegram(proxy_tuple, timeout=8.0)
            if ok:
                await db.record_vpn_success(int(server["id"]))
                return True, "OK"
            return False, "Нет ответа от Telegram DC"
        except Exception as e:
            return False, str(e)[:120]

    @staticmethod
    async def _probe_proxy_to_telegram(proxy_tuple: tuple, timeout: float = 6.0) -> bool:
        """Checks real connectivity through the proxy to Telegram DC2."""
        from python_socks.async_.asyncio import Proxy

        p_type, host, port, rdns, username, password = proxy_tuple
        proxy = Proxy(
            proxy_type=p_type,
            host=host,
            port=port,
            username=username,
            password=password,
            rdns=rdns,
        )
        sock = None
        try:
            sock = await asyncio.wait_for(
                proxy.connect(dest_host="149.154.167.50", dest_port=443),
                timeout=timeout,
            )
            return True
        except Exception:
            return False
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass


vpn_manager = VPNManager()

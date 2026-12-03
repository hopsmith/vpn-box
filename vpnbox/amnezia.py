"""Экспериментально: вход AmneziaWG по Premium-ключу Amnezia (команда vpnbox amnezia-fetch)."""

import base64
import json
import os
import uuid
import zlib
import urllib.request

from .config import load_servers, save_servers
from .links import parse_awg_conf, wg_keypair
from .mihomo import gen


def amnezia_fetch(vpn_url, gateway=None):
    """ЭКСПЕРИМЕНТАЛЬНО: по Premium-ключу Amnezia дёрнуть gateway, получить нативный AmneziaWG-конфиг и
    добавить его как ВХОД. Gateway у Amnezia проприетарный (формат может меняться). Запускать ОСОЗНАННО:
    регистрация нового публичного ключа может занять слот устройства тарифа или потребовать CAPTCHA
    (её не пройти автоматически). Основной путь — экспорт нативного конфига из приложения в «Добавить сервер»."""
    try:
        b = base64.urlsafe_b64decode(vpn_url.strip()[6:] + "===")
        key = json.loads(zlib.decompress(b[4:]).decode())
    except Exception as e:  # noqa: BLE001
        print("не удалось декодировать ключ:", e); return
    api = (key.get("auth_data") or {}).get("api_key")
    proto = (key.get("api_config") or {}).get("service_protocol", "awg")
    if not api:
        print("в ключе нет api_key — это не Premium-ключ Amnezia"); return
    priv, pub = wg_keypair()
    gw = (gateway or os.environ.get("AMNEZIA_GW", "https://api.amnezia.org")).rstrip("/")
    body = json.dumps({"public_key": pub, "os_version": "android",
                       "app_version": "4.8.2.3", "uuid": str(uuid.uuid4())}).encode()
    req = urllib.request.Request(f"{gw}/api/v1/request/{proto}", data=body, method="POST",
                                 headers={"Authorization": f"Api-Key {api}", "Content-Type": "application/json"})
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:  # noqa: BLE001
        print(f"gateway {gw} ответил ошибкой: {e}")
        print("другой endpoint? задайте: AMNEZIA_GW=https://… vpnbox amnezia-fetch '<vpn://…>'")
        return
    conf = None
    for c in resp.get("containers", []):
        raw = ((c.get("awg") or c.get("amneziawg") or {}).get("last_config") or {}).get("config")
        if raw:
            conf = json.loads(raw).get("config") if isinstance(raw, str) and raw.strip().startswith("{") else raw
            break
    if not conf:
        print("в ответе gateway нет AmneziaWG-конфига. Начало ответа:", str(resp)[:400]); return
    conf = conf.replace("$WIREGUARD_CLIENT_PRIVATE_KEY", priv)
    rec = parse_awg_conf(conf, "Amnezia Premium")
    if not rec:
        print("получил конфиг, но не разобрал. Содержимое:\n", conf[:600]); return
    servers = load_servers(); servers.append(rec); save_servers(servers); gen(restart=True)
    print(f"готово: «{rec['name']}» ({rec['server']}:{rec['port']}) добавлен как вход AmneziaWG, VPN перезапущен.")

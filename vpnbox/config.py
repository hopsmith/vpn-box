"""Настройки и списки vpn-box в /etc/vpnbox: подписки, свои серверы, настройки панели."""

import json
import secrets

from .system import load_json, log, write_file


SUBS = "/etc/vpnbox/subs.json"
SERVERS = "/etc/vpnbox/servers.json"   # «свои» серверы (одиночные VLESS-Reality VPS, не подписки)
SECRET_FILE = "/etc/vpnbox/secret"
SETTINGS = "/etc/vpnbox/settings.json"
DEFAULT_SETTINGS = {"wifi_mode": "auto", "ap_ssid": "VPN-box", "ap_psk": "", "ap_band": "bg",
                    # явный выбор транспорта: откуда берём интернет и как раздаём (auto/wifi/wire)
                    "net_in": "auto", "net_out": "auto",
                    # режим «Без VPN» (вход DPI_NAME): движок, стратегии движков ("" — первая из набора), сайты для проверки
                    "entry_dpi": False, "dpi_engine": "byedpi", "dpi_byedpi": "", "dpi_zapret2": "",
                    "dpi_domains": "www.youtube.com i.ytimg.com discord.com gateway.discord.gg rutracker.org",
                    # раз в сутки узнавать, нет ли новой версии vpn-box (ставится только кнопкой)
                    "update_check": True}
NET_CHOICES = ("auto", "wifi", "wire")
WIFI_MODES = {"auto": "Авто", "client": "Только клиент (выход в интернет)", "ap": "Только точка доступа (раздача)"}


def secret():
    with open(SECRET_FILE, encoding="utf-8") as f:
        return f.read().strip()


def load_subs():
    subs = load_json(SUBS, [])
    return subs if isinstance(subs, list) else []


def save_subs(subs):
    write_file(SUBS, json.dumps(subs, ensure_ascii=False, indent=2), backup=True)


def load_servers():
    """«Свои» серверы (одиночные VPS). Формат записи: {id,name,type:"vless-reality",server,port,uuid,pbk,sid,sni,flow,fp},
    {id,name,type:"vless-grpc",server,port,uuid,encryption,service_name}, ss2022 и awg — см. config/servers.example.json."""
    data = load_json(SERVERS, [])
    return data if isinstance(data, list) else []


def save_servers(servers):
    write_file(SERVERS, json.dumps(servers, ensure_ascii=False, indent=2), backup=True)


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    data = load_json(SETTINGS, {})
    if isinstance(data, dict):
        s.update(data)
    return s


def save_settings(s):
    write_file(SETTINGS, json.dumps(s, ensure_ascii=False, indent=2), backup=True)


def ensure_settings():
    """Без пароля точка доступа для настройки не поднимется — создаём его, если он потерян."""
    s = load_settings()
    if not isinstance(s.get("ap_psk"), str) or not 8 <= len(s["ap_psk"]) <= 63:
        s["ap_psk"] = "".join(secrets.choice("abcdefghijkmnopqrstuvwxyz23456789") for _ in range(12))
        save_settings(s)
        log("пароль точки доступа создан заново (см. страницу управления)")
    return s

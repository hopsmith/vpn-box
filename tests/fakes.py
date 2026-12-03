"""Подставные данные для тестов: настройки, подписки, состояние mihomo и сети — без Pi и без сети."""

from vpnbox.config import DEFAULT_SETTINGS
from vpnbox.dpi import DPI_NAME
from vpnbox.web.model import Snapshot

SETTINGS = dict(DEFAULT_SETTINGS, ap_ssid="vpn-box", ap_psk="test-pass-123", ap_band="bg", wifi_mode="auto",
                net_in="auto", net_out="auto", update_check=True)
SUBS = [{"id": "s1", "name": "Тест", "url": "https://sub.example.invalid/abc"}]
SERVERS = [{"id": "x1", "name": "Мой VPS", "type": "vless-reality", "server": "203.0.113.10", "port": 443,
            "uuid": "00000000-0000-4000-8000-000000000000", "pbk": "testpbk", "sid": "", "sni": "example.com",
            "flow": "xtls-rprx-vision", "fp": "chrome"}]


def node(name, delay=None):
    """Узел подписки так, как его отдаёт API mihomo: delay=None — ещё не проверен, 0 — не отвечает."""
    hist = [] if delay is None else [{"delay": delay}]
    return {"name": name, "alive": bool(delay), "history": hist}


def snapshot(**over):
    """Snapshot без обращений к системе: всё работает, вход — самый быстрый сервер, раздача по Wi-Fi Pi."""
    s = Snapshot.__new__(Snapshot)
    nodes = [node("[Тест] Нидерланды", 48), node("[Тест] Финляндия", 61), node("[Тест] Польша", 0)]
    s.__dict__.update(
        client="ap", settings=dict(SETTINGS), subs=list(SUBS), servers=list(SERVERS), disabled=False,
        mihomo_on=True, proxy={"now": "ENTRY", "all": ["ENTRY", "Мой VPS"]},
        entry={"now": "AUTO", "all": ["AUTO", "Авто · Тест", DPI_NAME] + [n["name"] for n in nodes]},
        auto={"now": "[Тест] Нидерланды"}, nodes={"s1": nodes}, groups={"s1": {"now": "[Тест] Нидерланды"}},
        own={"Мой VPS": {"alive": True, "history": [{"delay": 120}]}}, entry_now="AUTO", exit_now="ENTRY",
        dev={"wlan0": "vpnbox-ap", "eth0": "vpnbox-wan-eth"}, uplinks=["eth0"], ap_on=True, ap_clients=2,
        saved={"Дом": "vpnbox-wifi-1"}, nets=[{"ssid": "Дом", "signal": 70, "secure": True, "bands": ["2.4", "5"]},
                                             {"ssid": "Кафе", "signal": 40, "secure": False, "bands": ["2.4"]}],
        ssid="", signal=0, band="", eth_lan=False, usb_lan=False, two_wired=False, killswitch=True,
        dpi_on=False, dpi_engine="byedpi", dpi_installed={"byedpi": True, "zapret2": True}, dpi_running=False,
        dpi_job={}, in_dpi=False, update={}, checked={}, prev=None, update_available=False)
    s.__dict__.update(over)
    return s

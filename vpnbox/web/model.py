"""Что показывает панель: снимок состояния Pi и звенья пути трафика.

Снимок собирается один раз на открытие страницы (Snapshot), разделы страницы только читают его.
Путь трафика — шесть звеньев: устройства → vpn-box → интернет для Pi → вход → выход → сайты.
У каждого звена — состояние: ok (работает), warn (работает, но обратите внимание), bad (здесь разрыв),
off (не используется или неизвестно).
"""

import os
import re
import urllib.parse

from .. import VERSION
from ..config import load_servers, load_settings, load_subs
from ..dpi import DPI_NAME, dpi_active, dpi_engine, dpi_installed, dpi_on, dpi_state
from ..dpi_strategies import DPI_ENGINES
from ..mihomo import FAST_PREFIX, api, exit_info, last_delay
from ..network import (AP, LAN_GW, ap_clients, killswitch_active, nm_active, uplinks, wifi_cache, wifi_saved,
                       wifi_scan, wired_ports, wlan_band)
from ..system import run
from ..update import upd_checked, upd_prev, upd_state, ver_tuple
from .layout import esc, plural

DISABLE_FLAG = "/boot/firmware/vpnbox-disable"   # аварийное отключение VPN (файл на boot-разделе карты)
NODES = ("devices", "pi", "uplink", "entry", "exit", "sites")


def node_name(name):
    """Имя узла подписки без приставки «[подписка] »."""
    return re.sub(r"^\[[^\]]*\]\s*", "", name or "")


def client_net(ip):
    """Через какую сеть раздачи открыта панель: "eth" (кабель), "ap" (Wi-Fi Pi), "usb" или ""."""
    for kind, gw in LAN_GW.items():
        if ip.rsplit(".", 1)[0] == gw.rsplit(".", 1)[0]:
            return kind
    return ""


def _carrier(dev):
    try:
        with open(f"/sys/class/net/{dev}/carrier") as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def auto_group(name):
    """Группа автовыбора. Пока служба автовыбора не выбрала узел, в группе выбран скрытый url-test
    (~fast…) — тогда «сейчас» берётся из него: это узел, через который идёт трафик."""
    g = api("GET", "/proxies/" + urllib.parse.quote(name)) or {}
    if g.get("now", "").startswith(FAST_PREFIX):
        g = dict(g, now=(api("GET", "/proxies/" + urllib.parse.quote(g["now"])) or {}).get("now", ""))
    return g


class Snapshot:
    """Состояние Pi на момент открытия страницы — всё, что нужно для показа, собранное за один раз."""

    def __init__(self, client=""):
        self.client = client                       # откуда открыта панель: eth / ap / usb
        self.settings = load_settings()
        self.subs = load_subs()
        self.servers = load_servers()
        # VPN (mihomo)
        self.disabled = os.path.exists(DISABLE_FLAG)
        self.mihomo_on = run(["systemctl", "is-active", "mihomo"])[1] == "active"
        self.proxy = api("GET", "/proxies/PROXY") or {}       # выход
        self.entry = api("GET", "/proxies/ENTRY") or {}       # вход
        self.auto = auto_group("AUTO")
        prov = (api("GET", "/providers/proxies") or {}).get("providers") or {}
        self.nodes = {k: v.get("proxies", []) for k, v in prov.items() if v.get("vehicleType") == "HTTP"}
        self.groups = {s["id"]: auto_group(f"Авто · {s['name']}") for s in self.subs}
        self.own = {s["name"]: api("GET", "/proxies/" + urllib.parse.quote(s["name"])) or {} for s in self.servers}
        self.entry_now = self.entry.get("now", "")
        self.exit_now = self.proxy.get("now", "")
        # сеть
        act = nm_active()
        self.dev = {d: n for n, _, d in act}            # устройство → активный профиль NetworkManager
        self.uplinks = uplinks()
        self.ap_on = self.dev.get("wlan0") == AP
        self.ap_clients = ap_clients() if self.ap_on else 0
        self.saved = wifi_saved()                        # SSID → профиль
        self.nets = wifi_cache() if self.ap_on else wifi_cache(wifi_scan())
        prof = self.dev.get("wlan0")
        self.ssid = (next((s for s, p in self.saved.items() if p == prof), prof)
                     if prof and not self.ap_on else "")
        self.signal = next((n["signal"] for n in self.nets if n["ssid"] == self.ssid), 0) if self.ssid else 0
        self.band = wlan_band() if self.ssid else ""
        self.eth_lan = any(n.startswith("vpnbox-lan") and d == "eth0" for n, _, d in act) and _carrier("eth0")
        self.usb_lan = any(n == "vpnbox-lan-usb" for n, _, _ in act)
        self.two_wired = len(wired_ports()) >= 2
        self.killswitch = killswitch_active()
        # «Без VPN»
        self.dpi_on = dpi_on(self.settings)
        self.dpi_engine = dpi_engine(self.settings)
        self.dpi_installed = {e: dpi_installed(e) for e in DPI_ENGINES}
        self.dpi_running = dpi_active(self.dpi_engine) if self.dpi_on else False
        self.dpi_job = dpi_state()
        self.in_dpi = self.dpi_on and (self.entry_now or DPI_NAME) == DPI_NAME
        # обновление
        self.update = upd_state()
        self.checked = upd_checked()
        self.prev = upd_prev()
        latest = ver_tuple(self.checked.get("latest"))
        self.update_available = bool(latest and latest > ver_tuple(VERSION))

    def node(self, name):
        """Узел подписки по имени (с задержкой и историей проверок) или {}."""
        return next((x for ps in self.nodes.values() for x in ps if x.get("name") == name), {})

    def alive(self, info):
        return bool(info.get("alive") and last_delay(info))


def _devices(s):
    parts = []
    if s.ap_on:
        parts.append(f"Wi-Fi «{esc(s.settings['ap_ssid'])}» · {plural(s.ap_clients, 'устройство', 'устройства', 'устройств')}")
    if s.eth_lan:
        parts.append("кабель")
    if s.usb_lan:
        parts.append("кабель через USB-переходник")
    if not parts:
        return {"state": "off", "chip": "нет", "value": "к Pi сейчас никто не подключён"}
    return {"state": "ok", "chip": "подключены", "value": " и ".join(parts)}


def _pi(s):
    if not s.killswitch:
        return {"state": "bad", "chip": "утечка", "value": "защита от утечек НЕ активна",
                "detail": "трафик может пойти мимо VPN — перезагрузите Pi"}
    return {"state": "ok", "chip": "защищён", "value": "защита от утечек включена",
            "detail": f"если VPN не работает, интернет блокируется · версия {VERSION}"}


def _uplink(s):
    up = s.uplinks
    if "wlan0" in up and s.ssid:
        extra = " · ".join(([f"сигнал {s.signal}%"] if s.signal else []) + ([f"{s.band} ГГц"] if s.band else []))
        value = f"Wi-Fi «{esc(s.ssid)}»" + (f" · {extra}" if extra else "")
    elif "eth0" in up:
        value = "кабель от роутера"
    elif up:
        value = f"USB-модем или переходник ({esc(', '.join(up))})"
    else:
        return {"state": "bad", "chip": "нет", "value": "нет подключения к интернету",
                "detail": "выберите сеть Wi-Fi или подключите кабель от роутера"}
    return {"state": "ok", "chip": "есть", "value": value}


def _delay(info):
    d = last_delay(info)
    return f" · {d} мс" if info.get("alive") and d else ""


def _entry(s):
    if s.disabled:
        return {"state": "bad", "chip": "выключен", "value": "VPN выключен аварийно",
                "detail": "уберите файл vpnbox-disable с boot-раздела карты и перезагрузите Pi"}
    if not s.mihomo_on:
        return {"state": "bad", "chip": "не работает", "value": "VPN остановлен — интернет заблокирован"}
    eng = DPI_ENGINES[s.dpi_engine]
    if s.in_dpi:
        if not s.dpi_running:
            return {"state": "bad", "chip": "не работает", "value": f"без VPN: движок {eng} не запущен",
                    "detail": "интернет заблокирован — перезапустите VPN"}
        return {"state": "warn", "chip": "без VPN", "value": f"без VPN, обход блокировок ({eng})"}
    now = s.entry_now
    sub = next((x for x in s.subs if now == f"Авто · {x['name']}"), None)
    group = s.auto if now == "AUTO" else s.groups.get(sub["id"], {}) if sub else None
    if group is not None:
        pick = group.get("now", "")
        ids = list(s.nodes) if now == "AUTO" else [sub["id"]]
        nodes = [x for i in ids for x in s.nodes.get(i, [])]
        if pick == "REJECT" or not nodes:
            return {"state": "bad", "chip": "нет серверов", "value": "нет серверов VPN",
                    "detail": "подписка не добавлена или не загрузилась — интернет заблокирован"}
        if any(x.get("history") for x in nodes) and not any(s.alive(x) for x in nodes):
            return {"state": "bad", "chip": "не отвечают", "value": "ни один сервер VPN не отвечает",
                    "detail": "интернет заблокирован — выберите другой вход или проверьте подписку"}
        where = "из всех подписок" if now == "AUTO" else f"в «{esc(sub['name'])}»"
        return {"state": "ok", "chip": "работает", "value": f"VPN, лучший рабочий {where}",
                "detail": f"сейчас {esc(node_name(pick))}{_delay(s.node(pick))}"}
    own = next((x for x in s.servers if x["name"] == now), None)
    info = s.own.get(now, {}) if own else s.node(now)
    if info.get("history") and not s.alive(info):
        return {"state": "bad", "chip": "не отвечает", "value": f"сервер {esc(node_name(now))} не отвечает",
                "detail": "интернет заблокирован — выберите другой вход"}
    label = f"свой сервер «{esc(now)}» (AmneziaWG)" if own else f"VPN, сервер {esc(node_name(now))}"
    return {"state": "ok", "chip": "работает", "value": label + _delay(info)}


def _exit(s, entry):
    now = s.exit_now
    if now.endswith("REJECT"):
        return {"state": "bad", "chip": "нет", "value": "выход недоступен — интернет заблокирован"}
    if not now or now == "ENTRY":
        st = "off" if entry["state"] == "bad" else "ok"
        return {"state": st, "chip": "там же" if st == "ok" else "—", "value": "там же, где вход",
                "detail": "отдельного сервера-выхода нет"}
    info = s.own.get(now, {})
    if info.get("history") and not s.alive(info):
        return {"state": "bad", "chip": "не отвечает", "value": f"свой сервер «{esc(now)}» не отвечает",
                "detail": "интернет заблокирован — выберите другой выход"}
    return {"state": "ok", "chip": "работает", "value": f"свой сервер «{esc(now)}»{_delay(info)}",
            "detail": "сайты видят его IP, а провайдер — только вход"}


def _sites(s, working):
    if not working:
        return {"state": "off", "chip": "нет", "value": "трафик сюда не доходит"}
    ex = exit_info()
    where = f'{esc(ex["text"])} · {esc(ex["ip"])}' if ex else "не удалось определить"
    if s.in_dpi and s.exit_now in ("", "ENTRY"):
        return {"state": "warn", "chip": "ваш IP", "value": f"ваш настоящий IP — {where}"}
    return {"state": "ok" if ex else "off", "chip": "VPN" if ex else "?", "value": where}


def chain(s):
    """Звенья пути трафика: {ключ: {state, chip, value, detail}} в порядке NODES."""
    n = {"devices": _devices(s), "pi": _pi(s), "uplink": _uplink(s)}
    n["entry"] = _entry(s)
    n["exit"] = _exit(s, n["entry"])
    if n["uplink"]["state"] == "bad":   # без интернета у Pi вход и выход не работают, как бы ни были настроены
        for k in ("entry", "exit"):
            n[k] = dict(n[k], state="off", chip="ждёт интернет", detail="заработает, когда Pi подключится к интернету")
    working = all(n[k]["state"] != "bad" for k in ("uplink", "entry", "exit"))
    n["sites"] = _sites(s, working)
    return n


def summary(s, n):
    """Главное одной фразой: (состояние, заголовок, пояснение, (подпись действия, адрес или POST-действие))."""
    if n["uplink"]["state"] == "bad":
        return ("bad", "Нет интернета: Pi не подключён ни к Wi-Fi, ни к роутеру",
                "Выберите сеть Wi-Fi или подключите кабель от роутера к порту Pi.", ("Выбрать сеть Wi-Fi", "#n-uplink"))
    e = n["entry"]
    if e["state"] == "bad":
        if s.disabled:
            return ("bad", "VPN выключен аварийно", e["detail"] + ".", None)
        if not s.mihomo_on or (s.in_dpi and not s.dpi_running):
            return ("bad", "Интернет заблокирован: VPN не работает", "Попробуйте перезапустить VPN.",
                    ("Перезапустить VPN", "POST /restart"))
        if not s.subs and e["chip"] == "нет серверов":
            return ("bad", "Нет серверов VPN", "Добавьте подписку от VPN-сервиса — без неё интернет заблокирован.",
                    ("Добавить подписку", "#servers"))
        return ("bad", f"Интернет заблокирован: {e['value']}", e.get("detail", "") + ".", ("Выбрать вход", "#n-entry"))
    if n["exit"]["state"] == "bad":
        return ("bad", "Интернет заблокирован: " + n["exit"]["value"], "Выберите другой выход.", ("Выбрать выход", "#n-exit"))
    if n["pi"]["state"] == "bad":
        return ("bad", "Защита от утечек не активна", "Трафик может пойти мимо VPN. Перезагрузите Pi.", None)
    if s.in_dpi:
        return ("warn", "Интернет работает без VPN — с обходом блокировок",
                "Сайты видят ваш настоящий IP, провайдер — какие сайты вы открываете.", None)
    return ("ok", "Интернет работает через VPN", "Сайты видят: " + n["sites"]["value"] + ".", None)

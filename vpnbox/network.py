"""Сеть Pi через NetworkManager: подключения, Wi-Fi, точка доступа, проверка DHCP на проводном порту."""

import ipaddress
import json
import os
import re
import select
import socket
import struct
import time

from .system import load_json, log, run, write_file


HOLD = "/run/vpnbox-wifi-hold"
PANEL_ACTIVE = "/run/vpnbox-panel-active"   # отметка: страницей управления недавно пользовались
WIFI_CACHE = "/run/vpnbox-wifi-cache.json"  # последний список сетей Wi-Fi (пока Pi раздаёт точку, искать нельзя)
CONTROL_IP = "10.255.255.1"  # постоянный адрес Pi (интерфейс vpnbox0), на него указывает имя control

# раздаваемые сети: редкие подсети, чтобы не совпасть с сетью роутера (у ASUS по умолчанию 192.168.50.x)
LAN_GW = {"eth": "192.168.239.1", "ap": "192.168.240.1", "usb": "192.168.241.1"}
LANS = [ipaddress.ip_network(n) for n in ("192.168.239.0/24", "192.168.240.0/24", "192.168.241.0/24")]
PANEL_ADDRS = {CONTROL_IP, *LAN_GW.values()}  # адреса Pi, на которых доступна страница управления
AP = "vpnbox-ap"
AP_CHANNEL = {"bg": "6", "a": "36"}          # каналы без радарных ограничений (DFS) в любой стране

# проводной порт в режиме раздачи → профиль выхода в интернет для того же порта
WAN_FOR = {"vpnbox-lan": "vpnbox-wan-eth", "vpnbox-lan-static": "vpnbox-wan-eth", "vpnbox-lan-usb": "vpnbox-wan-usb"}
PROBE_MAC = bytes.fromhex("027670627830")  # локально администрируемый MAC для DHCP-проверки


def nm_split(line):
    return re.split(r"(?<!\\):", line)


def nm_active():
    _, out = run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "con", "show", "--active"])
    res = []
    for line in out.splitlines():
        p = nm_split(line)
        if len(p) >= 3:
            res.append((p[0].replace("\\:", ":"), p[1], p[2]))
    return res


def uplinks():
    """Интерфейсы с маршрутом по умолчанию (выход в интернет)."""
    _, out = run(["ip", "-4", "route", "show", "default"])
    devs = re.findall(r"\bdev (\S+)", out)
    return [d for d in dict.fromkeys(devs) if d != "mihomo"]


def wired_ports():
    """Проводные порты: встроенный eth0 + USB-переходники (usb*/enx*/eth1-3)."""
    res = []
    try:
        for d in sorted(os.listdir("/sys/class/net")):
            if d == "eth0" or re.match(r"(usb|enx|eth[1-3])", d):
                res.append(d)
    except OSError:
        pass
    return res


def killswitch_active():
    """True, если статическое правило-бэкстоп на месте (трафик мимо туннеля → unreachable)."""
    _, out = run(["ip", "rule", "show", "pref", "32000"])
    return "unreachable" in out


def ap_clients():
    code, out = run(["iw", "dev", "wlan0", "station", "dump"])
    if code == 0:
        return out.count("Station ")
    _, out = run(["ip", "neigh", "show", "dev", "wlan0"])
    return sum(1 for l in out.splitlines() if "REACHABLE" in l or "STALE" in l)


def ap_sync(s):
    """Создать/обновить профиль точки доступа из настроек. Возвращает текст ошибки или ""."""
    names = [nm_split(l)[0] for l in run(["nmcli", "-t", "-f", "NAME", "con", "show"])[1].splitlines()]
    # PMF выключен, как в «nmcli dev wifi hotspot»: совместимость с Wi-Fi чипом Raspberry Pi
    opts = ["802-11-wireless.ssid", s["ap_ssid"], "802-11-wireless.band", s["ap_band"],
            "802-11-wireless.channel", AP_CHANNEL.get(s["ap_band"], "6"),
            "ipv4.method", "shared", "ipv4.addresses", LAN_GW["ap"] + "/24", "ipv6.method", "disabled",
            "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", s["ap_psk"], "wifi-sec.proto", "rsn",
            "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp", "wifi-sec.pmf", "disable"]
    if AP not in names:
        code, out = run(["nmcli", "con", "add", "type", "wifi", "ifname", "wlan0", "con-name", AP,
                         "autoconnect", "no", "ssid", s["ap_ssid"], "802-11-wireless.mode", "ap"] + opts[2:])
    else:
        code, out = run(["nmcli", "con", "modify", AP] + opts)
    return "" if code == 0 else (out or "nmcli error")


def wifi_scan(rescan=False):
    """Сети Wi-Fi рядом: [{ssid, signal, secure, active, bands}] по убыванию сигнала (без повторов SSID).
    bands — какие диапазоны вещает сеть: "5" и/или "2.4" (по частоте точек доступа одного SSID)."""
    if rescan:
        run(["nmcli", "dev", "wifi", "rescan", "ifname", "wlan0"], timeout=20)
        time.sleep(4)
    _, out = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,FREQ,SECURITY", "dev", "wifi", "list", "ifname", "wlan0"])
    best = {}
    for line in out.splitlines():
        p = nm_split(line)
        if len(p) < 5 or not p[1]:
            continue
        ssid = p[1].replace("\\:", ":")
        sig = int(p[2]) if p[2].isdigit() else 0
        freq = int(re.sub(r"\D", "", p[3]) or 0)          # "5660 MHz" -> 5660
        band = "5" if freq >= 5000 else "2.4" if freq else ""
        n = best.get(ssid)
        if n is None:
            n = best[ssid] = {"ssid": ssid, "signal": sig, "secure": p[4] not in ("", "--"),
                              "active": False, "bands": []}
        if band and band not in n["bands"]:
            n["bands"].append(band)
        n["signal"] = max(n["signal"], sig)
        n["active"] = n["active"] or p[0] == "*"
    for n in best.values():
        n["bands"].sort(reverse=True)                     # ["5", "2.4"]
    return sorted(best.values(), key=lambda n: (not n["active"], -n["signal"]))


def wifi_cache(nets=None):
    """Записать (nets) или прочитать последний список сетей."""
    if nets is not None:
        if nets:
            try:
                write_file(WIFI_CACHE, json.dumps({"time": time.time(), "nets": nets}, ensure_ascii=False))
            except OSError:
                pass
        return nets
    data = load_json(WIFI_CACHE, {})
    return data.get("nets", []) if isinstance(data, dict) else []


def wifi_saved():
    """{SSID: имя профиля} сохранённых сетей (без точки доступа Pi)."""
    res = {}
    for name in wifi_profiles():
        _, ssid = run(["nmcli", "-g", "802-11-wireless.ssid", "con", "show", "id", name])
        res[ssid.replace("\\:", ":") or name] = name
    return res


def own_ips():
    _, out = run(["ip", "-4", "-o", "addr", "show"])
    return set(re.findall(r"\binet (\d+\.\d+\.\d+\.\d+)", out))


def dhcp_options(data):
    opts, i = {}, 240
    while i < len(data):
        code = data[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= len(data):
            break
        opts[code] = data[i + 2:i + 2 + data[i + 1]]
        i += 2 + data[i + 1]
    return opts


def foreign_dhcp(dev, timeout=4.0):
    """True, если на порту dev отвечает чужой DHCP-сервер, т.е. там роутер, а не компьютер."""
    xid = int.from_bytes(os.urandom(4), "big")
    pkt = (struct.pack("!4BIHH", 1, 1, 6, 0, xid, 0, 0x8000) + bytes(16) + PROBE_MAC + bytes(10)
           + bytes(192) + b"\x63\x82\x53\x63" + bytes([53, 1, 1, 55, 3, 1, 3, 6, 255]))
    pkt += bytes(max(0, 300 - len(pkt)))
    mine = own_ips()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, 25, dev.encode())  # SO_BINDTODEVICE
        s.bind(("", 68))
        s.sendto(pkt, ("255.255.255.255", 67))
        end = time.time() + timeout
        while (left := end - time.time()) > 0:
            if not select.select([s], [], [], left)[0]:
                break
            data, src = s.recvfrom(4096)
            if (len(data) < 240 or data[0] != 2 or data[4:8] != xid.to_bytes(4, "big")
                    or data[236:240] != b"\x63\x82\x53\x63"):
                continue
            opts = dhcp_options(data)
            if opts.get(53) != b"\x02":
                continue
            server = socket.inet_ntoa(opts[54]) if len(opts.get(54, b"")) == 4 else src[0]
            if server not in mine:
                return True
    except OSError as e:
        log(f"DHCP-проверка {dev}: {e}")
    finally:
        s.close()
    return False


def wlan_band():
    """Текущий диапазон аплинка Pi: "5" / "2.4" / "" (по частоте в iw)."""
    _, out = run(["iw", "dev", "wlan0", "link"])
    m = re.search(r"freq:\s*(\d+)", out)
    return "" if not m else ("5" if int(m.group(1)) >= 5000 else "2.4")


def wifi_profiles():
    _, out = run(["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"])
    res = []
    for line in out.splitlines():
        p = nm_split(line)
        if len(p) >= 2 and p[1] == "802-11-wireless" and p[0] != AP:
            res.append(p[0].replace("\\:", ":"))
    return res

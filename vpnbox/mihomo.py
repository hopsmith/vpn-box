"""mihomo — ядро VPN: его конфиг из подписок и своих серверов, API управления и адрес, который видят сайты."""

import json
import subprocess
import time
import urllib.request

from .config import load_servers, load_settings, load_subs, secret
from .dpi import DPI_DNS, DPI_NAME, DPI_PORT, dpi_uid
from .links import awg_opts, keepalive_secs
from .network import CONTROL_IP
from .system import write_file


CONFIG = "/etc/mihomo/config.yaml"
API = "http://127.0.0.1:9090"  # API mihomo — только для самого Pi

# HTTP, не HTTPS: проверка идёт внутри туннеля, и ей не нужны верные часы (у Pi нет батарейки RTC,
# с неверным временем HTTPS-проверка «убила» бы все серверы, и часы не синхронизировались бы никогда)
TEST_URL = "http://www.gstatic.com/generate_204"

# Серверы подписок в России не используются вовсе — ни автовыбором, ни вручную: VPN через Россию не обходит
# российские блокировки, а автовыбор брал бы их как самые быстрые. Узнаются по названию: флаг, страна,
# «Госуслуги», крупный город или код RU отдельным словом (так «Belarus» и «Peru» не попадают).
# Выражение выполняет mihomo (exclude-filter провайдера), поэтому в нём только то, что одинаково понимают
# его движок регулярных выражений и Python (проверки в tests/).
_LETTER = "A-Za-zА-Яа-яЁё"
RU_SERVERS = ("(?i)🇷🇺|росси|russia|госуслуг|москв|moscow|петербург|petersburg|питер|екатеринбург|ekaterinburg|"
              f"yekaterinburg|новосибирск|novosibirsk|(^|[^{_LETTER}])(ru|rus|рф|спб|spb|msk|мск)([^{_LETTER}]|$)")

# серверы, которые можно выбрать вручную, но не автоматически: «белые списки» и Казахстан
AUTO_EXCLUDE = "(?i)белые списки|kazakhstan|казахстан"

# Автовыбор входа ведёт служба vpnbox-pilot (pilot.py): AUTO и «Авто · подписка» — select, первый пункт —
# скрытый url-test mihomo (~fast…), он работает, пока служба не выбрала проверенный узел. Пробники
# (~probeN, тоже скрытые) и копии своих выходов поверх них (~probeN|выход) — для проверки цепочки
# «вход → выход» без участия рабочего трафика. Имена с «~» — служебные: в меню панели их нет.
FAST_PREFIX = "~fast"
PROBE_PREFIX = "~probe"
PROBE_SLOTS = 3


def probe_clone(slot, exit_name):
    return f"{PROBE_PREFIX}{slot}|{exit_name}"

# DNS для адресов серверов подписок и для самих подписок — напрямую, без туннеля: DoH (подменить нельзя)
# и DNS по TCP (если часы ещё не сверены и TLS не проходит). DNS провайдера не используем: в РФ/ОАЭ он
# может вернуть «заглушку» для заблокированного имени сервера.
DIRECT_DNS = ["https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query", "tcp://1.1.1.1", "tcp://8.8.8.8", "tcp://9.9.9.9"]


def manual_proxies():
    """Свои серверы -> список прокси mihomo + их имена для групп.
    VLESS-Reality, VLESS-gRPC и SS-2022 ходят ТОЛЬКО через вход-VPN (dialer-proxy: ENTRY) — напрямую бокс к ним
    не подключается (так работает и американский с заблокированным в РФ IP); весь трафик на такой
    сервер выходит именно на нём (вход — лишь первый хоп).
    ИСКЛЮЧЕНИЕ — AmneziaWG (type "awg"): это обфусцированный UDP, он сам пробивает DPI, поэтому идёт
    НАПРЯМУЮ (без dialer-proxy) и работает как самостоятельный быстрый ВХОД (одним хопом) — его имя
    кладём в группу ENTRY, а не в выход."""
    out = []
    for s in load_servers():
        t = s.get("type")
        if t == "vless-reality":
            p = {
                "name": s["name"], "type": "vless", "server": s["server"], "port": int(s["port"]),
                "uuid": s["uuid"], "network": "tcp", "tls": True, "udp": True,
                "servername": s.get("sni", ""), "client-fingerprint": s.get("fp", "chrome"),
                "reality-opts": {"public-key": s["pbk"], "short-id": s.get("sid", "")},
                "dialer-proxy": "ENTRY",
            }
            if s.get("flow"):
                p["flow"] = s["flow"]
            out.append(p)
        elif t == "vless-grpc":
            # PING по HTTP/2 шлёт сам сервер (idle_timeout), так тихие соединения переживают таймаут входа
            out.append({
                "name": s["name"], "type": "vless", "server": s["server"], "port": int(s["port"]),
                "uuid": s["uuid"], "encryption": s["encryption"], "network": "grpc", "tls": False, "udp": True,
                "grpc-opts": {"grpc-service-name": s["service_name"]}, "dialer-proxy": "ENTRY",
            })
        elif t == "ss2022":
            out.append({
                "name": s["name"], "type": "ss", "server": s["server"], "port": int(s["port"]),
                "cipher": s.get("cipher", "2022-blake3-aes-256-gcm"), "password": s["password"],
                "udp": True, "dialer-proxy": "ENTRY",
            })
        elif t == "awg":
            p = {
                "name": s["name"], "type": "wireguard",
                "server": s["server"], "port": int(s["port"]),
                "private-key": s["private_key"], "public-key": s["peer_public_key"],
                "ip": s.get("address", "10.8.1.2/32"), "allowed-ips": ["0.0.0.0/0"],
                "udp": True, "persistent-keepalive": keepalive_secs(s.get("keepalive")),
                # AmneziaWG пробивает DPI сам — НАПРЯМУЮ, без dialer-proxy (цепь за TCP-подпиской не нужна)
            }
            if s.get("psk"):
                p["pre-shared-key"] = s["psk"]
            if s.get("mtu"):
                p["mtu"] = int(s["mtu"])
            if s.get("dns"):
                p["dns"] = s["dns"] if isinstance(s["dns"], list) else [s["dns"]]
            opt = awg_opts(s.get("awg", {}))
            if opt:
                p["amnezia-wg-option"] = opt
            out.append(p)
    return out


def build_config(subs):
    providers = {}
    for s in subs:
        providers[s["id"]] = {
            "type": "http",
            "url": s["url"],
            "path": f"./providers/{s['id']}.yaml",
            "interval": 3600,
            "header": {"User-Agent": ["clash.meta"]},
            # скачивать список серверов напрямую: по умолчанию mihomo качает через туннель, и новая
            # подписка без других рабочих серверов не загрузилась бы никогда (трафик клиентов так не идёт)
            "proxy": "DIRECT",
            "override": {"additional-prefix": f"[{s['name']}] "},
            "exclude-filter": RU_SERVERS,
            "health-check": {"enable": True, "url": TEST_URL, "interval": 300},
        }
    use = list(providers)
    manual = manual_proxies()
    # AmneziaWG (type wireguard) — ПРЯМОЙ вход (в группу ENTRY, работает и без подписок, сам бьёт DPI);
    # остальные свои серверы (vless/ss) — ВЫХОДЫ, цепляются за вход (в группу PROXY).
    awg_names = [m["name"] for m in manual if m.get("type") == "wireguard"]
    exit_names = [m["name"] for m in manual if m.get("type") != "wireguard"]
    # Два независимых меню:
    #   ВХОД  (ENTRY) — через какую подписку / какой узел заходим (первый хоп);
    #   ВЫХОД (PROXY) — где трафик выходит в интернет: «подписочный IP» (= сам вход) или свой сервер.
    # Свои серверы-выходы цепляются поверх ВХОДа (dialer-proxy: ENTRY) — выбрал выход «Мой VPS»,
    # и ВЕСЬ трафик выходит через него; вход — лишь первое звено туннеля, снаружи его не видно.
    # empty-fallback: REJECT — пустая группа (подписка не загрузилась) блокирует трафик, а не льёт
    # мимо туннеля (иначе mihomo подставил бы COMPATIBLE ≈ DIRECT — утечка).
    auto = {"name": "AUTO", "type": "select", "empty-fallback": "REJECT"}
    fast = {"name": FAST_PREFIX, "type": "url-test", "url": TEST_URL, "interval": 300, "tolerance": 100,
            "lazy": False, "hidden": True, "empty-fallback": "REJECT"}
    # ВХОД: автовыбор по всем подпискам + по каждой подписке отдельно + любой узел (use) + AmneziaWG (прямой).
    entry = {"name": "ENTRY", "type": "select", "proxies": ["AUTO"] + awg_names, "empty-fallback": "REJECT"}
    # ВЫХОД: «подписочный IP» (member ENTRY) + свои серверы-выходы (vless/ss). use НЕ добавляем — выбор
    # конкретного узла живёт только во ВХОДе, чтобы «выход=узел» и «вход=узел» не путались в двух меню.
    proxy = {"name": "PROXY", "type": "select", "proxies": ["ENTRY"] + exit_names, "empty-fallback": "REJECT"}
    per_sub, hidden, probes = [], [], []
    if use:
        # exclude-type Direct: «сервер» типа direct в подписке не должен стать выходом/входом в обход туннеля
        only = {"exclude-filter": AUTO_EXCLUDE, "exclude-type": "Direct"}
        # ~fast первым: его берёт mihomo, пока служба автовыбора не выбрала проверенный узел
        auto.update({"proxies": [FAST_PREFIX], "use": use, **only})
        fast.update({"use": use, **only})
        hidden.append(fast)
        # автовыбор лучшего узла ВНУТРИ каждой подписки отдельно
        for s in subs:
            fname = f"{FAST_PREFIX} · {s['id']}"
            per_sub.append({"name": f"Авто · {s['name']}", "type": "select", "proxies": [fname],
                            "use": [s["id"]], "empty-fallback": "REJECT", **only})
            hidden.append(dict(fast, name=fname, use=[s["id"]]))
        # пробники: любой узел (как во ВХОДе), рабочий трафик через них не идёт
        for k in range(1, PROBE_SLOTS + 1):
            hidden.append({"name": f"{PROBE_PREFIX}{k}", "type": "select", "hidden": True, "use": use,
                           "exclude-type": "Direct", "empty-fallback": "REJECT"})
            probes += [dict(m, name=probe_clone(k, m["name"]), **{"dialer-proxy": f"{PROBE_PREFIX}{k}"})
                       for m in manual if m.get("dialer-proxy") == "ENTRY"]
        entry["proxies"] = ["AUTO"] + [g["name"] for g in per_sub] + awg_names
        # + каждый узел отдельно. exclude-type Direct ОБЯЗАТЕЛЕН: Direct-узел входом заставил бы свои
        # серверы звонить с реального IP Pi, а «подписочный IP» стал бы полной утечкой. AUTO_EXCLUDE
        # тут НЕ применяем — пользователь вправе выбрать любой узел вручную. (AmneziaWG — не Direct,
        # это полноценный wireguard-outbound, поэтому exclude-type Direct его не трогает.)
        entry.update({"use": use, "exclude-type": "Direct"})
    else:
        # нет подписок → подписочный вход некуда: AUTO → REJECT, chained-серверы (dialer ENTRY→AUTO→REJECT)
        # и «подписочный IP» заблокированы. Но AmneziaWG — ПРЯМОЙ вход: он уже в ENTRY.proxies и работает
        # без подписок (сам пробивает DPI) — т.е. Amnezia остаётся рабочим входом/выходом даже без подписок.
        auto["proxies"] = ["REJECT"]
    cfg = {
        "mode": "rule",
        "log-level": "warning",
        "ipv6": False,
        "allow-lan": False,
        # одна проверка за раз: с unified-delay mihomo шлёт два HTTP-запроса подряд, и серверы,
        # закрывающие соединение после первого, ошибочно считаются мёртвыми
        "unified-delay": False,
        "tcp-concurrent": True,
        "find-process-mode": "off",
        # API только для самого Pi: из сети раздачи с ним можно было бы переключить mihomo в режим Direct
        "external-controller": "127.0.0.1:9090",
        "secret": secret(),
        "profile": {"store-selected": True},
        # для клиентов с «зашитым» DNS (перехват any:53) — control тоже работает
        "hosts": {"control": CONTROL_IP, "control.vpn": CONTROL_IP, "vpnbox": CONTROL_IP, "vpnbox.vpn": CONTROL_IP},
        "tun": {
            "enable": True,
            "device": "mihomo",
            "stack": "mixed",
            "auto-route": True,
            "auto-redirect": True,
            "auto-detect-interface": True,
            # локальные сети — мимо туннеля: иначе ответы Pi в LAN (SSH, панель, DHCP) уходят в tun.
            # Не добавлять диапазоны, доходящие до 255.255.255.255: вместе с другими они ломают
            # auto-redirect в mihomo 1.19 («netlink receive: file exists», туннель не поднимается).
            # 162.159.200.1/.123 — NTP Cloudflare: сам Pi синхронизирует часы напрямую, без туннеля
            # (клиентам эти адреса недоступны — их не пускает kill switch)
            "route-exclude-address": ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12",
                                      "169.254.0.0/16", "224.0.0.0/4",
                                      "162.159.200.1/32", "162.159.200.123/32"],
            # ping клиентов mihomo по умолчанию отправляет напрямую с Pi — это утечка; отвечаем сами
            "disable-icmp-forwarding": True,
            "dns-hijack": ["any:53", "tcp://any:53"],
        },
        "dns": {
            "enable": True,
            "listen": f"{CONTROL_IP}:53",
            "use-hosts": True,
            "use-system-hosts": False,
            "ipv6": False,
            "enhanced-mode": "redir-host",
            "default-nameserver": ["1.1.1.1", "8.8.8.8"],
            # все запросы клиентов — через туннель; DNS-over-TCP не зависит от часов, DoH — дополнительно
            "nameserver": ["tcp://1.1.1.1#PROXY", "tcp://8.8.8.8#PROXY", "https://1.1.1.1/dns-query#PROXY"],
            # адреса серверов подписок (часто это домены) и прямые соединения самого mihomo
            # (скачивание подписок): без туннеля, иначе без рабочих серверов подписку не скачать
            "proxy-server-nameserver": DIRECT_DNS,
            "direct-nameserver": DIRECT_DNS,
        },
        "proxies": manual + probes,
        "proxy-providers": providers,
        "proxy-groups": [proxy, entry, auto] + per_sub + hidden,
        "rules": [
            "IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
            "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
            "IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
            "IP-CIDR,169.254.0.0/16,DIRECT,no-resolve",
            "MATCH,PROXY",
            # UDP, если у выбранного сервера нет поддержки UDP: mihomo пропускает правило и иначе
            # отправил бы трафик напрямую (DIRECT) — блокируем
            "MATCH,REJECT",
        ],
    }
    uid = dpi_uid()
    if load_settings().get("entry_dpi") and uid is not None:
        # «Без VPN»: вход через SOCKS движка обхода. Только в ENTRY (select) — ни в AUTO, ни в автовыборе
        # подписок: там прямой путь всегда «быстрее» и молча увёл бы трафик из VPN. Первым — выбран, даже
        # если пропал кэш выбора. Выход на свой сервер (dialer-proxy: ENTRY) идёт к серверу напрямую.
        cfg["proxies"] = list(manual) + probes + [{"name": DPI_NAME, "type": "socks5", "server": "127.0.0.1",
                                          "port": DPI_PORT, "udp": True}]
        entry["proxies"] = [DPI_NAME] + entry["proxies"]
        cfg["tun"]["exclude-uid"] = [uid]          # трафик движков — мимо туннеля, без петли
        cfg["dns"]["nameserver"] = list(DPI_DNS)
        # QUIC (HTTP/3) не пускаем: браузеры и приложения сразу переходят на TCP, где работает обход
        cfg["rules"].insert(cfg["rules"].index("MATCH,PROXY"), "AND,((NETWORK,UDP),(DST-PORT,443)),REJECT")
    return cfg


def gen(restart=False):
    # JSON — валидный YAML
    write_file(CONFIG, json.dumps(build_config(load_subs()), ensure_ascii=False, indent=2))
    if restart:
        subprocess.run(["systemctl", "restart", "mihomo"], check=False)


def api(method, path, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {secret()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return json.loads(body) if body else {}
    except Exception:  # noqa: BLE001
        return None


_EXIT = {"t": 0.0, "v": None}


def exit_info(fresh=False):
    """Страна и IP, которые видят сайты: запрос с самого Pi идёт через туннель так же, как у клиентов.
    HTTP, а не HTTPS — не зависит от часов. Кэш 60 с, сбрасывается при смене сервера."""
    if not fresh and _EXIT["v"] is not None and time.time() - _EXIT["t"] < 60:
        return _EXIT["v"]
    v = {}
    try:
        with urllib.request.urlopen("http://ip-api.com/json/?fields=status,country,countryCode,query&lang=ru", timeout=4) as r:
            d = json.loads(r.read())
        if d.get("status") == "success":
            cc = d.get("countryCode", "")
            flag = "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc) if len(cc) == 2 and cc.isalpha() else ""
            v = {"text": f"{flag} {d.get('country', '')}".strip(), "ip": d.get("query", "")}
    except Exception:  # noqa: BLE001
        pass
    _EXIT.update(t=time.time(), v=v)
    return v


def exit_info_reset():
    """Забыть адрес выхода: после смены входа или выхода сайты видят уже другой."""
    _EXIT.update(t=0.0, v=None)


def last_delay(x):
    h = x.get("history") or []
    return h[-1].get("delay", 0) if h else 0


def mihomo_wait(timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if api("GET", "/version") is not None:
            return True
        time.sleep(0.5)
    return False

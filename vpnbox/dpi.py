"""Режим «Без VPN»: движки обхода блокировок, их службы, проверка сайтов и подбор стратегии."""

import json
import os
import pwd
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

from .config import DEFAULT_SETTINGS, load_settings, save_settings
from .dpi_strategies import DPI_ENGINES, DPI_PRESETS, ZAPRET2, dpi_bad_args
from .system import run, write_file


# --- «Без VPN»: обход блокировок (ТСПУ) движком ByeDPI или zapret2 ---------------------------------
# Схема: вход DPI_NAME в группе ENTRY — SOCKS5 127.0.0.1:1080, его держит ciadpi (ByeDPI) от имени
# пользователя vpnbox-dpi. Этот пользователь исключён из туннеля mihomo (tun.exclude-uid), поэтому
# соединения ciadpi уходят в интернет напрямую, без петли. Движок ByeDPI — сам ciadpi со стратегией;
# движок zapret2 — ciadpi без стратегии плюс nfqws2: пакеты пользователя vpnbox-dpi попадают в очередь
# NFQUEUE (таблица nftables inet vpnbox_dpi), nfqws2 тоже работает от его имени (иначе вставленные им
# пакеты ушли бы в туннель mihomo). Kill switch не меняется: устройства по-прежнему ходят только через mihomo.
DPI_USER = "vpnbox-dpi"
DPI_NAME = "Без VPN (обход блокировок)"
DPI_PORT = 1080
DPI_QNUM = 200
DPI_CTMARK = "0x10000000"   # метка соединений движка: ответы сервера тоже идут в очередь nfqws2
DPI_STATE = "/run/vpnbox-dpi-test.json"   # последняя проверка или подбор стратегии
CIADPI = "/usr/local/bin/ciadpi"
NFQWS2 = "/usr/local/bin/nfqws2"

# DNS в режиме «Без VPN» — только DoH и напрямую: обычный DNS по пути через провайдера можно подменить,
# а через сам движок нельзя — ciadpi спрашивает имена у DNS mihomo и ждал бы сам себя
DPI_DNS = ["https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query"]


# --- «Без VPN»: движки обхода блокировок -----------------------------------------------------------

def dpi_uid():
    try:
        return pwd.getpwnam(DPI_USER).pw_uid
    except KeyError:
        return None


def dpi_engine(s=None):
    e = (s or load_settings()).get("dpi_engine")
    return e if e in DPI_ENGINES else "byedpi"


def dpi_installed(engine):
    """Всё ли на месте: ciadpi нужен обоим движкам (это SOCKS для mihomo), zapret2 — ещё nfqws2, Lua и nft."""
    ok = os.access(CIADPI, os.X_OK) and dpi_uid() is not None
    if engine == "zapret2":
        ok = (ok and os.access(NFQWS2, os.X_OK) and os.path.isfile(f"{ZAPRET2}/lua/zapret-antidpi.lua")
              and shutil.which("nft") is not None)
    return ok


def dpi_on(s=None):
    """Включён ли режим «Без VPN» (вход DPI_NAME): так же решает build_config."""
    return bool((s or load_settings()).get("entry_dpi")) and dpi_uid() is not None


def dpi_strategy(engine, s=None):
    """Текущая стратегия движка: сохранённая, если она допустима, иначе первая из набора."""
    cur = ((s or load_settings()).get(f"dpi_{engine}") or "").strip()
    return cur if cur and not dpi_bad_args(engine, cur) else DPI_PRESETS[engine][0][1]


def dpi_strategy_label(engine, args):
    return next((lb for lb, a in DPI_PRESETS[engine] if a == args), "своя стратегия")


def dpi_exec(what):
    """Запуск движка из службы systemd: аргументы — из настроек, процесс заменяется движком."""
    s = load_settings()
    eng = dpi_engine(s)
    if what == "ciadpi":
        # адрес и порт — в конце: при повторе параметра действует последний, стратегия их не перебьёт.
        # -c: по умолчанию ciadpi держит 512 соединений, а через него идёт трафик всех устройств
        args = [CIADPI] + (dpi_strategy("byedpi", s).split() if eng == "byedpi" else []) \
            + ["-i", "127.0.0.1", "-p", str(DPI_PORT), "-c", "4096"]
        # от имени vpnbox-dpi: mihomo пропускает трафик этого пользователя мимо туннеля (tun.exclude-uid)
        pw = pwd.getpwnam(DPI_USER)
        os.setgroups([])
        os.setgid(pw.pw_gid)
        os.setuid(pw.pw_uid)
        os.execv(CIADPI, args)
    elif what == "nfqws2":
        args = ([NFQWS2, f"--qnum={DPI_QNUM}", f"--user={DPI_USER}"]
                + [f"--lua-init=@{ZAPRET2}/lua/{f}" for f in ("zapret-lib.lua", "zapret-antidpi.lua")]
                + dpi_strategy("zapret2", s).split())
        os.execv(NFQWS2, args)   # nfqws2 открывает очередь от root и сам переходит на --user
    sys.exit("использование: vpnbox dpi-exec ciadpi|nfqws2")


def dpi_nft(on):
    """Очередь NFQUEUE для nfqws2 — правила по образцу docs/readme.md zapret2: первые 12 пакетов соединения
    в обе стороны, свои пакеты nfqws2 (метка 0x40000000) — мимо очереди и мимо conntrack. Отличие: только
    соединения пользователя vpnbox-dpi (ответы узнаём по метке соединения), остальной трафик Pi не трогаем."""
    run(["nft", "delete", "table", "inet", "vpnbox_dpi"])
    liberal = "/proc/sys/net/netfilter/nf_conntrack_tcp_be_liberal"
    if not on:
        try:
            with open(liberal, "w") as f:
                f.write("0")
        except OSError:
            pass
        return 0
    uid = dpi_uid()
    if uid is None:
        print(f"нет пользователя {DPI_USER} — запустите установщик ещё раз", file=sys.stderr)
        return 1
    rules = f"""table inet vpnbox_dpi {{
  chain post {{
    type filter hook postrouting priority 101; policy accept;
    meta skuid {uid} meta mark & 0x40000000 == 0 tcp dport {{ 80, 443 }} ct original packets 1-12 ct mark set ct mark | {DPI_CTMARK} queue num {DPI_QNUM} bypass
  }}
  chain pre {{
    type filter hook prerouting priority -101; policy accept;
    ct mark & {DPI_CTMARK} != 0 meta mark & 0x40000000 == 0 tcp sport {{ 80, 443 }} ct reply packets 1-12 queue num {DPI_QNUM} bypass
  }}
  chain predefrag {{
    type filter hook output priority -401; policy accept;
    meta mark & 0x40000000 != 0 notrack
  }}
}}
"""
    r = subprocess.run(["nft", "-f", "-"], input=rules, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print("nft:", (r.stdout + r.stderr).strip(), file=sys.stderr)
        return 1
    try:   # обход меняет последовательность сегментов — conntrack не должен считать их «чужими»
        with open(liberal, "w") as f:
            f.write("1")
    except OSError:
        pass
    return 0


def dpi_units(on, engine="byedpi"):
    """Службы движков: включаются вместе с режимом «Без VPN» и переживают перезагрузку."""
    if not on:
        run(["systemctl", "disable", "--now", "vpnbox-zapret2", "vpnbox-dpi"])
        return
    run(["systemctl", "enable", "vpnbox-dpi"])
    run(["systemctl", "restart", "vpnbox-dpi"])
    if engine == "zapret2":
        run(["systemctl", "enable", "vpnbox-zapret2"])
        run(["systemctl", "restart", "vpnbox-zapret2"])
    else:
        run(["systemctl", "disable", "--now", "vpnbox-zapret2"])
    dpi_wait()


def dpi_restart(engine):
    """Применить новую стратегию: ByeDPI — перезапуск ciadpi, zapret2 — перезапуск nfqws2."""
    run(["systemctl", "restart", "vpnbox-zapret2" if engine == "zapret2" else "vpnbox-dpi"])
    dpi_wait()


def dpi_active(engine):
    units = ["vpnbox-dpi"] + (["vpnbox-zapret2"] if engine == "zapret2" else [])
    return all(run(["systemctl", "is-active", u])[1] == "active" for u in units)


def dpi_wait(timeout=8.0):
    """Ждём, пока ciadpi начнёт принимать соединения (и nfqws2 успеет открыть очередь)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            socket.create_connection(("127.0.0.1", DPI_PORT), timeout=1).close()
            time.sleep(0.5)
            return True
        except OSError:
            time.sleep(0.3)
    return False


def dpi_probe(domain, timeout=6.0):
    """https://домен/ через ciadpi — тем же путём, что трафик устройств: имя передаём ciadpi, он спрашивает
    DNS mihomo. Сертификат проверяется: заглушка провайдера не сойдёт за успех. Читаем до 64 КБ — так видна
    и типичная для ТСПУ «заморозка» соединения после первых ~16 КБ. → (успех, пояснение)"""
    t0 = time.monotonic()
    got = 0
    try:
        sock = socket.create_connection(("127.0.0.1", DPI_PORT), timeout=timeout)
    except OSError:
        return False, "движок обхода не отвечает"
    try:
        sock.sendall(b"\x05\x01\x00")
        if sock.recv(2) != b"\x05\x00":
            return False, "движок обхода не отвечает"
        name = domain.encode("idna")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name + struct.pack(">H", 443))
        r = sock.recv(262)
        if len(r) < 2 or r[1] != 0:
            return False, "не удалось соединиться с сайтом"
        tls = ssl.create_default_context().wrap_socket(sock, server_hostname=domain)
        sock = tls
        tls.sendall((f"GET / HTTP/1.1\r\nHost: {domain}\r\nUser-Agent: Mozilla/5.0\r\n"
                     f"Accept: */*\r\nConnection: close\r\n\r\n").encode())
        head = b""
        while got < 65536 and time.monotonic() - t0 < timeout * 2:
            chunk = tls.recv(16384)
            if not chunk:
                break
            head = head or chunk[:32]
            got += len(chunk)
        if not head.startswith(b"HTTP/"):
            return False, "сайт не ответил"
        code = head.split(b" ")[1].decode("ascii", "replace") if b" " in head else "?"
        return True, f"HTTP {code} · {int((time.monotonic() - t0) * 1000)} мс"
    except ssl.SSLCertVerificationError:
        return False, "чужой сертификат — подмена или заглушка провайдера (или неверные часы Pi)"
    except socket.timeout:
        return False, f"зависло после {got // 1024} КБ" if got else "нет ответа"
    except ConnectionResetError:
        return False, "соединение сброшено — похоже на блокировку"
    except ssl.SSLError:
        return False, "обрыв на этапе TLS — похоже на блокировку"
    except OSError as e:
        return False, f"ошибка: {e.strerror or e}"
    finally:
        try:
            sock.close()
        except OSError:
            pass


def dpi_domains(s=None):
    raw = (s or load_settings()).get("dpi_domains") or DEFAULT_SETTINGS["dpi_domains"]
    out = []
    for d in raw.replace(",", " ").split():
        d = re.sub(r"^https?://", "", d.strip().lower()).split("/")[0]
        if re.fullmatch(r"(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}", d) and d not in out:
            out.append(d)
    return out[:8]


def dpi_probe_all(domains):
    res = [None] * len(domains)

    def one(i, d):
        res[i] = (d,) + dpi_probe(d)
    th = [threading.Thread(target=one, args=(i, d), daemon=True) for i, d in enumerate(domains)]
    for t in th:
        t.start()
    for t in th:
        t.join(20)
    return [r or (domains[i], False, "нет ответа") for i, r in enumerate(res)]


_DPI_JOB = threading.Lock()   # одна проверка или подбор за раз


def dpi_state():
    try:
        with open(DPI_STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def dpi_save_state(st):
    try:
        write_file(DPI_STATE, json.dumps(st, ensure_ascii=False))
    except OSError:
        pass


def dpi_recover():
    """При запуске панели: подбор, оборванный её перезапуском, — вернуть прежнюю стратегию и снять «идёт подбор»."""
    st = dpi_state()
    if not st.get("running"):
        return
    eng = st.get("engine")
    if eng in DPI_ENGINES and isinstance(st.get("orig"), str):
        s = load_settings()
        s[f"dpi_{eng}"] = st["orig"]
        save_settings(s)
        if dpi_on(s) and dpi_engine(s) == eng:
            dpi_restart(eng)
    st.update(running=False, progress="", time=time.time(),
              message="Подбор прервался: панель перезапускалась. Прежняя стратегия восстановлена.")
    dpi_save_state(st)


def dpi_test():
    """Проверка текущей стратегии на сайтах из настроек. → состояние для панели."""
    s = load_settings()
    eng = dpi_engine(s)
    args = dpi_strategy(eng, s)
    res = dpi_probe_all(dpi_domains(s))
    st = {"kind": "test", "running": False, "time": time.time(), "engine": eng,
          "results": [{"label": dpi_strategy_label(eng, args), "args": args, "ok": sum(1 for r in res if r[1]),
                       "domains": [{"d": d, "ok": ok, "info": info} for d, ok, info in res]}]}
    dpi_save_state(st)
    return st


def dpi_busy():
    """Идёт ли сейчас проверка сайтов или подбор стратегии."""
    return _DPI_JOB.locked()


def dpi_test_locked():
    """Проверка сайтов, если не идёт подбор стратегии: результат текущей стратегии или None."""
    if not _DPI_JOB.acquire(blocking=False):
        return None
    try:
        return dpi_test()["results"][0]
    finally:
        _DPI_JOB.release()


def dpi_pick():
    """Подбор: по очереди каждая стратегия набора на настоящем движке, проверка сайтов, лучшая сохраняется.
    Пока идёт подбор, интернет в режиме «Без VPN» прерывается при каждом перезапуске движка."""
    if not _DPI_JOB.acquire(blocking=False):
        return
    s = load_settings()
    eng = dpi_engine(s)
    key = f"dpi_{eng}"
    orig = s.get(key, "")
    domains = dpi_domains(s)
    presets = DPI_PRESETS[eng]
    # orig — чтобы вернуть прежнюю стратегию, если панель перезапустят посреди подбора (dpi_recover)
    st = {"kind": "pick", "running": True, "time": time.time(), "engine": eng, "progress": "", "results": [],
          "orig": orig}
    try:
        for i, (label, args) in enumerate(presets, 1):
            st["progress"] = f"{i} из {len(presets)}: {label}"
            dpi_save_state(st)
            s = load_settings()
            s[key] = args
            save_settings(s)
            dpi_restart(eng)
            res = dpi_probe_all(domains)
            st["results"].append({"label": label, "args": args, "ok": sum(1 for r in res if r[1]),
                                  "domains": [{"d": d, "ok": ok, "info": info} for d, ok, info in res]})
            if st["results"][-1]["ok"] == len(domains):
                break   # открылись все сайты — дальше искать незачем, стратегии идут от лучших
        best = max(st["results"], key=lambda r: r["ok"])   # при равенстве — более ранняя
        s = load_settings()
        if best["ok"] == 0:
            s[key] = orig
            st["message"] = ("Ни одна стратегия не открыла сайты из списка. Попробуйте другой движок; если не "
                             "помогает и он, сайты, вероятно, заблокированы по IP — тогда нужен VPN.")
        else:
            s[key] = best["args"]
            st["message"] = f"Выбрана стратегия «{best['label']}»: открылось {best['ok']} из {len(domains)} сайтов."
        save_settings(s)
        dpi_restart(eng)
    except Exception as e:  # noqa: BLE001
        st["message"] = f"Подбор прервался: {e}"
        s = load_settings()
        s[key] = orig
        save_settings(s)
        dpi_restart(eng)
    finally:
        st.update(running=False, progress="", time=time.time())
        dpi_save_state(st)
        _DPI_JOB.release()

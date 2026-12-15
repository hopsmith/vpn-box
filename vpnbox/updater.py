"""Служба vpnbox-update: ставит новую версию, проверяет, что всё заработало, и при неудаче возвращает прежнюю из копии."""

import glob
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request

from . import VERSION
from .config import SECRET_FILE, SERVERS, SETTINGS, SUBS
from .mihomo import api
from .network import killswitch_active
from .system import run
from .update import BACKUPS, UPD_ARCHIVE, UPD_DIR, UpdError, http_get, net_reason, upd_backups, upd_log, upd_save, upd_state, upd_text, ver_tuple


# программы vpn-box — всё, что ставит install.sh: копируются перед обновлением, возвращаются при неудаче
PROGRAMS = ["/usr/local/bin/vpnbox", "/usr/local/lib/vpnbox", "/usr/local/bin/vpnbox-killswitch", "/usr/local/bin/vpnbox-diag",
            "/usr/local/bin/mihomo", "/usr/local/bin/ciadpi", "/usr/local/bin/nfqws2", "/usr/local/share/vpnbox",
            "/etc/systemd/system/mihomo.service", "/etc/systemd/system/vpnbox-*.service",
            "/etc/systemd/system/vpnbox-*.timer", "/etc/NetworkManager/system-connections/vpnbox-lan*.nmconnection",
            "/etc/NetworkManager/system-connections/vpnbox-wan*.nmconnection",
            "/etc/NetworkManager/conf.d/vpnbox.conf", "/etc/NetworkManager/dnsmasq-shared.d/vpnbox.conf",
            "/etc/NetworkManager/dispatcher.d/90-vpnbox-timesync", "/etc/systemd/timesyncd.conf.d/vpnbox.conf",
            "/etc/sysctl.d/90-vpnbox.conf", "/etc/vpnbox/dpi-resolv.conf"]

# службы и профили, которые могла добавить новая версия: при возврате лишние убираются
ADDED_BY_UPDATE = ["/etc/systemd/system/vpnbox-*.service", "/etc/systemd/system/vpnbox-*.timer",
                   "/etc/NetworkManager/system-connections/vpnbox-lan*.nmconnection",
                   "/etc/NetworkManager/system-connections/vpnbox-wan*.nmconnection"]
# папки, которые возвращаются из копии целиком — как были, без файлов, добавленных новой версией
WHOLE_DIRS = ["/usr/local/lib/vpnbox", "/usr/local/share/vpnbox"]
CONFIGS = [SETTINGS, SUBS, SERVERS, SECRET_FILE]   # в копии — только для ручного восстановления
UPD_WHAT = {"mihomo": "VPN (mihomo)", "vpnbox-web": "панель", "vpnbox-netd": "выбор режима Wi-Fi",
            "vpnbox-pilot": "автовыбор входа",
            "vpnbox-dpi": "обход блокировок", "vpnbox-zapret2": "обход блокировок zapret2",
            "killswitch": "защита от утечек", "api": "управление VPN", "panel": "страница панели"}


def upd_run(kind, to):
    """Служба vpnbox-update: обновление до версии to или возврат к её копии. Ход — в UPD_STATE и UPD_LOG."""
    st = upd_state()
    if st.get("state") != "running" or st.get("to") != to or st.get("kind") != kind:
        st = {"kind": kind, "state": "running", "from": VERSION, "to": to, "step": "",
              "started": time.time(), "finished": None, "error": "", "backup": ""}

    total = 5 if kind == "update" else 4

    def step(text, n=None):
        """Шаг для панели: «Шаг n из total: text». Без n — уточнение текущего шага."""
        st["step"] = text
        if n:
            st["n"], st["of"] = n, total
        upd_save(st)
        upd_log(text)

    upd_log(f"=== {'обновление' if kind == 'update' else 'возврат версии'}: {VERSION} → {to}")
    tmp, before, changed = None, {}, False
    try:
        if kind not in ("update", "rollback") or not ver_tuple(to):
            raise UpdError("неверные параметры")
        step("проверяю, что работает сейчас", 1)
        before = upd_health()
        upd_log("работало до: " + ", ".join(k for k, v in before.items() if v))
        os.makedirs(UPD_DIR, exist_ok=True)
        if shutil.disk_usage(UPD_DIR).free < 200 << 20:
            raise UpdError("на карте памяти меньше 200 МБ свободного места")
        if kind == "update":
            step(f"скачиваю версию {to} с GitHub", 2)
            tmp = tempfile.mkdtemp(prefix="src-", dir=UPD_DIR)
            src = upd_fetch(to, tmp)
        else:
            src = next((b["path"] for b in upd_backups() if b["version"] == to), None)
            if not src:
                raise UpdError(f"нет копии версии {to}")
        step("сохраняю копию программ и настроек", 3 if kind == "update" else 2)
        st["backup"] = upd_backup(keep=src)
        changed = True
        if kind == "update":
            step("устанавливаю — интернет пропадёт примерно на минуту", 4)
            upd_install(src, step)
        else:
            step(f"возвращаю версию {to} — интернет пропадёт на несколько секунд", 3)
            upd_restore(src)
        step("проверяю, что всё заработало", total)
        bad = upd_verify(before, to)
        if bad:
            raise UpdError("после установки не заработало: " + ", ".join(bad))
        st.update(state="ok", step="готово")
    except Exception as e:  # noqa: BLE001
        st["error"] = str(e) if isinstance(e, UpdError) else f"{type(e).__name__}: {e}"[:300]
        upd_log("ошибка: " + st["error"])
        state = "failed"
        if changed:
            st["n"] = st["of"] = None
            step(f"не получилось — возвращаю версию {st['from']}")
            try:
                upd_restore(st["backup"])
                bad = upd_verify(before, st["from"])
                if bad:
                    st["error"] += "; после возврата не работает: " + ", ".join(bad)
                else:
                    state = "restored"
            except Exception as e2:  # noqa: BLE001
                st["error"] += f"; вернуть версию {st['from']} не удалось: {e2}"
        st["state"] = state
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    st["finished"] = time.time()
    upd_save(st)
    upd_log("итог: " + upd_text(st))
    return st["state"] == "ok"


def upd_fetch(to, tmp):
    """Скачать и распаковать архив версии to в tmp. Возвращает папку с исходниками."""
    try:
        data = http_get(UPD_ARCHIVE.format(v=to), 64 << 20, timeout=120)
    except UpdError:
        raise
    except Exception as e:  # noqa: BLE001
        raise UpdError(net_reason(e)) from e
    arc = os.path.join(tmp, "src.tar.gz")
    with open(arc, "wb") as f:
        f.write(data)
    code, out = run(["tar", "-xzf", arc, "-C", tmp, "--no-same-owner"], timeout=120)
    if code != 0:
        raise UpdError("архив версии не распаковался: " + out[-200:])
    dirs = [os.path.join(tmp, d) for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))]
    src = dirs[0] if len(dirs) == 1 else ""
    if not (src and os.path.isfile(src + "/install.sh") and os.path.isfile(src + "/bin/vpnbox")):
        raise UpdError("в архиве версии нет install.sh или bin/vpnbox")
    vfile = src + "/vpnbox/__init__.py" if os.path.isfile(src + "/vpnbox/__init__.py") else src + "/bin/vpnbox"
    with open(vfile, encoding="utf-8", errors="replace") as f:
        m = re.search(r'^VERSION = "([^"]*)"', f.read(), re.M)
    if not m or m.group(1) != to:
        raise UpdError(f"в архиве версия {m.group(1) if m else '?'}, а ожидалась {to}")
    return src


def upd_install(src, step):
    """Установщик новой версии; его сообщения — шаги обновления. Ошибка установщика — исключение."""
    p = subprocess.Popen(["bash", os.path.join(src, "install.sh"), "--from-dir", src], stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    timer = threading.Timer(1800, p.kill)   # установка не дольше 30 минут
    timer.start()
    last, err = "", ""
    try:
        for line in p.stdout:
            line = line.strip()
            if not line:
                continue
            upd_log("  установщик: " + line)
            last = line
            if line.startswith("ошибка:"):
                err = line[7:].strip()
            elif line.startswith("==> "):
                step("установка: " + line[4:])
        code = p.wait()
    finally:
        timer.cancel()
    if code != 0:
        raise UpdError("установщик остановился: " + (err or last or f"код {code}")[:200])


def upd_health():
    """Что сейчас работает — для сравнения до и после обновления. panel — версия, которую показывает панель."""
    h = {u: run(["systemctl", "is-active", u])[1] == "active"
         for u in ("mihomo", "vpnbox-web", "vpnbox-netd", "vpnbox-pilot", "vpnbox-dpi", "vpnbox-zapret2")}
    h["killswitch"] = killswitch_active()
    h["api"] = api("GET", "/version") is not None
    h["panel"] = panel_version()
    return h


def panel_version():
    """Версия работающей панели (запрос с самого Pi; панель при этом собирает всю страницу) или ""."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1/health", timeout=30) as r:
            return str(json.loads(r.read(4096)).get("version", ""))
    except Exception:  # noqa: BLE001
        return ""


def upd_pids():
    return {u: run(["systemctl", "show", "-p", "MainPID", "--value", u])[1] for u in ("mihomo", "vpnbox-web", "vpnbox-netd", "vpnbox-pilot")}


def upd_verify(before, version, wait=90):
    """То, что работало до обновления, должно заработать и не перезапускаться само, а панель — показывать
    версию version. Возвращает, что не заработало (пусто — всё в порядке)."""
    need = [k for k, ok in before.items() if ok]
    end = time.monotonic() + wait
    while True:
        h = upd_health()
        bad = [k for k in need if not h[k]]
        if not bad and before.get("panel") and h["panel"] != version:
            bad = ["panel"]
        if not bad:
            pids = upd_pids()
            time.sleep(8)
            h = upd_health()
            bad = [k for k in need if not h[k]] + [u for u, p in upd_pids().items() if p != pids[u]]
            if not bad:
                return []
        if time.monotonic() > end:
            return list(dict.fromkeys(UPD_WHAT.get(k, k) for k in bad))
        time.sleep(3)


def upd_backup(keep=None):
    """Копия программ (и настроек — для ручного восстановления) перед обновлением. Хранится по одной, самой
    новой, копии трёх последних версий; keep — копия, которая сейчас понадобится, её не трогать."""
    os.makedirs(BACKUPS, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    path = f"{BACKUPS}/vpnbox-{VERSION}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tarfile.open(path + ".part", "w:gz", compresslevel=6) as t:
        for pat in PROGRAMS:
            for p in sorted(glob.glob(pat)):
                t.add(p, arcname=p.lstrip("/"), filter=_no_cache)
        for p in CONFIGS:
            if os.path.isfile(p):
                t.add(p, arcname="config" + p)
    os.chmod(path + ".part", 0o600)
    os.replace(path + ".part", path)
    seen = set()
    for b in upd_backups():   # новые первыми
        if b["path"] == keep:
            continue
        if b["version"] in seen or len(seen) >= 3:
            os.remove(b["path"])
        else:
            seen.add(b["version"])
    return path


def _no_cache(ti):
    return None if "__pycache__" in ti.name.split("/") else ti


def _put_file(t, m, dest):
    """Файл из копии — через временный файл рядом и переименование: работающую программу перезаписать
    на месте нельзя; имя с точкой в начале не подхватят ни systemd, ни NetworkManager."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = os.path.join(os.path.dirname(dest), "." + os.path.basename(dest) + ".vpnbox-restore")
    with t.extractfile(m) as src, open(tmp, "wb") as out:
        shutil.copyfileobj(src, out)
    os.chmod(tmp, m.mode & 0o777)
    os.replace(tmp, dest)


def _swap_dir(new, dest):
    """Поставить папку new на место dest двумя переименованиями (dest может не быть)."""
    old = dest + ".vpnbox-old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(dest):
        os.rename(dest, old)
    if new:
        os.rename(new, dest)
    shutil.rmtree(old, ignore_errors=True)


def upd_restore(path):
    """Вернуть программы из копии (настройки остаются текущими) и перезапустить службы."""
    restored = set()
    # папки целиком собираются рядом (".имя.vpnbox-restore") и потом ставятся на место переименованием
    staged = {d: os.path.join(os.path.dirname(d), "." + os.path.basename(d) + ".vpnbox-restore") for d in WHOLE_DIRS}
    for tmp in staged.values():
        shutil.rmtree(tmp, ignore_errors=True)
    found = set()
    with tarfile.open(path) as t:
        for m in t.getmembers():
            parts = m.name.split("/")
            if parts[0] in ("config", "", ".") or ".." in parts or "__pycache__" in parts:
                continue
            dest = "/" + m.name
            top = next((d for d in WHOLE_DIRS if dest == d or dest.startswith(d + "/")), None)
            if top:
                found.add(top)
                dest = staged[top] + dest[len(top):]
            if m.isdir():
                os.makedirs(dest, exist_ok=True)
            elif m.isfile():
                _put_file(t, m, dest)
                restored.add(dest)
    for d in WHOLE_DIRS:   # папки, которой не было в копии, не было и у прежней версии
        _swap_dir(staged[d] if d in found else None, d)
    for pat in ADDED_BY_UPDATE:   # добавлено новой версией — прежняя этого не запускала
        for p in glob.glob(pat):
            if p not in restored:
                if p.startswith("/etc/systemd/"):
                    run(["systemctl", "disable", "--now", os.path.basename(p)])
                os.remove(p)
    run(["systemctl", "daemon-reload"])
    # служба, которая падала после обновления, могла упереться в лимит перезапусков systemd
    run(["systemctl", "reset-failed", "mihomo", "vpnbox-web", "vpnbox-netd", "vpnbox-pilot", "vpnbox-dpi",
         "vpnbox-zapret2"])
    run(["nmcli", "con", "reload"])
    run(["sysctl", "-q", "-p", "/etc/sysctl.d/90-vpnbox.conf"])
    run(["/usr/bin/python3", "/usr/local/bin/vpnbox", "gen"], timeout=60)
    run(["systemctl", "restart", "vpnbox-killswitch"])
    run(["systemctl", "try-restart", "vpnbox-dpi", "vpnbox-zapret2"])
    run(["systemctl", "restart", "mihomo", "vpnbox-netd", "vpnbox-web"], timeout=120)
    run(["systemctl", "try-restart", "vpnbox-pilot"])

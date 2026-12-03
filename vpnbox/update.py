"""Обновление vpn-box: проверка версии на GitHub, запуск обновления, команда vpnbox update."""

import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

from . import VERSION
from .config import load_settings
from .network import uplinks
from .system import load_json, log, run, write_file


# ---------------------------------------------------------------- обновление
# Версии vpn-box — теги vX.Y.Z на GitHub. Список тегов берётся по git-протоколу, как у «git ls-remote»:
# у него нет лимита REST API, который на общем IP VPN-сервера могли исчерпать чужие запросы.
# Обновление — установщик новой версии из её архива; настройки, подписки, серверы и сети Wi-Fi он не
# трогает. Работает отдельной службой vpnbox-update: панель установщик перезапускает, и её дочерний
# процесс погиб бы на середине. Перед установкой — копия программ (и настроек, для ручного
# восстановления) в BACKUPS; если после установки не заработало то, что работало до неё, программы
# возвращаются из копии.
REPO = "hopsmith/vpn-box"
UPD_REFS = f"https://github.com/{REPO}.git/info/refs?service=git-upload-pack"
UPD_NOTES = f"https://raw.githubusercontent.com/{REPO}/v{{v}}/CHANGELOG.md"
UPD_ARCHIVE = f"https://codeload.github.com/{REPO}/tar.gz/refs/tags/v{{v}}"
UPD_DIR = "/var/lib/vpnbox"
UPD_CHECK = UPD_DIR + "/update-check.json"   # последняя проверка: {time, latest, notes, error}

# Ход и итог обновления. Пишет его прежняя версия, а читает уже новая панель, поэтому формат постоянный:
# {"kind": "update" | "rollback", "state": "running" | "ok" | "failed" | "restored", "from": "1.2.0",
#  "to": "1.3.0", "step": текст, "started": время, "finished": время | null, "error": текст, "backup": путь}
UPD_STATE = UPD_DIR + "/update.json"
UPD_UNIT = "vpnbox-update"
UPD_LOG = "/var/log/vpnbox-update.log"
BACKUPS = "/var/backups/vpnbox"


class UpdError(Exception):
    """Понятная причина, по которой обновление не удалось."""


def ver_tuple(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def http_get(url, limit, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": f"vpn-box/{VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdError("сервер прислал слишком много данных")
    return data


def net_reason(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"GitHub ответил ошибкой {e.code}"
    return "нет связи с GitHub: у Pi нет интернета или его часы ещё не сверены"


def upd_check():
    """Последняя версия на GitHub и что в ней нового. Результат — в UPD_CHECK."""
    res = {"time": time.time(), "latest": "", "notes": [], "error": ""}
    try:
        refs = http_get(UPD_REFS, 4 << 20).decode("latin-1")
        vers = [v for v in map(ver_tuple, re.findall(r"refs/tags/(v\d+\.\d+\.\d+)(?![\w.-])", refs)) if v]
        if not vers:
            raise UpdError("на GitHub не нашлось ни одной версии")
        res["latest"] = "%d.%d.%d" % max(vers)
        if max(vers) > ver_tuple(VERSION):
            try:
                res["notes"] = upd_notes(http_get(UPD_NOTES.format(v=res["latest"]), 512 << 10)
                                         .decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001 — без списка изменений обновиться всё равно можно
                pass
    except UpdError as e:
        res["error"] = str(e)
    except Exception as e:  # noqa: BLE001
        res["error"] = net_reason(e)
    os.makedirs(UPD_DIR, exist_ok=True)
    write_file(UPD_CHECK, json.dumps(res, ensure_ascii=False))
    return res


def upd_notes(text):
    """Разделы CHANGELOG.md новее установленной версии: [{"title", "items"}], новые первыми."""
    out, cur, inside = [], None, False   # inside: предыдущая строка — часть пункта или абзаца
    for line in text.splitlines():
        m = re.match(r"##\s+v(\d+\.\d+\.\d+)\s*(.*)", line)
        if m:
            v = ver_tuple(m.group(1))
            cur = {"title": f"{m.group(1)} {m.group(2)}".strip(), "items": []} if v > ver_tuple(VERSION) else None
            if cur:
                out.append(cur)
            inside = False
        elif cur is None:
            continue
        elif not line.strip() or line.startswith("#"):
            inside = False
        elif line.startswith("- "):
            cur["items"].append(line[2:].strip())
            inside = True
        elif inside:
            cur["items"][-1] += " " + line.strip()   # продолжение пункта или абзаца
        else:
            cur["items"].append(line.strip())
            inside = True
    return out[:5]


def upd_checked():
    c = load_json(UPD_CHECK, {})
    return c if isinstance(c, dict) else {}


def upd_state():
    st = load_json(UPD_STATE, {})
    return st if isinstance(st, dict) else {}


def upd_save(st):
    os.makedirs(UPD_DIR, exist_ok=True)
    write_file(UPD_STATE, json.dumps(st, ensure_ascii=False))


def upd_log(msg):
    try:
        fd = os.open(UPD_LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(time.strftime("%F %T ") + msg + "\n")
    except OSError:
        pass


def upd_busy():
    return run(["systemctl", "is-active", UPD_UNIT])[1] in ("active", "activating", "deactivating")


def upd_running(st=None):
    """Обновление идёт. Запись «идёт» без службы — обновление прервалось (например, Pi перезагрузили)."""
    st = upd_state() if st is None else st
    return st.get("state") == "running" and (upd_busy() or time.time() - (st.get("started") or 0) < 20)


def upd_backups():
    """Копии программ, новые первыми: [{"path", "version", "time"}]."""
    res = []
    for p in glob.glob(BACKUPS + "/vpnbox-*.tar.gz"):
        m = re.fullmatch(r"vpnbox-(\d+\.\d+\.\d+)-\d{8}-\d{6}\.tar\.gz", os.path.basename(p))
        if m:
            res.append({"path": p, "version": m.group(1), "time": os.path.getmtime(p)})
    return sorted(res, key=lambda b: -b["time"])


def upd_prev():
    """Самая новая копия другой версии — к ней можно вернуться."""
    return next((b for b in upd_backups() if b["version"] != VERSION), None)


def upd_start(kind):
    """Запустить службу обновления: kind="update" — до версии из последней проверки, "rollback" — к копии
    другой версии. Ни версии, ни адреса извне не принимаются. Возвращает текст ошибки или ""."""
    if upd_busy():
        return "Обновление уже идёт."
    if kind == "update":
        to = str(upd_checked().get("latest") or "")
        if not (ver_tuple(to) and ver_tuple(to) > ver_tuple(VERSION)):
            return "Новой версии нет: сначала проверьте обновления."
    else:
        b = upd_prev()
        if not b:
            return "Копий других версий нет."
        to = b["version"]
    st = {"kind": kind, "state": "running", "from": VERSION, "to": to, "step": "запускаю",
          "started": time.time(), "finished": None, "error": "", "backup": ""}
    upd_save(st)
    code, out = run(["systemd-run", f"--unit={UPD_UNIT}", "--collect", "--quiet", "--description=vpn-box update",
                     "/usr/bin/python3", "/usr/local/bin/vpnbox", "update-run", kind, to])
    if code != 0:
        st.update(state="failed", finished=time.time(), error="служба обновления не запустилась: " + out[-300:])
        upd_save(st)
        return "Не удалось: " + st["error"]
    return ""


def upd_text(st):
    """Ход или итог обновления одной фразой."""
    k, fr, to, err = st.get("kind"), st.get("from", "?"), st.get("to", "?"), st.get("error", "")
    s = st.get("state")
    if s == "running":
        if not upd_running(st):
            return "обновление прервалось (Pi перезагрузили или выключили?)"
        return f"{'обновление' if k == 'update' else 'возврат версии'} {fr} → {to}: {st.get('step', '')}"
    if s == "ok":
        return f"обновлено: {fr} → {to}" if k == "update" else f"возвращена версия {to}"
    if s == "restored":
        return (f"{'обновление до' if k == 'update' else 'возврат к'} {to} не удался ({err}); "
                f"вернул версию {fr}, всё работает как раньше")
    if s == "failed":
        return f"не удалось: {err}"
    return ""


def upd_cli(args):
    """vpnbox update [--check | --rollback | --status] [--yes]"""
    if os.geteuid() != 0:
        sys.exit("нужны права root: sudo vpnbox update")
    if "--status" in args:
        print(upd_text(upd_state()) or "обновлений ещё не было")
        return
    if "--rollback" in args:
        b = upd_prev()
        if not b:
            sys.exit("копий других версий нет")
        what, kind = f"Вернуть версию {b['version']} из копии от {time.strftime('%d.%m %H:%M', time.localtime(b['time']))}", "rollback"
    else:
        print("проверяю обновления…")
        c = upd_check()
        if c["error"]:
            sys.exit("не удалось проверить: " + c["error"])
        if ver_tuple(c["latest"]) <= ver_tuple(VERSION):
            print(f"установлена последняя версия: {VERSION}")
            return
        print(f"доступна версия {c['latest']} (установлена {VERSION})")
        for n in c["notes"]:
            print(f"\n{n['title']}")
            for i in n["items"]:
                print("  - " + i)
        if "--check" in args:
            return
        what, kind = f"Обновить vpn-box до {c['latest']}", "update"
    if sys.stdin.isatty() and "--yes" not in args:
        ans = input(f"\n{what}? Настройки сохранятся, интернет пропадёт примерно на минуту. [y/N] ")
        if ans.strip().lower() not in ("y", "yes", "д", "да"):
            return
    err = upd_start(kind)
    if err:
        sys.exit(err)
    last = None
    try:
        while True:
            st = upd_state()
            if st.get("step") != last:
                last = st.get("step")
                print("  " + str(last))
            if not upd_running(st):
                break
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nобновление продолжается само; итог — в панели или: sudo vpnbox update --status")
        return
    st = upd_state()
    print(upd_text(st))
    sys.exit(0 if st.get("state") == "ok" else 1)


def upd_auto():
    """Раз в сутки (после неудачной проверки — через час) узнавать, нет ли новой версии. Ставит — только кнопка."""
    time.sleep(120)
    while True:
        try:
            c = upd_checked()
            due = 3600 if c.get("error") else 86400
            if load_settings().get("update_check", True) and time.time() - (c.get("time") or 0) > due and uplinks():
                upd_check()
        except Exception as e:  # noqa: BLE001
            log(f"проверка обновлений: {e}")
        time.sleep(600)

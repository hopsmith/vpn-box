"""Действия кнопок и форм панели (POST): что меняется на Pi.

Каждое действие — функция (поля формы, откуда открыта панель) → Result: текст для человека, его вид
(ok — получилось, warn — получилось с оговоркой, bad — не получилось) и место на странице, где его показать
(звено пути или раздел). Адрес действия → функция: таблица ACTIONS в конце файла.
"""

import os
import re
import threading
import time
import urllib.parse
import uuid
from collections import namedtuple

from .. import VERSION
from ..config import (NET_CHOICES, WIFI_MODES, load_servers, load_settings, load_subs, save_servers, save_settings,
                      save_subs)
from ..dpi import (DPI_NAME, dpi_busy, dpi_domains, dpi_engine, dpi_installed, dpi_on, dpi_pick, dpi_restart,
                   dpi_test_locked, dpi_units)
from ..dpi_strategies import DPI_ENGINES, DPI_PRESETS, dpi_bad_args
from ..links import amnezia_is_premium_key, parse_awg_conf, parse_vless_grpc, parse_vless_reality
from ..mihomo import TEST_URL, api, exit_info_reset, gen, mihomo_wait
from ..network import AP, AP_CHANNEL, HOLD, ap_sync, nm_active, wifi_cache, wifi_profiles, wifi_saved, wifi_scan, wired_ports
from ..system import run
from ..update import upd_check, upd_start, ver_tuple
from .model import node_name

Result = namedtuple("Result", "text state at")
HOW = {"auto": "автоматически", "wifi": "по Wi-Fi", "wire": "по кабелю"}


def ok(text, at):
    return Result(text, "ok", at)


def warn(text, at):
    return Result(text, "warn", at)


def bad(text, at):
    return Result(text, "bad", at)


def _hold():
    """Отметка для службы netd: идёт ручная настройка Wi-Fi — свою точку доступа не включать 2 минуты."""
    open(HOLD, "w").close()


def _ap_on():
    return any(n == AP for n, _, _ in nm_active())


# ---- путь трафика ----------------------------------------------------------------------------------------

def _switch_mode(to_dpi):
    """VPN ↔ «Без VPN»: у режимов разный конфиг mihomo (вход, DNS, QUIC) — пересобрать и перезапустить.
    Возвращает текст ошибки или ""."""
    s = load_settings()
    eng = dpi_engine(s)
    if dpi_busy():
        return "идёт подбор стратегии «Без VPN» — дождитесь окончания"
    if to_dpi and not dpi_installed(eng):
        return "обход блокировок не установлен — запустите установщик ещё раз (Pi нужен интернет)"
    s["entry_dpi"] = to_dpi
    save_settings(s)
    if to_dpi:
        dpi_units(True, eng)   # движок — до mihomo: вход должен сразу работать
    gen(restart=True)
    mihomo_wait()
    if not to_dpi:
        dpi_units(False)       # движок — после: трафик уже снова идёт через VPN
    return ""


def entry_label(entry):
    """Вход словами: для сообщения о результате."""
    if entry == "AUTO":
        return "лучший рабочий сервер"
    if entry.startswith("Авто · "):
        return f"лучший рабочий в «{entry[7:]}»"
    if any(s["name"] == entry for s in load_servers()):
        return f"свой сервер «{entry}»"
    return node_name(entry)


def apply_route(entry, exit_):
    """Вход и выход VPN. Пустое значение — не менять. Возвращает (что сделано, что не вышло)."""
    done, failed = [], []
    cur_entry = (api("GET", "/proxies/ENTRY") or {}).get("now", "")
    if entry and (entry == DPI_NAME) != dpi_on():
        err = _switch_mode(entry == DPI_NAME)
        if err:
            return done, [err]
        done.append("режим «Без VPN» включён: сайты видят ваш настоящий IP" if entry == DPI_NAME
                    else "режим «Без VPN» выключен, трафик снова идёт через VPN")
        cur_entry = ""
    eall = (api("GET", "/proxies/ENTRY") or {}).get("all") or []
    proxy = api("GET", "/proxies/PROXY") or {}
    pall, cur_exit = proxy.get("all") or [], proxy.get("now", "")
    if not eall or not pall:
        if (entry and entry != cur_entry) or exit_:
            failed.append("VPN не отвечает — перезапустите его в звене «vpn-box» и попробуйте снова")
        return done, failed
    changed = False
    if entry and entry != cur_entry:   # вход ставим первым: от него зависит цепочка выхода
        if entry not in eall:
            failed.append("вход: такого варианта уже нет — обновите страницу")
        elif api("PUT", "/proxies/ENTRY", {"name": entry}) is None:
            failed.append("вход: VPN не принял выбор")
        else:
            changed = True
            if entry != DPI_NAME:
                done.append("вход — " + entry_label(entry))
    if exit_ and exit_ != cur_exit:
        if exit_ not in pall:
            failed.append("выход: такого варианта уже нет — обновите страницу")
        elif api("PUT", "/proxies/PROXY", {"name": exit_}) is None:
            failed.append("выход: VPN не принял выбор")
        else:
            changed = True
            done.append("выход — " + ("там же, где вход" if exit_ == "ENTRY" else exit_))
    if changed:
        api("DELETE", "/connections")   # уже открытые соединения иначе шли бы по-старому
        exit_info_reset()
    return done, failed


def apply_transport(net_in, net_out, client):
    """Откуда Pi берёт интернет и как раздаёт. Возвращает (текст, ошибка?) или None, если менять нечего."""
    s = load_settings()
    if (net_in, net_out) == (s.get("net_in", "auto"), s.get("net_out", "auto")):
        return None
    if net_in not in NET_CHOICES or net_out not in NET_CHOICES:
        return "неверный выбор подключения", True
    if net_in == "wifi" and net_out == "wifi":
        return ("Wi-Fi у Pi один: он не может одновременно брать интернет и раздавать его. "
                "Выберите кабель с одной из сторон"), True
    if net_in == "wire" and net_out == "wire" and len(wired_ports()) < 2:
        return "для «кабель → кабель» нужен второй проводной порт — подключите USB-переходник Ethernet", True
    s["net_in"], s["net_out"] = net_in, net_out
    if net_in == "auto" and net_out == "auto":
        s.pop("net_pending", None)
    else:
        s["net_pending"] = time.time()   # netd вернёт «Авто», если за 2 минуты не появится интернет
    save_settings(s)
    text = (f"подключение: интернет {HOW[net_in]}, раздача {HOW[net_out]} — переключение займёт до 30 секунд, "
            "интернет может ненадолго пропасть")
    lose = ((client == "ap" and (net_in == "wifi" or net_out == "wire"))
            or (client == "eth" and (net_in == "wire" or net_out == "wifi")))
    if lose:
        text += (". Связь этого устройства с Pi прервётся: подключитесь к Pi " +
                 ("кабелем или через USB-переходник" if client == "ap" else "по Wi-Fi Pi"))
    return text, False


def act_path(f, client):
    """Кнопка «Применить» в пути трафика: все изменённые звенья разом."""
    parts, problems = [], []
    done, failed = apply_route(f.get("entry", ""), f.get("exit", ""))
    parts += done
    problems += failed
    if "net_in" in f or "net_out" in f:
        r = apply_transport(f.get("net_in", "auto"), f.get("net_out", "auto"), client)
        if r:
            (problems if r[1] else parts).append(r[0])
    if not parts and not problems:
        return ok("Ничего не изменилось.", "path")
    text = ""
    if parts:
        text = "Готово: " + "; ".join(parts) + "."
        if any(p.startswith(("вход", "выход", "режим")) for p in parts):
            text += " Открытые соединения переключены — обновите вкладки."
    if problems:
        text += (" " if text else "") + "Не получилось: " + "; ".join(problems) + "."
    return Result(text, "bad" if problems and not parts else "warn" if problems else "ok", "path")


def act_check(f, client):
    ids = [s["id"] for s in load_subs()]
    n = sum(api("GET", f"/providers/proxies/{urllib.parse.quote(i)}/healthcheck") is not None for i in ids)
    for s in load_servers():   # свои серверы — замер по всей цепочке вход → сервер
        api("GET", f"/proxies/{urllib.parse.quote(s['name'])}/delay?url={urllib.parse.quote(TEST_URL)}&timeout=5000")
    at = f.get("at") if f.get("at") in ("entry", "servers") else "entry"
    return ok(f"Скорость серверов измерена (подписок: {n} из {len(ids)}).", at)


def act_restart(f, client):
    if dpi_on():
        dpi_units(True, dpi_engine())
    gen(restart=True)
    return ok("VPN перезапущен.", "pi")


# ---- подписки и свои серверы -----------------------------------------------------------------------------

def act_sub_add(f, client):
    url, name = f.get("url", "").strip(), re.sub(r"[^\w .-]", "", f.get("name", "")).strip()[:30]
    if not re.match(r"^https://\S+$", url) or not name:
        return bad("Нужны название и ссылка вида https://… (по http подписку можно перехватить и подменить).", "servers")
    subs = load_subs()
    subs.append({"id": "s" + uuid.uuid4().hex[:8], "name": name, "url": url})
    save_subs(subs)
    gen(restart=True)
    return ok(f"Подписка «{name}» добавлена, VPN перезапущен.", "servers")


def act_sub_del(f, client):
    sid = f.get("id", "")
    save_subs([s for s in load_subs() if s["id"] != sid])
    try:
        os.remove(f"/etc/mihomo/providers/{re.sub(r'[^a-z0-9]', '', sid)}.yaml")
    except OSError:
        pass
    gen(restart=True)
    return ok("Подписка удалена, VPN перезапущен.", "servers")


def act_sub_refresh(f, client):
    res = [api("PUT", f"/providers/proxies/{s['id']}") is not None for s in load_subs()]
    return Result(f"Обновлено подписок: {sum(res)} из {len(res)}.", "ok" if all(res) else "warn", "servers")


def act_server_add(f, client):
    link = f.get("link", "")
    name = re.sub(r'[\x00-\x1f"<>]', "", f.get("name", "")).strip()[:40]
    rec = parse_vless_reality(link, name) or parse_vless_grpc(link, name) or parse_awg_conf(link, name)
    if not rec:
        if amnezia_is_premium_key(link):
            return bad("Это Premium-ключ Amnezia: в нём только ключ доступа, самого сервера нет. Экспортируйте из "
                       "приложения Amnezia конфиг AmneziaWG (.conf или vpn:// с сервером) или выполните на Pi: "
                       "vpnbox amnezia-fetch '<ключ>'.", "servers")
        return bad("Нужна ссылка vless://…reality…, vless://…type=grpc… с шифрованием или конфиг AmneziaWG "
                   "(.conf или vpn:// с сервером).", "servers")
    servers = load_servers()
    servers.append(rec)
    save_servers(servers)
    gen(restart=True)
    role = "вход: AmneziaWG, напрямую" if rec["type"] == "awg" else "выход: через вход VPN"
    return ok(f"Свой сервер «{rec['name']}» добавлен ({role}), VPN перезапущен. Выбрать его можно в пути трафика.",
              "servers")


def act_server_del(f, client):
    sid = f.get("id", "")
    save_servers([s for s in load_servers() if s.get("id") != sid])
    gen(restart=True)
    return ok("Свой сервер удалён, VPN перезапущен.", "servers")


# ---- Wi-Fi ----------------------------------------------------------------------------------------------

def wifi_error(out, ssid):
    o = out.lower()
    if "secrets were required" in o or "password" in o or "802-1x" in o or "authentication" in o:
        return f"Не подошёл пароль от «{ssid}». Проверьте его и попробуйте ещё раз."
    if "no network with ssid" in o or "not found" in o:
        return f"Сеть «{ssid}» не найдена. Обновите список сетей и попробуйте снова."
    return f"Не удалось подключиться к «{ssid}»: {out}"


def act_wifi_connect(f, client):
    ssid, pw = f.get("ssid", "").strip(), f.get("password", "")
    band = f.get("band", "auto")           # auto | a (5 ГГц) | bg (2,4 ГГц)
    if not ssid:
        return bad("Не указано имя сети.", "uplink")
    _hold()                                 # netd не поднимает точку доступа, пока идёт подключение
    if _ap_on():
        run(["nmcli", "con", "down", AP])
        time.sleep(3)
    before = wifi_saved()
    if ssid in before and not pw:
        cmd = ["nmcli", "con", "up", "id", before[ssid], "ifname", "wlan0"]
    else:
        cmd = ["nmcli", "dev", "wifi", "connect", ssid, "ifname", "wlan0"]
        if pw:
            cmd += ["password", pw]
        if f.get("hidden"):
            cmd += ["hidden", "yes"]
    code, out = run(cmd, timeout=60)
    if code != 0:
        after = wifi_saved()
        if ssid in after and ssid not in before:   # не оставлять профиль с неверным паролем
            run(["nmcli", "con", "delete", "id", after[ssid]])
        return bad(wifi_error(out, ssid), "uplink")
    # автоподключение после каждого включения — иначе Pi не поднимет этот Wi-Fi сам,
    # и через 90 с вместо выхода в интернет встанет точка доступа для настройки
    prof = wifi_saved().get(ssid, ssid)
    run(["nmcli", "con", "modify", "id", prof, "connection.autoconnect", "yes", "connection.autoconnect-priority", "10",
         "802-11-wireless.band", (band if band in ("a", "bg") else "")])
    where = ""
    if band in ("a", "bg"):
        # dev wifi connect мог выбрать другой диапазон той же сети — переподключаемся на нужный
        run(["nmcli", "con", "up", "id", prof, "ifname", "wlan0"], timeout=60)
        where = " на " + ("5 ГГц" if band == "a" else "2,4 ГГц")
    return ok(f"Pi подключён к «{ssid}»{where}. Сеть запомнена: после включения Pi подключится к ней сам.", "uplink")


def act_wifi_band(f, client):
    band = f.get("band", "auto")
    prof = {d: n for n, _, d in nm_active()}.get("wlan0")
    if not prof or prof == AP:
        return bad("Pi сейчас не подключён к сети Wi-Fi — выберите сеть.", "uplink")
    if band not in ("auto", "a", "bg"):
        return bad("Неизвестный диапазон.", "uplink")
    _hold()
    run(["nmcli", "con", "modify", "id", prof, "802-11-wireless.band", ("" if band == "auto" else band)])
    code, out = run(["nmcli", "con", "up", "id", prof, "ifname", "wlan0"], timeout=60)
    label = {"auto": "авто", "a": "5 ГГц", "bg": "2,4 ГГц"}[band]
    if code != 0:
        return bad(f"Не удалось переключить диапазон: {out}", "uplink")
    return ok(f"Диапазон: {label}. Интернет мог ненадолго пропасть, пока Wi-Fi переподключался.", "uplink")


def act_wifi_rescan(f, client):
    ap_on = _ap_on()
    if ap_on and client == "ap":
        return warn("Пока вы подключены к Wi-Fi самого Pi, искать сети нельзя (Wi-Fi-модуль один) — показан последний "
                    "список. Чтобы обновить его, подключитесь к Pi кабелем.", "uplink")
    if ap_on:
        _hold()                             # своя сеть Pi подождёт 2 минуты, пока выбираете сеть
        run(["nmcli", "con", "down", AP])
        time.sleep(2)
    nets = wifi_cache(wifi_scan(rescan=True))
    return ok(f"Найдено сетей: {len(nets)}." + (" Своя сеть Pi выключена на 2 минуты, пока вы выбираете." if ap_on else ""),
              "uplink")


def act_wifi_forget(f, client):
    name = f.get("name", "")
    if name not in wifi_profiles():
        return bad("Такой сохранённой сети нет.", "uplink")
    code, out = run(["nmcli", "con", "delete", "id", name])
    return ok("Сеть забыта.", "uplink") if code == 0 else bad("Не удалось забыть сеть: " + out, "uplink")


def act_settings(f, client):
    """Своя сеть Wi-Fi Pi: имя, пароль, диапазон, режим."""
    s = load_settings()
    psk, ssid = f.get("ap_psk", ""), f.get("ap_ssid", "").strip()
    # ограничения Wi-Fi в байтах: имя до 32 байт (русская буква — 2 байта), пароль 8–63 знака ASCII
    if not (f.get("wifi_mode") in WIFI_MODES and f.get("ap_band") in AP_CHANNEL
            and 1 <= len(ssid.encode()) <= 32 and re.fullmatch(r"[\x20-\x7e]{8,63}", psk)):
        return bad("Проверьте поля: имя сети — до 32 байт (до 16 русских букв), пароль — 8–63 латинских букв, "
                   "цифр и знаков.", "devices")
    s.update(wifi_mode=f["wifi_mode"], ap_ssid=ssid, ap_psk=psk, ap_band=f["ap_band"])
    save_settings(s)
    err = ap_sync(s)
    if err:
        return warn("Сохранено, но сеть Pi не обновилась: " + err, "devices")
    if _ap_on():
        code, out = run(["nmcli", "con", "up", AP], timeout=60)   # применить новое имя и пароль
        if code != 0:
            return warn("Сохранено, но сеть Pi не перезапустилась: " + out, "devices")
        return ok("Сохранено. Устройствам нужно подключиться к сети Pi заново.", "devices")
    return ok("Сохранено.", "devices")


# ---- «Без VPN» ------------------------------------------------------------------------------------------

def act_dpi_save(f, client):
    s = load_settings()
    eng = f.get("engine", "")
    pv = f.get(f"preset_{eng}", "")
    if dpi_busy():
        return warn("Идёт подбор стратегии — дождитесь окончания.", "dpi")
    if eng not in DPI_ENGINES:
        return bad("Неизвестный движок.", "dpi")
    if pv == "custom":
        args = " ".join(f.get(f"custom_{eng}", "").split())
        err = dpi_bad_args(eng, args)
    elif pv.isdigit() and int(pv) < len(DPI_PRESETS[eng]):
        args, err = DPI_PRESETS[eng][int(pv)][1], ""
    else:
        args, err = "", "неизвестная стратегия"
    if err:
        return bad(f"Не сохранено: {err}.", "dpi")
    if dpi_on(s) and not dpi_installed(eng):
        return bad(f"{DPI_ENGINES[eng]} не установлен — запустите установщик ещё раз.", "dpi")
    changed = eng != dpi_engine(s)
    s["dpi_engine"], s[f"dpi_{eng}"] = eng, args
    s["dpi_domains"] = " ".join(dpi_domains({"dpi_domains": f.get("domains", "")}))
    save_settings(s)
    if not dpi_on(s):
        return ok("Сохранено. Режим включается в пути трафика: звено «Через что подключаемся» → «Без VPN».", "dpi")
    if changed:
        dpi_units(True, eng)
    else:
        dpi_restart(eng)
    api("DELETE", "/connections")
    return ok("Сохранено, движок обхода перезапущен.", "dpi")


def act_dpi_test(f, client):
    if not dpi_on():
        return warn("Сначала включите режим «Без VPN»: звено «Через что подключаемся» → «Без VPN».", "dpi")
    r = dpi_test_locked()
    if r is None:
        return warn("Идёт подбор стратегии — дождитесь окончания.", "dpi")
    good = r["ok"] == len(r["domains"])
    return Result(f"Проверка: открылось {r['ok']} из {len(r['domains'])} сайтов.", "ok" if good else "warn", "dpi")


def act_dpi_pick(f, client):
    if not dpi_on():
        return warn("Сначала включите режим «Без VPN»: звено «Через что подключаемся» → «Без VPN».", "dpi")
    if dpi_busy():
        return warn("Подбор уже идёт.", "dpi")
    threading.Thread(target=dpi_pick, daemon=True).start()
    time.sleep(0.5)
    return ok("Подбор стратегии запущен. Интернет «Без VPN» в это время прерывается.", "dpi")


# ---- обновление -----------------------------------------------------------------------------------------

def act_update_check(f, client):
    c = upd_check()
    if c["error"]:
        return bad("Не удалось проверить обновления: " + c["error"] + ".", "update")
    if ver_tuple(c["latest"]) > ver_tuple(VERSION):
        return ok(f"Проверено: доступна версия {c['latest']}.", "update")
    return ok(f"Проверено: установлена последняя версия — {VERSION}.", "update")


def act_update_start(f, client):
    err = upd_start("update")
    return bad(err, "update") if err else ok("Обновление началось.", "update")


def act_update_rollback(f, client):
    err = upd_start("rollback")
    return bad(err, "update") if err else ok("Возврат версии начался.", "update")


def act_update_auto(f, client):
    s = load_settings()
    s["update_check"] = f.get("on") == "1"
    save_settings(s)
    return ok("Pi будет раз в день проверять, нет ли новой версии." if s["update_check"]
              else "Автоматическая проверка обновлений выключена.", "update")


ACTIONS = {
    "/path": act_path, "/check": act_check, "/restart": act_restart,
    "/sub/add": act_sub_add, "/sub/del": act_sub_del, "/sub/refresh": act_sub_refresh,
    "/server/add": act_server_add, "/server/del": act_server_del,
    "/wifi/connect": act_wifi_connect, "/wifi/band": act_wifi_band, "/wifi/rescan": act_wifi_rescan,
    "/wifi/forget": act_wifi_forget, "/settings": act_settings,
    "/dpi/save": act_dpi_save, "/dpi/test": act_dpi_test, "/dpi/pick": act_dpi_pick,
    "/update/check": act_update_check, "/update/start": act_update_start, "/update/rollback": act_update_rollback,
    "/update/auto": act_update_auto,
}

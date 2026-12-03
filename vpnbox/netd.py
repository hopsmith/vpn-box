"""Служба vpnbox-netd: раз в 5 с решает, брать интернет по Wi-Fi или раздавать свою сеть Wi-Fi."""

import os
import time

from .config import ensure_settings, load_settings, save_settings
from .network import AP, HOLD, PANEL_ACTIVE, WAN_FOR, ap_clients, ap_sync, foreign_dhcp, nm_active, uplinks, wifi_cache, wifi_profiles, wifi_scan
from .system import log, run


SETUP_AP_MAX = 600                           # точка для настройки уступает известной сети раз в 10 мин
PROBE_EVERY = 60


class Netd:
    """Режим Wi-Fi (решение раз в 5 с):
    - интернет пришёл другим путём (кабель от роутера, USB-модем) → точка доступа «share»: раздаём;
    - иначе Wi-Fi — клиент известной сети (NetworkManager подключается сам);
    - нет интернета вовсе: через 90 с точка доступа «setup» для настройки (http://control.vpn),
      без подключённых устройств через 5 мин снова пробуем известные сети; с подключёнными — раз
      в 10 мин (если есть сохранённые сети и страницей управления сейчас не пользуются);
    - пропал внешний интернет, а точка была «share» → сразу пробуем стать клиентом.
    Плюс: проводной порт в режиме раздачи, в котором оказался роутер, переводится в выход в интернет."""

    def __init__(self, now):
        self.since = now          # момент последнего переключения точки доступа
        self.reason = None        # зачем поднята точка доступа: share / setup / forced
        self.retry_at = 0.0       # не раньше этого времени повторять неудавшийся запуск точки
        self.probed = {}          # порт → время последней DHCP-проверки
        self.scanned = 0.0        # последнее сохранение списка сетей Wi-Fi
        self.timechk = 0.0        # последняя проверка синхронизации часов

    def tick(self, now):
        s = load_settings()
        act = nm_active()
        ap_on = any(n == AP for n, _, _ in act)
        if not ap_on:
            self.reason = None
        client_on = any(d == "wlan0" and n != AP for n, _, d in act)
        other = [d for d in uplinks() if d != "wlan0"]
        hold = os.path.exists(HOLD) and now - os.path.getmtime(HOLD) < 120
        # явный выбор транспорта (net_in/net_out) задаёт роль wlan0; «auto» — прежнее поведение wifi_mode
        ni, no = s.get("net_in", "auto"), s.get("net_out", "auto")
        explicit = ni != "auto" or no != "auto"
        if no == "wifi":
            mode = "ap"          # раздаём устройствам по Wi-Fi
        elif ni == "wifi":
            mode = "client"      # берём интернет по Wi-Fi
        elif explicit:
            mode = "client"      # оба по проводу: wlan0 как аплинк/точка не нужен
        else:
            mode = s["wifi_mode"]
        reason = None
        if hold:
            want = False
        elif mode == "ap":
            want, reason = True, "forced"
        elif mode == "client":
            want = False
        elif other:
            want, reason = True, "share"
        elif client_on:
            want, self.since = False, now
        elif ap_on and self.reason in ("share", "forced"):
            want = False  # внешний интернет пропал — пробуем известные сети Wi-Fi
        elif ap_on:
            reason = "setup"
            if ap_clients() == 0:
                want = now - self.since < 300
            else:
                # подключённое, но забытое устройство (телевизор и т.п.) не должно навсегда держать
                # точку: раз в 10 мин уступаем известной сети, если страницей сейчас не пользуются
                busy = os.path.exists(PANEL_ACTIVE) and now - os.path.getmtime(PANEL_ACTIVE) < 300
                want = busy or now - self.since < SETUP_AP_MAX or not wifi_profiles()
        else:
            want, reason = now - self.since > 90, "setup"
        if not ap_on and now - self.scanned > 30:
            self.scanned = now
            wifi_cache(wifi_scan())  # пока wlan0 не точка доступа — запоминаем, какие сети рядом
        if want and not ap_on and s["ap_psk"] and now >= self.retry_at:
            if reason == "setup":
                wifi_cache(wifi_scan(rescan=True))  # свежий список для страницы, пока точка будет поднята
            log(f"AP on: {reason} (mode={mode}, uplinks={other})")
            ap_sync(s)
            code, out = run(["nmcli", "con", "up", AP], timeout=60)
            if code != 0:
                log(f"AP error: {out}")
                self.retry_at = now + 60
            else:
                self.reason = reason
            self.since = now
        elif want and ap_on:
            self.reason = reason
        elif not want and ap_on:
            log(f"AP off (mode={mode}, hold={hold}, was={self.reason})")
            run(["nmcli", "con", "down", AP])
            self.reason = None
            self.since = now
        # часы: NetworkManager не сообщает systemd-timesyncd о появлении интернета, и после долгой
        # работы без сети тот ждёт до 34 мин — поторапливаем, пока время не сверено
        if (other or client_on) and now - self.timechk > 600:
            self.timechk = now
            if run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])[1] == "no":
                run(["systemctl", "restart", "systemd-timesyncd"])
        # проводной порт раздаёт адреса, но в нём оказался роутер (например, Pi загрузился раньше
        # роутера после отключения света) — переводим порт в режим выхода в интернет
        if explicit:
            self.apply_wired(ni, no, act, now)
            self.auto_revert(now)
        else:
            # авто-режим: проводной порт, в котором оказался роутер, переводим в выход в интернет
            for n, _, d in act:
                if n in WAN_FOR and now - self.probed.get(d, 0) > PROBE_EVERY:
                    self.probed[d] = now
                    if foreign_dhcp(d):
                        log(f"{d}: найден чужой DHCP-сервер — порт переключается в режим выхода в интернет")
                        run(["nmcli", "con", "up", WAN_FOR[n]]
                            + (["ifname", d] if WAN_FOR[n] == "vpnbox-wan-usb" else []), timeout=60)

    def apply_wired(self, ni, no, act, now):
        """Поднять нужные проводные профили под явный выбор (в main-таблицу, kill switch не трогаем)."""
        active = {n for n, _, _ in act}

        def up(prof, dev=None):
            if prof not in active and now - self.probed.get("w:" + prof, 0) > 15:
                self.probed["w:" + prof] = now
                run(["nmcli", "con", "up", prof] + (["ifname", dev] if dev else []), timeout=60)

        if ni == "wire":
            up("vpnbox-wan-eth")                       # eth0 — аплинк (берём интернет)
        if no == "wire":
            up("vpnbox-lan-usb") if ni == "wire" else up("vpnbox-lan")  # eth0 занят аплинком → раздаём по USB

    def auto_revert(self, now):
        """Нет интернета дольше 2 мин после смены режима → вернуть «Авто» (защита от неверного выбора вслепую)."""
        s = load_settings()
        if uplinks():
            if s.get("net_pending") is not None:
                s.pop("net_pending", None)
                save_settings(s)
        else:
            pend = s.get("net_pending")
            if pend and now - pend > 120:
                s["net_in"], s["net_out"] = "auto", "auto"
                s.pop("net_pending", None)
                save_settings(s)
                log("нет интернета через 2 мин после смены режима — вернул «Авто»")


def netd():
    ensure_settings()
    st = Netd(time.time())
    while True:
        try:
            st.tick(time.time())
        except Exception as e:  # noqa: BLE001
            log(f"error: {e}")
        time.sleep(5)

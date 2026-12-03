"""Главная страница: главное одной строкой, путь трафика, серверы, «Без VPN», обновление.

Сообщение о результате действия хранится здесь же, в памяти панели (Flash): после POST браузер уходит на
/?m=<ключ>, и сообщение показывается рядом с тем, что менялось, — в звене пути или в разделе. Текст сообщения
в адрес не попадает: чужая ссылка не может подсунуть на страницу свой текст.
"""

import secrets
import threading
import time

from . import view_dpi, view_path, view_servers, view_update
from .layout import esc, note, page
from .model import NODES, Snapshot, chain, summary

FLASH_TTL = 120   # секунд: сколько сообщение показывается при обновлении страницы
_flash, _flash_lock = {}, threading.Lock()


def flash_put(result):
    """Запомнить результат действия; вернуть ключ для адреса страницы."""
    key = secrets.token_urlsafe(6)
    with _flash_lock:
        now = time.time()
        for k in [k for k, (t, _) in _flash.items() if now - t > FLASH_TTL]:
            del _flash[k]
        _flash[key] = (now, result)
    return key


def flash_get(key):
    with _flash_lock:
        t, r = _flash.get(key or "", (0, None))
    return r if r and time.time() - t <= FLASH_TTL else None


def anchor(at):
    """Куда прокрутить страницу после действия: звено пути или раздел."""
    return f"n-{at}" if at in NODES else at


def banner(s, n):
    state, title, text, action = summary(s, n)
    btn = ""
    if action:
        label, target = action
        if target.startswith("POST "):
            btn = (f"<form method=post action={target[5:]} class=inline><button class=pri>{esc(label)}</button>"
                   "</form>")
        else:   # "#n-звено" — открыть звено (без скрипта — через адрес /?open=), "#раздел" — перейти к разделу
            key = target[3:] if target.startswith("#n-") else ""
            href = (f"/?open={key}" if key else "") + target
            btn = f'<a class="btn pri" href="{esc(href)}">{esc(label)}</a>'
    role = "alert" if state == "bad" else "status"
    mark = {"ok": "✓", "warn": "!", "bad": "✕"}[state]
    return (f'<div class="banner is-{state}" role={role}><span class=mk aria-hidden=true>{mark}</span>'
            f'<div class=bt><h1>{title}</h1>' + (f"<p>{text}</p>" if text else "") + f"</div>{btn}</div>")


def render(client="", flash=None, open_key=""):
    """Вся страница для устройства из сети client ("ap", "eth", "usb")."""
    s = Snapshot(client)
    n = chain(s)
    at = flash.at if flash else ""
    open_key = at if at in NODES else open_key if open_key in NODES else ""
    body = (banner(s, n) + view_path.render(s, n, open_key) + view_servers.render(s)
            + view_dpi.render(s) + view_update.render(s))
    if flash:
        msg = note(flash.state, esc(flash.text), role="alert" if flash.state == "bad" else "status", flash=True)
        marker = f"<!--msg:{at}-->"
        body = body.replace(marker, msg, 1) if marker in body else msg + body
    return page(body, update_badge=s.update_available, refresh=bool(s.dpi_job.get("running")))

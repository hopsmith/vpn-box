"""HTTP-сервер панели (порт 80): кто может её открыть, защита от подделки запросов, адреса страниц.

Защита:
- панель отвечает только устройствам из сетей раздачи Pi и только на адресах Pi в этих сетях (не со стороны
  роутера или провайдера, даже если подсети совпали);
- Host — одно из имён Pi или IPv4-адрес: так чужой сайт не обратится к панели через подмену DNS (DNS rebinding);
- POST — только со страниц самой панели (Origin/Referer): чужой сайт не нажмёт кнопку за вас;
- Content-Security-Policy без встроенных скриптов и стилей, запрет показа во фрейме.
"""

import ipaddress
import json
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import VERSION
from ..dpi import dpi_recover
from ..network import LANS, PANEL_ACTIVE, PANEL_ADDRS
from ..update import upd_auto, upd_running, upd_state, upd_text
from . import actions, pages
from .model import client_net

LOCAL_NAMES = {"control", "control.vpn", "vpnbox", "vpnbox.vpn", "vpnbox.local"}
CSP = ("default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
           "Referrer-Policy": "same-origin"}
MAX_FORM = 64 << 10

# стили и скрипт читаются один раз при запуске: во время обновления файлы на диске меняются,
# а работающая панель должна отдавать те, что подходят к её собственной разметке
_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC = {}
for _name, _type in (("style.css", "text/css; charset=utf-8"), ("app.js", "text/javascript; charset=utf-8")):
    with open(os.path.join(_STATIC_DIR, _name), encoding="utf-8") as _f:
        STATIC["/static/" + _name] = (_f.read(), _type)


def host_ok(netloc):
    """Host — одно из имён Pi или IPv4-адрес."""
    h = (netloc or "").strip().lower()
    h = (h.rsplit(":", 1)[0] if ":" in h else h).rstrip(".")
    if h in LOCAL_NAMES:
        return True
    try:
        ipaddress.IPv4Address(h)
        return True
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "vpn-box"
    sys_version = ""

    def allowed(self):
        """Устройство из сети раздачи обращается к адресу Pi в этой сети по имени Pi или IP."""
        try:
            ip = ipaddress.ip_address(self.client_address[0])
            local = self.connection.getsockname()[0]
        except (ValueError, OSError):
            return False
        ok = any(ip in n for n in LANS) and local in PANEL_ADDRS and host_ok(self.headers.get("Host"))
        if ok:
            try:
                open(PANEL_ACTIVE, "w").close()   # для netd: панелью пользуются — свою сеть Pi не трогать
            except OSError:
                pass
        return ok

    def same_origin(self):
        """POST — только со страниц самой панели."""
        host = (self.headers.get("Host") or "").strip().lower()
        for hdr in ("Origin", "Referer"):
            v = self.headers.get(hdr)
            if v:
                return urllib.parse.urlsplit(v.strip()).netloc.lower() == host
        return True   # не браузер (curl и т. п.): подделать запрос от чужого сайта он не может

    def send(self, code, body, ctype="text/html; charset=utf-8", loc=None, cache="no-store"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        for k, v in HEADERS.items():
            self.send_header(k, v)
        if loc:
            self.send_header("Location", loc)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def client(self):
        return client_net(self.client_address[0])

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/health" and self.client_address[0] == "127.0.0.1":
            # проверка после обновления (запрос с самого Pi): страница собирается целиком, как для человека
            try:
                pages.render()
                return self.send(200, json.dumps({"version": VERSION}), "application/json")
            except Exception as e:  # noqa: BLE001
                return self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}), "application/json")
        if not self.allowed():
            return self.send(403, "forbidden", "text/plain; charset=utf-8")
        if url.path in STATIC:
            body, ctype = STATIC[url.path]
            # в адресе — ?v=версия: после обновления браузер возьмёт новые файлы
            return self.send(200, body, ctype, cache="public, max-age=31536000, immutable")
        if url.path == "/update/status":
            st = upd_state()
            return self.send(200, json.dumps({"running": upd_running(st), "step": st.get("step", ""), "n": st.get("n"),
                                              "of": st.get("of"), "text": upd_text(st), "version": VERSION},
                                             ensure_ascii=False), "application/json")
        if url.path in ("/", "/index.html"):
            q = urllib.parse.parse_qs(url.query)
            flash = pages.flash_get(q.get("m", [""])[0])
            return self.send(200, pages.render(self.client(), flash, q.get("open", [""])[0]))
        self.send(404, "not found", "text/plain; charset=utf-8")

    do_HEAD = do_GET

    def do_POST(self):
        if not self.allowed() or not self.same_origin():
            return self.send(403, "forbidden", "text/plain; charset=utf-8")
        act = actions.ACTIONS.get(urllib.parse.urlsplit(self.path).path)
        if not act:
            return self.send(404, "not found", "text/plain; charset=utf-8")
        n = min(int(self.headers.get("Content-Length") or 0), MAX_FORM)
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"),
                                                         keep_blank_values=True).items()}
        try:
            result = act(form, self.client())
        except Exception as e:  # noqa: BLE001
            result = actions.bad(f"Ошибка: {type(e).__name__}: {e}", form.get("at") or "path")
        # 303 → GET: обновление страницы не повторяет действие
        self.send(303, "", loc=f"/?m={pages.flash_put(result)}#{pages.anchor(result.at)}")

    def log_message(self, *a):
        pass


def serve():
    """vpnbox web: панель и фоновые задачи панели."""
    threading.Thread(target=dpi_recover, daemon=True).start()   # подбор стратегии мог прерваться перезапуском
    threading.Thread(target=upd_auto, daemon=True).start()      # проверка обновлений раз в день
    ThreadingHTTPServer(("0.0.0.0", 80), Handler).serve_forever()

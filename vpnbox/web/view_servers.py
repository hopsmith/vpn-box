"""Раздел «Серверы VPN»: подписки (входы) и свои серверы. Здесь они добавляются и удаляются,
а выбираются — в звеньях пути «Через что подключаемся» и «Где выходим в интернет»."""

import urllib.parse

from ..mihomo import last_delay
from .layout import esc, post_button


def _subs(s):
    rows = ""
    for sub in s.subs:
        u = urllib.parse.urlsplit(sub["url"])
        short = f"{u.scheme}://{u.netloc}/…{u.path[-6:]}"
        nodes = s.nodes.get(sub["id"], [])
        alive = sum(1 for x in nodes if s.alive(x))
        cnt = (f'узлов {len(nodes)}, отвечают <b class={"ok" if alive else "bad"}>{alive}</b>' if nodes
               else "<span class=bad>узлы не загружены</span>")
        rows += (f'<li><span class=grow><b>{esc(sub["name"])}</b> <span class="mut small">· {cnt}</span>'
                 f'<span class="mut small block">{esc(short)}</span></span>'
                 + post_button("/sub/del", "Удалить", "danger", f"Удалить подписку «{sub['name']}»?", {"id": sub["id"]})
                 + "</li>")
    if not rows:
        rows = ("<li class=bad>Подписок нет. Без них выйти в интернет можно только через свой сервер-вход "
                "(AmneziaWG) или в режиме «Без VPN».</li>")
    return f"""<h3>Подписки</h3>
<p class=hintline>Подписка — список серверов от VPN-сервиса. Списки обновляются сами раз в час. Серверы в России
не используются: через них не обойти российские блокировки.</p>
<ul class=rows>{rows}</ul>
<div class=actions>{post_button("/sub/refresh", "Обновить списки сейчас")}</div>
<details class=more><summary>Добавить подписку</summary>
<form method=post action=/sub/add class=stack>
<label class=f>Название<input name=name maxlength=30 required placeholder="например, Мой VPN"></label>
<label class=f>Ссылка подписки<input name=url type=url required placeholder="https://…" inputmode=url
 autocomplete=off spellcheck=false></label>
<div class=actions><button class=pri>Добавить</button></div></form></details>"""


def _own(s):
    rows = ""
    for x in s.servers:
        info = s.own.get(x["name"], {})
        if x.get("type") == "awg":
            role, used = "вход · AmneziaWG, напрямую", x["name"] == s.entry_now
        else:
            role, used = "выход · через вход", x["name"] == s.exit_now
        d = last_delay(info)
        state = (f"<span class=ok>{d} мс</span>" if s.alive(info) else
                 "<span class=bad>не отвечает</span>" if info.get("history") else "<span class=mut>не проверен</span>")
        rows += (f'<li><span class=grow><b>{esc(x["name"])}</b>'
                 + (" <span class=ok>· используется</span>" if used else "")
                 + f'<span class="mut small block">{role} · {esc(str(x.get("server", "")))}</span></span>{state}'
                 + post_button("/server/del", "Удалить", "danger", f"Удалить свой сервер «{x['name']}»?",
                               {"id": x.get("id", "")}) + "</li>")
    if not rows:
        rows = "<li class=mut>Своих серверов нет.</li>"
    return f"""<h3>Свои серверы</h3>
<p class=hintline><b>Выход</b> (VLESS-Reality, VLESS-gRPC, Shadowsocks-2022) — ваш VPS: через него трафик выходит в интернет,
а Pi подключается к нему только через вход, поэтому провайдер его не видит. <b>Вход</b> (AmneziaWG) — сам
пробивает блокировки и работает одним шагом.</p>
<ul class=rows>{rows}</ul>
<details class=more><summary>Добавить свой сервер</summary>
<form method=post action=/server/add class=stack>
<label class=f>Название<input name=name maxlength=40 placeholder="например, Мой VPS"></label>
<label class=f>Ссылка или конфиг<textarea name=link rows=3 required spellcheck=false
 placeholder="vless://…reality…   или   [Interface]…   или   vpn://…"></textarea></label>
<p class=hintline>Роль определится сама: VLESS (Reality или gRPC) — выход, AmneziaWG (.conf или vpn:// с сервером) — вход.</p>
<div class=actions><button class=pri>Добавить</button></div></form></details>"""


def render(s):
    return f"""<section class=card id=servers aria-labelledby=servers-h>
<h2 id=servers-h>Серверы VPN</h2>
<!--msg:servers-->
{_subs(s)}{_own(s)}
<div class=actions>{post_button("/check", "Проверить скорость всех серверов", fields={"at": "servers"})}</div>
</section>"""

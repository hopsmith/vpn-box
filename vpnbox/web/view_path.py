"""Раздел «Путь трафика»: звенья от ваших устройств до сайтов.

Нажатие на звено раскрывает его варианты. Выбранное — черновик: звено показывает «будет: …», а всё
применяется одной кнопкой «Применить» (форма pathf; переключатели привязаны к ней атрибутом form, потому что
внутри звеньев есть и свои формы — подключение к Wi-Fi, настройки точки доступа). Без скрипта всё работает
так же, только без предпросмотра.
"""

from ..dpi import DPI_NAME
from ..dpi_strategies import DPI_ENGINES
from ..mihomo import last_delay
from .layout import chip, esc, icon, note, option, post_button
from .model import NODES, node_name
from .view_wifi import ap_settings, networks

TITLES = {"devices": "Ваши устройства", "pi": "vpn-box", "uplink": "Интернет для Pi",
          "entry": "Через что подключаемся", "exit": "Где выходим в интернет", "sites": "Что видят сайты"}
ICON = {"devices": "devices", "pi": "box", "uplink": "uplink", "entry": "entry", "exit": "exit", "sites": "sites"}
F = "pathf"   # id формы черновика


def _radios(name, cur, choices):
    """choices: (значение, заголовок, пояснение, кратко для звена)."""
    return "<div class=opts>" + "".join(
        option(name, v, esc(t), esc(d), checked=v == cur, form=F, summary=short) for v, t, d, short in choices) + "</div>"


def _ed_devices(s):
    ssid = s.settings["ap_ssid"]
    out = [("auto", "Авто — рекомендуется", "Pi сам решает по тому, что подключено: раздаёт свою сеть Wi-Fi и порт", "авто"),
           ("wifi", "Своя сеть Wi-Fi Pi", f"устройства подключаются к сети «{ssid}»", f"Wi-Fi «{ssid}»"),
           ("wire", "Кабель", "компьютер — в порт Pi или в USB-переходник, если порт занят роутером", "кабель")]
    return (f'<fieldset><legend class=sr>Как устройства подключаются к Pi</legend>{_radios("net_out", s.settings.get("net_out", "auto"), out)}'
            f"</fieldset>{ap_settings(s)}")


def _ed_pi(s):
    return ('<p>Если VPN не работает, Pi не выпускает трафик устройств в интернет напрямую — так ваш настоящий IP '
            'не утечёт. Помогает перезапуск VPN, если что-то зависло.</p>'
            '<div class=actions>' + post_button("/restart", "Перезапустить VPN") + "</div>")


def _ed_uplink(s):
    inn = [("auto", "Авто — рекомендуется", "кабель от роутера, если он подключён, иначе Wi-Fi", "авто"),
           ("wifi", "Wi-Fi", "сеть выбирается ниже", "Wi-Fi"),
           ("wire", "Кабель от роутера", "в порт Pi; устройства тогда — по Wi-Fi Pi или через USB-переходник",
            "кабель от роутера")]
    return (f'<fieldset><legend class=sr>Откуда Pi берёт интернет</legend>{_radios("net_in", s.settings.get("net_in", "auto"), inn)}'
            f"</fieldset>{networks(s)}")


def _server_list(s, cur):
    """Все узлы подписок — переключатели; неработающие недоступны (кроме выбранного сейчас)."""
    out, total = "", 0
    names = {x["id"]: x["name"] for x in s.subs}
    for pid, nodes in s.nodes.items():
        rows = ""
        for x in sorted(nodes, key=lambda x: (not s.alive(x), last_delay(x) or 1e9, x["name"])):
            d, dead = last_delay(x), bool(x.get("history")) and not s.alive(x)
            tag = (f"<span class=ok>{d} мс</span>" if s.alive(x) else "<span class=bad>не отвечает</span>" if dead
                   else "<span class=mut>не проверен</span>")
            rows += option("entry", x["name"], esc(node_name(x["name"])), checked=x["name"] == cur,
                           disabled=dead and x["name"] != cur, form=F, summary=f"VPN, {node_name(x['name'])}", tag=tag)
            total += 1
        out += f'<p class=grp>Подписка «{esc(names.get(pid, pid))}»</p><div class=opts>{rows}</div>'
    if not total:
        return ""
    is_node = any(x.get("name") == cur for ps in s.nodes.values() for x in ps)
    search = ('<input type=search data-filter="#srvlist" placeholder="Найти сервер" aria-label="Найти сервер">'
              if total > 8 else "")
    return (f'<details class=more{" open" if is_node else ""}><summary>Выбрать сервер вручную · {total}</summary>'
            f'{search}<div id=srvlist>{out}</div></details>')


def _ed_entry(s):
    if not s.entry:
        return note("bad", "VPN не отвечает — выбрать вход сейчас нельзя. Перезапустите VPN (звено «vpn-box»).")
    cur, eall = s.entry_now, set(s.entry.get("all") or [])
    auto_now = node_name(s.auto.get("now", ""))
    opts = option("entry", "AUTO", "Лучший рабочий из всех подписок",
                  esc(f"сейчас {auto_now}") if auto_now and auto_now != "REJECT" else "сервер выбирается и меняется сам",
                  checked=cur == "AUTO", form=F, summary="VPN, лучший рабочий сервер")
    for sub in s.subs:
        nodes = s.nodes.get(sub["id"], [])
        alive = sum(1 for x in nodes if s.alive(x))
        desc = f"отвечают {alive} из {len(nodes)}" if nodes else "узлы не загружены"
        opts += option("entry", f"Авто · {sub['name']}", f"Лучший рабочий в «{esc(sub['name'])}»", esc(desc),
                       checked=cur == f"Авто · {sub['name']}", form=F, summary=f"VPN, лучший рабочий в «{sub['name']}»")
    html = f'<fieldset><legend class=sr>Через что подключаемся</legend><p class=grp>VPN — сервер выбирается сам</p><div class=opts>{opts}</div>'
    html += _server_list(s, cur)
    awg = [x for x in s.servers if x.get("type") == "awg" and x["name"] in eall]
    if awg:
        rows = "".join(option("entry", x["name"], esc(x["name"]), "AmneziaWG, напрямую", checked=cur == x["name"],
                              form=F, summary=f"свой сервер «{x['name']}»",
                              tag=f"<span class=ok>{last_delay(s.own.get(x['name'], {}))} мс</span>"
                              if s.alive(s.own.get(x["name"], {})) else "")
                       for x in awg)
        html += f'<p class=grp>Свои серверы</p><div class=opts>{rows}</div>'
    eng = DPI_ENGINES[s.dpi_engine]
    ok = s.dpi_installed.get(s.dpi_engine)
    html += ('<p class=grp>Без VPN</p><div class=opts>'
             + option("entry", DPI_NAME, f"Обход блокировок — {eng}" + ("" if ok else " (не установлен)"),
                      "VPN не используется: сайты видят ваш настоящий IP, провайдер — какие сайты вы открываете",
                      checked=s.in_dpi, disabled=not ok and not s.in_dpi, form=F, summary=f"без VPN, {eng}")
             + "</div></fieldset><p class=hintline>Помогает с YouTube, Discord и другими сайтами, которые блокируют "
             "«по содержимому». Движок и стратегия — в разделе <a href=#dpi>«Без VPN»</a>.</p>")
    html += ('<div class=actions>' + post_button("/check", "Проверить скорость серверов")
             + '<span class=mut>замер по всей цепочке, около 10 секунд</span></div>')
    return html


def _ed_exit(s):
    pall = set(s.proxy.get("all") or [])
    if not s.proxy:
        return note("bad", "VPN не отвечает — выбрать выход сейчас нельзя.")
    rows = option("exit", "ENTRY", "Там же, где вход", "отдельного сервера-выхода нет: сайты видят IP входа",
                  checked=s.exit_now in ("ENTRY", ""), form=F, summary="там же, где вход")
    for x in s.servers:
        if x.get("type") == "awg" or x["name"] not in pall:
            continue
        info = s.own.get(x["name"], {})
        tag = (f"<span class=ok>{last_delay(info)} мс</span>" if s.alive(info)
               else "<span class=bad>не отвечает</span>" if info.get("history") else "")
        rows += option("exit", x["name"], f"Свой сервер «{esc(x['name'])}»",
                       "сайты видят его IP, провайдер — только вход", checked=s.exit_now == x["name"], form=F,
                       summary=f"свой сервер «{x['name']}»", tag=tag)
    hint = ("" if len(pall) > 1 else '<p class=hintline>Свой сервер-выход (ваш VPS с VLESS-Reality или Shadowsocks) '
            'добавляется в разделе <a href=#servers>«Серверы»</a>.</p>')
    return f'<fieldset><legend class=sr>Где выходим в интернет</legend><div class=opts>{rows}</div></fieldset>{hint}'


EDITORS = {"devices": _ed_devices, "pi": _ed_pi, "uplink": _ed_uplink, "entry": _ed_entry, "exit": _ed_exit}


def _via(s, key):
    """Подпись на линии перед звеном: кто что видит на этом участке."""
    if key == "entry":
        return "провайдер видит, какие сайты вы открываете" if s.in_dpi else "провайдер видит только подключение к VPN"
    return ""


def render(s, n, open_key=""):
    broken, items = False, ""
    for key in NODES:
        st = n[key]
        summary = (f'<span class="ic is-{st["state"]}">{icon(ICON[key])}</span><span class=nt>'
                   f'<span class=rh><span class=role>{TITLES[key]}</span>{chip(st["state"], st["chip"])}</span>'
                   f'<span class=val>{st["value"]}</span>'
                   + (f'<span class=det>{st["detail"]}</span>' if st.get("detail") else "")
                   + "<span class=pend hidden></span></span>")
        via = _via(s, key)
        flow = "broken" if broken else "ok"
        head = f'<li class="node is-{st["state"]} in-{flow}" id=n-{key} data-node={key}>'
        if key != NODES[0]:   # линия от предыдущего звена; пунктир — трафик сюда не доходит
            head += ('<div class=conn><span class=line aria-hidden=true></span>'
                     + (f"<p class=via>{via}</p>" if via else "") + "</div>")
        if key in EDITORS:
            body = (f'<details name=node{" open" if key == open_key else ""}><summary>{summary}'
                    '<span class=chev aria-hidden=true></span></summary>'
                    f'<div class=editor><!--msg:{key}-->{EDITORS[key](s)}</div></details>')
        else:
            body = f"<div class=static>{summary}</div>"
        items += f"{head}{body}</li>"
        if key in ("uplink", "entry", "exit") and st["state"] == "bad":
            broken = True
    client = s.client if s.client in ("ap", "eth", "usb") else ""
    return f"""<section class=card id=path aria-labelledby=path-h>
<h2 id=path-h>Путь трафика</h2>
<p class=lead>Откуда Pi берёт интернет, через что подключается и где выходит. Нажмите на звено, чтобы изменить его.</p>
<!--msg:path-->
<ol class=chain data-client={client} data-two={"1" if s.two_wired else "0"}>{items}</ol>
<form id={F} method=post action=/path></form>
<div class=applybar id=applybar>
<p class=chg id=chg role=status>Изменения в звеньях применяются все сразу кнопкой «Применить».</p>
<div class=btns><button type=reset form={F} class=ghost>Сбросить</button>
<button form={F} class=pri id=applybtn>Применить</button></div></div>
</section>"""

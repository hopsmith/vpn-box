"""Каркас страницы панели и мелкие общие части разметки."""

import html

from .. import VERSION

# Значки 24×24 из линий; цвет — цвет текста (см. .ico в style.css)
ICONS = {
    "devices": '<rect x="2" y="5" width="14" height="10" rx="1.5"/><path d="M1 18.5h16"/>'
               '<rect x="18" y="9" width="5" height="10" rx="1"/>',
    "box": '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 12h.01M10.5 12h.01M14 12h3"/>',
    "uplink": '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01"/>',
    "entry": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "exit": '<path d="M13 4H6v16h7M10 12h11M18 9l3 3-3 3"/>',
    "sites": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
}
MARK = {"ok": "✓", "warn": "!", "bad": "✕", "off": "–"}   # смысл состояния — не только цветом
NAV = (("path", "Путь"), ("servers", "Серверы"), ("dpi", "Без VPN"), ("update", "Обновление"))


def esc(s):
    return html.escape(str(s))


def icon(name):
    return f'<svg class=ico viewBox="0 0 24 24" aria-hidden=true focusable=false>{ICONS[name]}</svg>'


def chip(state, text):
    return f'<span class="chip is-{state}"><span aria-hidden=true>{MARK[state]}</span> {esc(text)}</span>'


def note(state, text_html, role="status", flash=False):
    """Блок с итогом или предупреждением. text_html — уже готовая разметка.

    flash — итог только что сделанного действия: после перехода на страницу на него переводится фокус
    (как у «notification banner» GOV.UK), и программа чтения с экрана сразу его прочитает.
    """
    attrs = " id=flash tabindex=-1" if flash else ""
    return (f'<div class="note is-{state}" role={role}{attrs}><span class=mk aria-hidden=true>{MARK.get(state, "i")}'
            f'</span><div>{text_html}</div></div>')


def option(name, value, title, desc="", checked=False, disabled=False, form="", summary="", tag=""):
    """Вариант выбора — карточка с переключателем. title/desc/tag — готовая разметка.
    form — id формы, к которой относится выбор (черновик пути); summary — краткий текст для звена."""
    attrs = (f'type=radio name={name} value="{esc(value)}"' + (" checked" if checked else "")
             + (" disabled" if disabled else "") + (f" form={form}" if form else "")
             + (f' data-sum="{esc(summary)}"' if summary else ""))
    return (f'<label class=opt><input {attrs}><span class=ot><span class=t>{title}</span>'
            + (f"<span class=d>{desc}</span>" if desc else "") + "</span>"
            + (f"<span class=tag>{tag}</span>" if tag else "") + "</label>")


def post_button(action, label, cls="", confirm="", fields=None):
    """Кнопка, которая сразу выполняет действие. confirm — вопрос перед необратимым действием: тогда кнопка
    сначала раскрывает вопрос и настоящую кнопку (без всплывающих окон; работает и без скрипта)."""
    hidden = "".join(f'<input type=hidden name={k} value="{esc(v)}">' for k, v in (fields or {}).items())
    form = f'<form class=inline method=post action={action}>{hidden}<button class="{cls}">{label}</button></form>'
    if not confirm:
        return form
    return (f'<details class=ask><summary class="btn {cls}">{_toggle(label)}</summary>'
            f'<div class=ask-body><p>{esc(confirm)}</p>{form}</div></details>')


def _toggle(label):
    """Надпись кнопки, раскрывающей подтверждение: пока оно открыто, та же кнопка — «Отмена»."""
    return f"<span class=when-closed>{label}</span><span class=when-open>Отмена</span>"


def confirm_block(label, body_html, action, button, cls="pri"):
    """Двухшаговое подтверждение без всплывающих окон: кнопка раскрывает пояснение и настоящую кнопку."""
    return (f'<details class=confirm><summary class="btn {cls}">{_toggle(label)}</summary><div class=confirm-body>'
            f'{body_html}<form method=post action={action}><button class={cls}>{button}</button></form></div></details>')


def plural(n, one, few, many):
    n10, n100 = n % 10, n % 100
    word = one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
    return f"{n} {word}"


def page(body, update_badge=False, refresh=False):
    """Вся страница. refresh — перезагрузка раз в 5 с (пока идёт подбор стратегии «Без VPN»)."""
    meta = '<meta http-equiv=refresh content="5">' if refresh else ""
    nav = ""
    for key, title in NAV:
        dot = '<span class=dot title="Есть новая версия"></span>' if key == "update" and update_badge else ""
        nav += f"<a href=#{key}>{title}{dot}</a>"
    return f"""<!doctype html>
<html lang=ru><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=color-scheme content="light dark">{meta}
<title>vpn-box</title>
<link rel=stylesheet href="/static/style.css?v={VERSION}">
<script src="/static/app.js?v={VERSION}" defer></script></head>
<body><a class=skip href=#main>К содержимому</a>
<header class=top><div class=wrap><span class=brand>{icon("box")}vpn-box</span>
<nav aria-label="Разделы панели">{nav}</nav></div></header>
<main id=main class=wrap>
{body}
<footer><p class=mut>vpn-box {VERSION}</p></footer>
</main></body></html>"""

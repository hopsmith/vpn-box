"""Раздел «Без VPN: обход блокировок»: движок, стратегия, проверка сайтов и подбор стратегии.
Сам режим включается в пути трафика — звено «Через что подключаемся»."""

import time

from ..dpi import dpi_domains, dpi_strategy
from ..dpi_strategies import DPI_ENGINES, DPI_PRESETS
from .layout import esc, note, option

ABOUT = {"byedpi": "лёгкий прокси: режет и переставляет данные в начале соединения",
         "zapret2": "меняет сами пакеты в ядре; приёмов больше, ресурсов нужно чуть больше"}


def _strategy(s, eng):
    cur = dpi_strategy(eng, s.settings)
    idx = next((str(i) for i, (_, a) in enumerate(DPI_PRESETS[eng]) if a == cur), "custom")
    opts = "".join(f'<option value={i}{" selected" if str(i) == idx else ""}>{i + 1}. {esc(lb)}</option>'
                   for i, (lb, _) in enumerate(DPI_PRESETS[eng]))
    opts += f'<option value=custom{" selected" if idx == "custom" else ""}>своя стратегия</option>'
    return (f'<div class=stack data-eng={eng}><label class=f>Стратегия {DPI_ENGINES[eng]}'
            f'<select name=preset_{eng} data-custom="#custom_{eng}">{opts}</select></label>'
            f'<label class=f id=custom_{eng}>Своя стратегия — параметры {DPI_ENGINES[eng]}, как в командной строке'
            f'<input name=custom_{eng} value="{esc(cur if idx == "custom" else "")}" spellcheck=false autocomplete=off>'
            f"</label></div>")


def _results(st):
    when = time.strftime("%H:%M", time.localtime(st.get("time") or 0))
    if st.get("kind") == "pick":
        out = f"<h3>Подбор стратегии ({esc(DPI_ENGINES.get(st.get('engine'), ''))}, {when})</h3><ul class=rows>"
        out += "".join(f'<li><span class=grow>{esc(r["label"])}</span><span class={"ok" if r["ok"] else "bad"}>'
                       f'открылось {r["ok"]} из {len(r["domains"])}</span></li>' for r in st.get("results") or [])
        out += "</ul>"
        return out + (note("ok" if st.get("ok") else "warn", esc(st["message"])) if st.get("message") else "")
    if not st.get("results"):
        return ""
    r = st["results"][0]
    out = f"<h3>Проверка в {when}: «{esc(r['label'])}»</h3><ul class=rows>"
    out += "".join(f'<li><span class=grow>{esc(d["d"])}</span><span class={"ok" if d["ok"] else "bad"}>'
                   f'{"✓" if d["ok"] else "✕"} {esc(d["info"])}</span></li>' for d in r["domains"])
    return out + "</ul>"


def render(s):
    st, eng, on = s.dpi_job, s.dpi_engine, s.dpi_on
    running = bool(st.get("running"))
    if on and s.dpi_running:
        status = note("ok", f"Включён: {DPI_ENGINES[eng]}. Сайты видят ваш настоящий IP.")
    elif on:
        status = note("bad", "Включён, но движок обхода не запущен — интернет заблокирован. "
                             "Перезапустите VPN (звено <a href=#n-pi>«vpn-box»</a>).")
    else:
        status = ('<p>Сейчас выключен. Включается в пути трафика: звено <a href=#n-entry>«Через что подключаемся»</a> '
                  "→ «Без VPN».</p>")
    if not any(s.dpi_installed.values()):
        status += note("bad", "Движки не установлены. Запустите установщик ещё раз — Pi нужен интернет.")
    engines = "".join(option("engine", e, f"{name}" + ("" if s.dpi_installed[e] else " (не установлен)"),
                             esc(ABOUT[e]), checked=e == eng, disabled=not s.dpi_installed[e] and e != eng)
                      for e, name in DPI_ENGINES.items())
    dis = "" if on and not running else " disabled"
    if running:
        res = note("run", f"Идёт подбор: {esc(st.get('progress') or 'начинаю')}. Страница обновляется сама.")
    else:
        res = _results(st)
    return f"""<section class=card id=dpi aria-labelledby=dpi-h>
<h2 id=dpi-h>Без VPN: обход блокировок</h2>
<p class=lead>Трафик идёт к сайтам напрямую, без VPN-сервера, а движок обхода меняет начало соединения так, чтобы
оборудование провайдера (ТСПУ) не узнало заблокированный сайт.</p>
<details class=more><summary>Когда помогает, а когда нет</summary>
<p>Помогает с сайтами, которые блокируют «по содержимому» соединения, — например, YouTube и Discord.</p>
<p>Не поможет, если сайт сам не пускает пользователей из России, если заблокирован его IP-адрес или провайдер
включил «белые списки» — тогда нужен VPN. Без VPN сайты видят ваш настоящий IP, а провайдер — какие сайты
вы открываете.</p></details>
<!--msg:dpi-->{status}
<form method=post action=/dpi/save class=stack>
<fieldset><legend>Движок</legend><div class=opts>{engines}</div></fieldset>
{_strategy(s, "byedpi")}{_strategy(s, "zapret2")}
<label class=f>Сайты для проверки<input name=domains value="{esc(" ".join(dpi_domains(s.settings)))}"
 spellcheck=false autocomplete=off></label>
<p class=hintline>Через пробел, до 8 адресов.</p>
<div class=actions><button class=pri>Сохранить</button></div></form>
<div class=actions><form class=inline method=post action=/dpi/test><button{dis}>Проверить сайты</button></form>
<form class=inline method=post action=/dpi/pick><button{dis}>Подобрать стратегию</button></form></div>
<p class=hintline>Подбор перебирает стратегии на настоящем подключении (1–3 минуты); всё это время интернет
«Без VPN» прерывается. Лучшая стратегия сохраняется сама.</p>
{res}
</section>"""


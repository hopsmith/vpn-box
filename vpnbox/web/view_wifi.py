"""Wi-Fi в звеньях пути: сети рядом (откуда Pi берёт интернет) и своя сеть Pi (как к нему подключаются)."""

from ..config import WIFI_MODES
from .layout import esc, post_button

BANDS = {"auto": "Авто", "a": "5 ГГц — быстрее", "bg": "2,4 ГГц — дальше"}


def _band_select(bands, cur="auto", label="Диапазон"):
    keys = ["auto"] + (["a"] if "5" in bands else []) + (["bg"] if "2.4" in bands else [])
    opts = "".join(f'<option value={k}{" selected" if k == cur else ""}>{BANDS[k]}</option>' for k in keys)
    return f'<select name=band aria-label="{label}">{opts}</select>'


def _row(s, n):
    ssid, e = n["ssid"], esc(n["ssid"])
    bands = n.get("bands", [])
    two = len(bands) >= 2
    meta = [f"сигнал {n['signal']}%"] + (["5 и 2,4 ГГц" if two else f"{bands[0].replace('.', ',')} ГГц"] if bands else [])
    if ssid in s.saved and ssid != s.ssid:
        meta.append("сохранена")
    lock = '<span aria-label="с паролем" title="с паролем">🔒</span> ' if n["secure"] else ""
    hidden = f'<input type=hidden name=ssid value="{e}">'
    bsel = _band_select(bands) if two else ""
    if ssid == s.ssid:
        action = "<span class=ok>✓ подключено</span>"
        if two:
            cur = {"5": "a", "2.4": "bg"}.get(s.band, "auto")
            action = (f'<details class=inline-form><summary class=btn>Диапазон</summary>'
                      f'<form method=post action=/wifi/band class=actions>{_band_select(bands, cur)}'
                      f'<button class=pri>Переключить</button></form></details>{action}')
    elif ssid in s.saved or not n["secure"]:
        action = f'<form method=post action=/wifi/connect class=actions>{hidden}{bsel}<button class=pri>Подключить</button></form>'
    else:
        action = (f'<details class=inline-form><summary class="btn pri">Подключить</summary>'
                  f'<form method=post action=/wifi/connect class=stack>{hidden}'
                  f'<label class=f>Пароль сети «{e}»<input type=password name=password required minlength=8 '
                  f'autocomplete=off data-reveal></label>{bsel}<button class=pri>Подключить</button></form></details>')
    return (f'<li><span class=grow><b>{lock}{e}</b><span class="mut small"> · {" · ".join(meta)}</span></span>'
            f"{action}</li>")


def networks(s):
    """Сети Wi-Fi рядом: подключение одной кнопкой (с паролем — если сеть новая)."""
    if s.ap_on and s.client == "ap":
        head = ('<p class=hintline>Вы подключены к Wi-Fi-сети самого Pi: пока она работает, искать сети нельзя '
                '(Wi-Fi-модуль у Pi один), поэтому показан последний сохранённый список.</p>')
    elif s.ap_on:
        head = ('<p class=hintline>Pi сейчас раздаёт свою сеть Wi-Fi. Выберите сеть ниже — Pi подключится к ней '
                'и будет подключаться сам после каждого включения.</p>')
    else:
        head = ""
    rows = "".join(_row(s, n) for n in s.nets) or '<li class=mut>Сети не найдены — обновите список.</li>'
    forget = "".join(
        f'<li><span class=grow>{esc(ssid)}</span>'
        + post_button("/wifi/forget", "Забыть", "danger", f"Забыть сеть «{ssid}»?", {"name": prof}) + "</li>"
        for ssid, prof in sorted(s.saved.items()))
    return f"""<h3>Сети Wi-Fi рядом</h3>{head}<ul class=rows>{rows}</ul>
<div class=actions>{post_button("/wifi/rescan", "Обновить список сетей")}</div>
<details class=more><summary>Скрытая сеть (нет в списке)</summary>
<form method=post action=/wifi/connect class=stack><input type=hidden name=hidden value=1>
<label class=f>Имя сети (SSID)<input name=ssid required maxlength=32></label>
<label class=f>Пароль<input type=password name=password autocomplete=off data-reveal></label>
<div class=actions><button class=pri>Подключить</button></div></form></details>
<details class=more><summary>Сохранённые сети · {len(s.saved)}</summary>
<ul class=rows>{forget or "<li class=mut>Сохранённых сетей нет.</li>"}</ul></details>"""


def ap_settings(s):
    """Своя сеть Wi-Fi Pi: имя, пароль, диапазон и режим Wi-Fi (для опытных)."""
    st = s.settings
    bands = "".join(f'<option value={k}{" selected" if st["ap_band"] == k else ""}>{t}</option>'
                    for k, t in (("bg", "2,4 ГГц — дальше и совместимее"), ("a", "5 ГГц — быстрее")))
    modes = "".join(f'<option value={k}{" selected" if st["wifi_mode"] == k else ""}>{esc(t)}</option>'
                    for k, t in WIFI_MODES.items())
    return f"""<details class=more><summary>Сеть Wi-Fi Pi: имя, пароль, диапазон</summary>
<form method=post action=/settings class=stack>
<label class=f>Имя сети<input name=ap_ssid value="{esc(st['ap_ssid'])}" maxlength=32 required></label>
<label class=f>Пароль<input name=ap_psk value="{esc(st['ap_psk'])}" minlength=8 maxlength=63 pattern="[ -~]{{8,63}}"
 required autocomplete=off spellcheck=false></label>
<p class=hintline>8–63 латинских букв, цифр и знаков. После сохранения устройствам нужно подключиться заново.</p>
<label class=f>Диапазон<select name=ap_band>{bands}</select></label>
<label class=f>Режим Wi-Fi<select name=wifi_mode>{modes}</select></label>
<p class=hintline>Действует, когда в звеньях «Интернет для Pi» и «Ваши устройства» выбрано «Авто». Если интернета
нет вовсе, через 90 с Pi сам включает свою сеть для настройки (эта страница: http://control.vpn).</p>
<div class=actions><button class=pri>Сохранить</button></div></form></details>"""

"""Раздел «Обновление»: версия, проверка, обновление с подтверждением, ход обновления, возврат версии."""

import time

from .. import VERSION
from ..update import upd_running, upd_text
from .layout import confirm_block, esc, note, post_button


def _progress(st):
    what = "Обновление" if st.get("kind") == "update" else "Возврат версии"
    n, of = st.get("n"), st.get("of")
    num = f"Шаг {n} из {of}: " if n and of else ""
    return (f'<div class="note is-run" id=updprog role=status aria-live=polite><span class=spin aria-hidden=true></span>'
            f'<div><b>{what} {esc(st.get("from", ""))} → {esc(st.get("to", ""))}</b>'
            f'<div class=step>{esc(num + str(st.get("step", "")))}</div>'
            "<p class=hintline>Не выключайте Pi. Интернет пропадёт примерно на минуту, эта страница — на несколько "
            'секунд, потом обновится сама. <a href="/?at=update#update">Обновить страницу</a></p></div></div>')


def render(s):
    st, c = s.update, s.checked
    head = '<section class=card id=update aria-labelledby=update-h><h2 id=update-h>Обновление</h2><!--msg:update-->'
    if upd_running(st):
        return head + _progress(st) + "</section>"
    out = ""
    last = upd_text(st)
    if last and time.time() - (st.get("finished") or st.get("started") or 0) < 3 * 86400:
        ok = st.get("state") == "ok"
        out += note("ok" if ok else "bad", esc(last[:1].upper() + last[1:]) + "."
                    + ("" if ok else " <span class=mut>Подробности: /var/log/vpnbox-update.log</span>"))
    latest = str(c.get("latest") or "")
    when = time.strftime("%d.%m в %H:%M", time.localtime(c["time"])) if c.get("time") else ""
    if s.update_available:
        notes = "".join(f'<h3>{esc(x["title"])}</h3><ul>' + "".join(f"<li>{esc(i)}</li>" for i in x["items"][:12])
                        + "</ul>" for x in c.get("notes") or [])
        out += (f"<p><b>Доступна версия {esc(latest)}</b> <span class=mut>· у вас {VERSION}</span></p>"
                + (f"<details class=more><summary>Что нового</summary>{notes}</details>" if notes else "")
                + confirm_block(
                    f"Обновить до {esc(latest)}…",
                    "<p><b>Что произойдёт</b></p><ol>"
                    "<li>Копия программ и настроек сохранится в /var/backups/vpnbox.</li>"
                    f"<li>Версия {esc(latest)} скачается с GitHub и установится. Интернет пропадёт примерно на "
                    "минуту, эта страница — на несколько секунд.</li>"
                    "<li>Подписки, серверы, путь трафика, сети Wi-Fi и пароли сохранятся.</li>"
                    f"<li>Если после установки что-то не заработает, vpn-box сам вернёт версию {VERSION}.</li></ol>"
                    "<p class=hintline>Если страница не вернётся за 5 минут, выключите и включите Pi.</p>",
                    "/update/start", "Начать обновление"))
    elif c.get("error"):
        out += note("bad", f"Не удалось проверить обновления{' ' + when if when else ''}: {esc(c['error'])}.")
    elif latest:
        out += f"<p>Установлена последняя версия — {VERSION}. <span class=mut>Проверено {when}.</span></p>"
    else:
        out += f"<p>Версия {VERSION}. <span class=mut>Обновления ещё не проверялись.</span></p>"
    auto = s.settings.get("update_check", True)
    out += ('<div class=actions>' + post_button("/update/check", "Проверить обновления")
            + post_button("/update/auto", "Не проверять автоматически" if auto else "Проверять раз в день", "link",
                          fields={"on": "0" if auto else "1"}) + "</div>"
            + "<p class=hintline>" + ("Pi сам проверяет раз в день, нет ли новой версии; ставится она только этой кнопкой."
                                     if auto else "Автоматическая проверка выключена.") + "</p>")
    if s.prev:
        t = time.strftime("%d.%m в %H:%M", time.localtime(s.prev["time"]))
        out += (f'<details class=more><summary>Вернуть версию {s.prev["version"]}</summary>'
                f"<p>Программы вернутся из копии от {t}; текущие настройки сохранятся. Интернет пропадёт на "
                "несколько секунд.</p><div class=actions>"
                + post_button("/update/rollback", f"Вернуть версию {s.prev['version']}") + "</div></details>")
    return head + out + "</section>"

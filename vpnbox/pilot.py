"""Автовыбор входа (служба vpnbox-pilot): лучший РАБОЧИЙ вход и переключение без участия человека.

Почему не хватает автовыбора самого mihomo (url-test): он проверяет каждый узел подписки отдельно.
Узел может отвечать на такую проверку и при этом не пропускать трафик к своему серверу-выходу —
тогда интернет пропадает, а автовыбор считает, что всё в порядке, и не переключается.

Служба проверяет то, чем реально идёт трафик: вход → выбранный выход (свой сервер) → сайт.
Проверки идут через скрытые группы-пробники (~probeN) и копии своих выходов, которые ходят через
пробники (~probeN|выход), — рабочий трафик они не трогают. Затем:

  * группы автовыбора (AUTO и «Авто · подписка») — это select, служба сама выбирает в них узел;
    первый пункт каждой — скрытый url-test mihomo (~fast…): он работает, пока служба не выбрала узел;
  * раз в WATCH секунд проверяется путь, которым сейчас идёт трафик; две неудачи подряд —
    сразу переключение на запасной, проверенный в последние полминуты, без новой проверки
    (новые соединения сразу идут через него, открытые через прежний вход не обрываются
    принудительно); если свежих запасных нет — запасные проверяются тут же;
  * несколько запасных держатся проверенными (раз в STANDBY_EVERY секунд);
  * раз в SCAN_EVERY секунд, после смены выхода и когда запасных мало, проверяются все узлы;
    на заметно более быстрый вход служба переходит сама (с запасом, чтобы не прыгать);
  * узел, на котором оборвалась связь, на BENCH секунд «на скамейке»;
  * если через выбранный выход не отвечает ни один вход, а сами входы работают, виноват выход:
    входы не наказываются и не перебираются впустую. Выход служба НЕ меняет никогда: трафик идёт
    только через выход, выбранный в панели; не работает он — интернета нет.
"""

import json
import re
import statistics
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .mihomo import AUTO_EXCLUDE, FAST_PREFIX, PROBE_PREFIX, PROBE_SLOTS, TEST_URL, api, probe_clone
from .system import log, write_file

WATCH = 5             # проверка рабочего пути, с
STANDBY_EVERY = 30    # проверка запасных, с: при обрыве свежепроверенный запасной берётся сразу
SCAN_EVERY = 600      # проверка всех узлов, с
STANDBYS = 3          # сколько запасных держать проверенными
BENCH = 600           # «скамейка» для узла, на котором оборвалась связь, с
TIMEOUT_MS = 5000     # одна проверка цепочки при обходе всех узлов
WATCH_TIMEOUT_MS = 2500   # проверка рабочего пути и запасных: обрыв замечается быстрее
GAIN_MS, GAIN_RATIO = 60, 0.7   # переход на более быстрый: быстрее хотя бы на 60 мс и на 30 %
EXIT_DOWN_RETRY = 120   # выход недоступен: проверять все входы не чаще, с
SAMPLES = 3           # по скольким последним проверкам судим об узле
STATUS = "/run/vpnbox-pilot.json"

_EXCLUDE = re.compile(AUTO_EXCLUDE)
_q = urllib.parse.quote


def mihomo_call(method, path, body=None):
    """API mihomo с коротким ожиданием: при недоступном выходе или входе mihomo отвечает на проверку
    задержки не за указанный в ней timeout, а много позже — ждём не дольше timeout + 1 с (без этого
    один обход всех узлов шёл десятки минут, а обрыв входа замечался на секунды позже)."""
    m = re.search(r"[?&]timeout=(\d+)", path) if "/delay?" in path else None
    return api(method, path, body, timeout=int(m.group(1)) / 1000 + 1 if m else 15)


def exit_label(exit_):
    return "выход «подписочный IP»" if exit_ in ("", "ENTRY") else f"выход «{exit_}»"


def is_driven(group):
    """Группы, в которых узел выбирает служба."""
    return group == "AUTO" or group.startswith("Авто · ")


class Node:
    __slots__ = ("bench_until", "samples", "tested")

    def __init__(self):
        self.samples = []      # последние задержки цепочки, 0 — не прошла
        self.bench_until = 0.0
        self.tested = 0.0

    def add(self, ms, now):
        self.samples = (self.samples + [ms])[-SAMPLES:]
        self.tested = now

    def score(self, now):
        """Задержка для сравнения или None, если узел сейчас брать нельзя."""
        if self.bench_until > now or not self.samples or not self.samples[-1]:
            return None
        return statistics.median([s for s in self.samples if s])


class Pilot:
    def __init__(self, call=mihomo_call, clock=time.monotonic, sleep=time.sleep, status_path=STATUS):
        self.call, self.clock, self.sleep, self.status_path = call, clock, sleep, status_path
        self.own_exits = []
        self.nodes = {}            # имя узла -> Node
        self.exit = None           # выход, для которого собраны оценки
        self.slots = threading.Semaphore(PROBE_SLOTS)
        self.free = list(range(1, PROBE_SLOTS + 1))
        self.lock = threading.Lock()
        self.next_scan = self.next_standby = 0.0
        self.exit_down = False

    # ---- состояние mihomo ---------------------------------------------------------------------------
    def groups(self):
        """{группа автовыбора: {"now": …, "all": […]}} и выход; None — mihomo не отвечает."""
        px = (self.call("GET", "/proxies") or {}).get("proxies")
        if not px:
            return None, None, None
        g = {k: v for k, v in px.items() if is_driven(k) and v.get("type") == "Selector"}
        # свои выходы, которые можно проверить через пробник (у них есть копии ~probeN|выход)
        self.own_exits = [n for n in (px.get("PROXY") or {}).get("all", []) if probe_clone(1, n) in px]
        return g, (px.get("PROXY") or {}).get("now", ""), (px.get("ENTRY") or {}).get("now", "")

    def candidates(self):
        """Узлы подписок, которые может выбрать автовыбор."""
        prov = (self.call("GET", "/providers/proxies") or {}).get("providers") or {}
        out = set()
        for p in prov.values():
            if p.get("vehicleType") == "Compatible":
                continue
            for x in p.get("proxies", []):
                if x.get("type") != "Direct" and not _EXCLUDE.search(x.get("name", "")):
                    out.add(x["name"])
        return out

    # ---- проверка цепочки ---------------------------------------------------------------------------
    def test(self, name, exit_, timeout=TIMEOUT_MS):
        """Задержка «вход name → выход exit_ → сайт», мс; 0 — не прошла."""
        self.slots.acquire()
        with self.lock:
            slot = self.free.pop()
        try:
            probe = f"{PROBE_PREFIX}{slot}"
            if self.call("PUT", "/proxies/" + _q(probe), {"name": name}) is None:
                return 0
            target = probe if exit_ in ("", "ENTRY") else probe_clone(slot, exit_)
            r = self.call("GET", f"/proxies/{_q(target)}/delay?url={_q(TEST_URL)}&timeout={timeout}")
            return int((r or {}).get("delay") or 0)
        finally:
            with self.lock:
                self.free.append(slot)
            self.slots.release()

    def probe(self, names, exit_, timeout=TIMEOUT_MS):
        """Проверить узлы параллельно (по числу пробников), ничего не записывая."""
        names = list(names)
        if not names:
            return {}
        with ThreadPoolExecutor(max_workers=PROBE_SLOTS) as ex:
            return dict(zip(names, ex.map(lambda n: self.test(n, exit_, timeout), names)))

    def measure(self, names, exit_, timeout=TIMEOUT_MS):
        """Проверить узлы и записать результат в оценки для выхода exit_."""
        res = self.probe(names, exit_, timeout)
        now = self.clock()
        for n, ms in res.items():
            self.nodes.setdefault(n, Node()).add(ms, now)
        return res

    # ---- выбор ----------------------------------------------------------------------------------------
    def ranked(self, members, skip=()):
        now = self.clock()
        sc = [(self.nodes[n].score(now), n) for n in members if n in self.nodes and n not in skip]
        return [n for s, n in sorted(x for x in sc if x[0] is not None)]

    def put(self, group, name, why):
        if self.call("PUT", "/proxies/" + _q(group), {"name": name}) is not None:
            s = self.nodes.get(name)
            ms = f", {s.score(self.clock()):.0f} мс" if s and s.score(self.clock()) else ""
            log(f"{group}: {why} → {name}{ms}")
            return True
        return False

    def choose(self, groups, cand):
        """После проверки всех узлов: в каждой группе — лучший, если текущий хуже заметно или не работает."""
        now = self.clock()
        for g, info in groups.items():
            members = [m for m in info.get("all", []) if m in cand]
            best = self.ranked(members)
            if not best:
                continue
            cur = info.get("now", "")
            cs = self.nodes[cur].score(now) if cur in self.nodes else None
            bs = self.nodes[best[0]].score(now)
            if cur == best[0]:
                continue
            if cs is None:
                self.put(g, best[0], "текущий вход не работает" if cur in self.nodes else "выбран лучший рабочий вход")
            elif (bs <= cs * GAIN_RATIO and cs - bs >= GAIN_MS
                  and min(len(self.nodes[cur].samples), len(self.nodes[best[0]].samples)) >= 2):
                # ради скорости — только по нескольким замерам: один удачный замер — не повод
                self.put(g, best[0], f"найден заметно быстрее (было {cs:.0f} мс)")

    def scan(self, groups, exit_):
        cand = self.candidates()
        if not cand:
            return
        t0 = self.clock()
        self.next_scan = t0 + SCAN_EVERY
        res = self.measure(sorted(cand), exit_)
        ok = sum(1 for v in res.values() if v)
        log(f"проверка всех входов через {exit_label(exit_)}: работают {ok} из {len(res)} "
            f"за {self.clock() - t0:.0f} с")
        if not ok:
            self.next_scan = self.clock() + EXIT_DOWN_RETRY   # не перебирать все входы каждые 15 с
            self.exit_failed(exit_, sorted(cand)[:6])
            return
        self.set_exit_ok()
        self.choose(groups, cand)

    def suspect_exit(self, exit_):
        if not self.exit_down:
            log(f"через {exit_label(exit_)} не работает ни один вход — похоже, недоступен сам выход "
                "или у Pi нет интернета; входы не меняю")
        self.exit_down = True

    def exit_failed(self, exit_, entries):
        """Через выход не прошёл ни один из входов entries: проверить сами входы, чтобы в журнале было
        ясно, кто виноват. Выход не меняется — трафик идёт только через выбранный."""
        if exit_ in self.own_exits and any(self.probe(entries, "ENTRY", WATCH_TIMEOUT_MS).values()):
            if not self.exit_down:
                log(f"{exit_label(exit_)} не отвечает, входы работают — интернета нет, пока выход не заработает "
                    "(выход служба не меняет)")
            self.exit_down = True
            return
        self.suspect_exit(exit_)

    def set_exit_ok(self):
        if self.exit_down:
            log("выход снова отвечает")
        self.exit_down = False

    def real_path(self):
        """Путь, которым реально идёт трафик (PROXY → … → выбранный вход): mihomo проверяет его теми же
        объектами, что и трафик клиентов. Копии выходов на пробниках открывают свежие соединения и
        не замечают сбоя, который «застрял» в рабочих (так было после переподключения Wi-Fi)."""
        r = self.call("GET", f"/proxies/PROXY/delay?url={_q(TEST_URL)}&timeout={WATCH_TIMEOUT_MS}")
        return int((r or {}).get("delay") or 0)

    def watch(self, groups, exit_, entry):
        """Рабочий путь: две неудачи подряд — переключение на запасной, проверенный тут же."""
        info = groups.get(entry)
        if not info:
            return
        cur = info.get("now", "")
        if not cur or cur.startswith(FAST_PREFIX):
            return
        if self.real_path() or self.real_path():     # повтор сразу: одна потерянная проверка — не повод
            self.set_exit_ok()
            return
        if self.exit_down and self.clock() < self.next_scan:
            return                                   # выход недоступен — ждать проверки всех входов
        cand = self.candidates()
        members = [m for m in info.get("all", []) if m in cand]
        standbys = self.ranked(members, skip={cur})[:STANDBYS]
        # горячая замена: запасной, проверенный совсем недавно, — сразу, без новой проверки
        fresh = self.clock() - (STANDBY_EVERY + 2 * WATCH)
        hot = next((n for n in standbys if self.nodes[n].tested >= fresh), None)
        if hot and self.put(entry, hot, "связь через вход оборвалась, переключение на проверенный запасной"):
            if self.real_path():
                self.nodes.setdefault(cur, Node()).bench_until = self.clock() + BENCH
                self.set_exit_ok()
                self.replace_elsewhere(groups, entry, cur)
                return
            # через запасной тоже не идёт — скорее всего, дело не во входе: вернуть прежний и разобраться
            self.call("PUT", "/proxies/" + _q(entry), {"name": cur})
            log("через запасной трафик тоже не идёт — вернул прежний вход, проверяю входы и выход")
        via = self.measure([cur] + standbys, exit_, WATCH_TIMEOUT_MS)
        why = ("трафик через вход не идёт, хотя цепочка через него проверку проходит, — переключение на запасной"
               if via[cur] else "связь через вход оборвалась, переключение на запасной")
        for n in standbys:
            if via[n]:
                self.nodes[cur].bench_until = self.clock() + BENCH
                self.put(entry, n, why)
                ok = self.real_path()
                log("после переключения трафик идёт" if ok else "после переключения трафик пока не идёт")
                if ok:
                    self.set_exit_ok()
                self.replace_elsewhere(groups, entry, cur)
                return
        if not via[cur] and exit_ in self.own_exits:
            # ни вход, ни запасные не проходят к выходу: если сами входы работают — виноват выход
            self.exit_failed(exit_, [cur] + standbys)
            if self.exit_down:
                self.next_scan = min(self.next_scan, self.clock() + EXIT_DOWN_RETRY)
                return
        # проверить все входы (если не работает ни один — виноват выход)
        log(f"{entry}: вход не отвечает, запасные тоже — проверяю все входы")
        self.scan(groups, exit_)

    def replace_elsewhere(self, groups, entry, cur):
        """Тот же узел выбран в других группах автовыбора — заменить и там (проверкой всех входов)."""
        if any(g != entry and gi.get("now") == cur for g, gi in groups.items()):
            self.next_scan = 0

    def standby(self, groups, exit_):
        """Держать проверенными лучшие запасные каждой группы."""
        cand = self.candidates()
        keep = set()
        for info in groups.values():
            members = [m for m in info.get("all", []) if m in cand]
            keep.update(self.ranked(members, skip={info.get("now")})[:STANDBYS])
        self.measure(sorted(keep), exit_, WATCH_TIMEOUT_MS)
        if len(keep) < 2:
            self.next_scan = 0

    # ---- цикл ------------------------------------------------------------------------------------------
    def step(self):
        groups, exit_, entry = self.groups()
        if groups is None:
            return False
        if not groups:
            return True
        now = self.clock()
        if exit_ != self.exit:
            if self.exit is not None:
                log(f"{exit_label(exit_)} выбран — заново проверяю входы")
            self.exit, self.nodes, self.next_scan, self.exit_down = exit_, {}, 0, False
        if now >= self.next_scan:
            self.next_standby = now + STANDBY_EVERY
            self.scan(groups, exit_)
        else:
            if is_driven(entry):
                self.watch(groups, exit_, entry)
            if self.clock() >= self.next_standby:
                self.next_standby = self.clock() + STANDBY_EVERY
                self.standby(groups, exit_)
        self.save_status(exit_)
        return True

    def save_status(self, exit_):
        """Состояние для диагностики (/run/vpnbox-pilot.json): что выбрано, запасные, сколько входов работает."""
        groups, _, _ = self.groups()
        now = self.clock()
        st = {"exit": exit_, "exit_down": self.exit_down, "time": int(time.time()),
              "working": sum(1 for n in self.nodes.values() if n.score(now) is not None),
              "tested": len(self.nodes),
              "groups": {g: {"now": i.get("now", ""),
                             "standby": self.ranked(i.get("all", []), skip={i.get("now")})[:STANDBYS]}
                         for g, i in (groups or {}).items()}}
        try:
            write_file(self.status_path, json.dumps(st, ensure_ascii=False))
        except OSError:
            pass

    def release(self):
        """Служба останавливается: вернуть группам автовыбор mihomo (~fast…), чтобы без службы вход
        не остался закреплённым на узле, который потом может перестать работать."""
        groups, _, _ = self.groups()
        for g, info in (groups or {}).items():
            first = (info.get("all") or [""])[0]
            if first.startswith(FAST_PREFIX) and info.get("now") != first:
                self.call("PUT", "/proxies/" + _q(g), {"name": first})
        log("автовыбор входа остановлен: до запуска службы вход выбирает mihomo")

    def run(self):
        log("автовыбор входа запущен: проверяю цепочку вход → выход")
        while True:
            try:
                if not self.step():
                    self.sleep(5)
                    continue
            except Exception as e:  # noqa: BLE001 — служба не должна падать из-за одной ошибки
                log(f"ошибка: {e}")
            self.sleep(WATCH)


def pilot(release=False):
    """release=True — после остановки службы (ExecStopPost, в том числе после падения): вернуть
    группам автовыбор mihomo, чтобы вход не остался закреплённым без присмотра."""
    p = Pilot()
    if release:
        p.release()
    else:
        p.run()

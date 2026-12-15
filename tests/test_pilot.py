"""Служба автовыбора входа: проверка цепочки вход → выход, переключение на запасной, виноватый выход."""
import unittest
import urllib.parse

from vpnbox import pilot
from vpnbox.mihomo import FAST_PREFIX, PROBE_PREFIX


class FakeMihomo:
    """API mihomo без mihomo. chain: узел -> мс цепочки через основной выход (0 — не проходит);
    сам узел (без выхода) отвечает всегда, другие свои выходы работают, пока они в exits_up."""

    def __init__(self, chain, exit_="Мой VPS", entry="AUTO", others=()):
        self.chain = dict(chain)
        self.exit_ok = True                      # основной выход жив
        self.primary = exit_
        self.exits_up = set(others)              # другие свои выходы, которые работают
        self.stuck = set()                       # узлы, через которые «застрял» рабочий путь
        self.alone = {n: 50 for n in chain}      # сам узел, без своего выхода
        names = list(chain)
        self.sel = {"AUTO": FAST_PREFIX, "Авто · Тест": f"{FAST_PREFIX} · s1", "PROXY": exit_, "ENTRY": entry}
        self.all = {"AUTO": [FAST_PREFIX] + names, "Авто · Тест": [f"{FAST_PREFIX} · s1"] + names,
                    "PROXY": ["ENTRY", exit_] + list(others)}
        self.puts = []

    def ms(self, node, exit_):
        if exit_ in ("", "ENTRY"):
            return self.alone.get(node, 0)
        if exit_ == self.primary:
            return self.chain.get(node, 0) if self.exit_ok else 0
        return 120 if exit_ in self.exits_up else 0

    def __call__(self, method, path, body=None):
        path = urllib.parse.unquote(path)
        if path == "/proxies":
            px = {g: {"type": "Selector", "now": self.sel[g], "all": self.all.get(g, [])} for g in self.sel}
            for k in range(1, 4):
                for e in self.all["PROXY"][1:]:
                    px[f"{PROBE_PREFIX}{k}|{e}"] = {"type": "Vless"}
            return {"proxies": px}
        if path == "/providers/proxies":
            return {"providers": {"s1": {"vehicleType": "HTTP",
                                         "proxies": [{"name": n, "type": "Vless"} for n in self.chain]}}}
        if path == "/connections":
            return {}
        name = path[len("/proxies/"):]
        if method == "PUT":
            self.sel[name] = body["name"]
            if not name.startswith(PROBE_PREFIX):
                self.puts.append((name, body["name"]))
            return {}
        if name.startswith("PROXY/delay?"):
            node = self.sel[self.sel["ENTRY"]]
            ms = 0 if node in self.stuck else self.ms(node, self.sel["PROXY"])
            return {"delay": ms} if ms else None
        if "/delay?" in name:
            target = name.split("/delay?")[0]
            slot, _, exit_ = target.partition("|")
            ms = self.ms(self.sel.get(slot), exit_)
            return {"delay": ms} if ms else None
        return None


def make(fake):
    t = [1000.0]
    p = pilot.Pilot(call=fake, clock=lambda: t[0], sleep=lambda s: None, status_path="/dev/null")
    p.save_status = lambda exit_: None
    return p, t


class Pilot(unittest.TestCase):
    def test_picks_best_working_chain_not_fastest_alone(self):
        # «Быстрый» узел (как Hysteria2 в инциденте) не пропускает цепочку к выходу — его брать нельзя
        fake = FakeMihomo({"[Тест] Быстрый": 0, "[Тест] Средний": 150, "[Тест] Медленный": 400})
        p, _ = make(fake)
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] Средний")
        self.assertEqual(fake.sel["Авто · Тест"], "[Тест] Средний")

    def test_failover_to_standby_after_two_failures(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180, "[Тест] C": 250})
        p, t = make(fake)
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")
        fake.chain["[Тест] A"] = 0            # вход отвалился
        t[0] += pilot.WATCH
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")
        self.assertGreater(p.nodes["[Тест] A"].bench_until, t[0])   # на скамейке
        fake.chain["[Тест] A"] = 50           # ожил и стал быстрее, но скамейка ещё не кончилась
        t[0] = p.next_scan
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")
        t[0] += pilot.BENCH                   # скамейка кончилась — снова лучший
        t[0] = max(t[0], p.next_scan)
        for _ in range(pilot.SAMPLES):
            p.step()
            t[0] = p.next_scan
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")

    def test_hot_switch_uses_fresh_standby_without_retesting(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        probes = {"n": 0}
        real = fake.__call__

        def count(method, path, body=None):
            if "~probe" in urllib.parse.unquote(path) and "/delay?" in path:
                probes["n"] += 1
            return real(method, path, body)
        p.call = count
        fake.chain["[Тест] A"] = 0
        t[0] += pilot.WATCH
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")
        self.assertEqual(probes["n"], 0)          # переключение без новых проверок — мгновенно

    def test_one_lost_check_is_not_a_switch(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        calls = {"n": 0}
        real = fake.__call__

        def flaky(method, path, body=None):
            if "PROXY/delay?" in path and calls["n"] == 0:
                calls["n"] += 1
                return None
            return real(method, path, body)
        p.call = flaky
        t[0] += pilot.WATCH
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")

    def test_stuck_real_path_switches_even_if_probe_passes(self):
        # инцидент: сам вход и свежая цепочка через него проверку проходят, а рабочий путь — нет
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        fake.stuck.add("[Тест] A")
        t[0] += pilot.WATCH
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")

    def test_dead_exit_backs_off_full_scans(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        fake.exit_ok = False
        t[0] += pilot.WATCH
        p.step()
        self.assertTrue(p.exit_down)
        tests = {"n": 0}
        real = fake.__call__

        def count(method, path, body=None):
            if "~probe" in urllib.parse.unquote(path) and "/delay?" in path:
                tests["n"] += 1
            return real(method, path, body)
        p.call = count
        for _ in range(3):
            t[0] += pilot.WATCH
            p.step()
        self.assertEqual(tests["n"], 0)        # только проверка рабочего пути, без перебора входов

    def test_hysteresis_no_flapping_on_small_gain(self):
        fake = FakeMihomo({"[Тест] A": 200, "[Тест] B": 260})
        p, t = make(fake)
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")
        fake.chain.update({"[Тест] A": 200, "[Тест] B": 170})   # чуть быстрее — не повод
        t[0] += pilot.SCAN_EVERY
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")
        fake.chain.update({"[Тест] B": 60})                        # заметно быстрее — переходим
        for _ in range(pilot.SAMPLES):
            t[0] += pilot.SCAN_EVERY
            p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")

    def test_dead_exit_does_not_bench_entries(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        fake.exit_ok = False
        t[0] += pilot.WATCH
        p.step()
        self.assertTrue(p.exit_down)
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")             # вход не меняли
        self.assertTrue(all(n.bench_until <= t[0] for n in p.nodes.values()))
        fake.exit_ok = True
        t[0] += pilot.SCAN_EVERY
        p.step()
        self.assertFalse(p.exit_down)
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")

    def test_exit_change_rescans(self):
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180})
        p, t = make(fake)
        p.step()
        fake.sel["PROXY"] = "ENTRY"
        fake.alone["[Тест] A"] = 0
        t[0] += pilot.WATCH
        p.step()
        self.assertEqual(p.exit, "ENTRY")
        self.assertEqual(fake.sel["AUTO"], "[Тест] B")

    def test_excluded_and_direct_nodes_never_picked(self):
        fake = FakeMihomo({"[Тест] 🇰🇿 Казахстан": 20, "[Тест] A": 150})
        p, _ = make(fake)
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")

    def test_stop_hands_groups_back_to_mihomo(self):
        fake = FakeMihomo({"[Тест] A": 100})
        p, _ = make(fake)
        p.step()
        self.assertEqual(fake.sel["AUTO"], "[Тест] A")
        p.release()
        self.assertEqual(fake.sel["AUTO"], FAST_PREFIX)
        self.assertEqual(fake.sel["Авто · Тест"], f"{FAST_PREFIX} · s1")

    def test_dead_exit_is_never_replaced(self):
        # трафик идёт только через выбранный выход: другой свой сервер не подставляется
        fake = FakeMihomo({"[Тест] A": 100, "[Тест] B": 180}, others=["Другой"])
        p, t = make(fake)
        p.step()
        fake.exit_ok = False
        for _ in range(10):
            t[0] += pilot.WATCH
            p.step()
        self.assertEqual(fake.sel["PROXY"], "Мой VPS")
        self.assertTrue(p.exit_down)
        self.assertNotIn("PROXY", [g for g, _ in fake.puts])

    def test_api_wait_follows_check_timeout(self):
        from unittest import mock
        with mock.patch("vpnbox.pilot.api") as a:
            pilot.mihomo_call("GET", "/proxies/PROXY/delay?url=x&timeout=2500")
            self.assertEqual(a.call_args.kwargs["timeout"], 3.5)
            pilot.mihomo_call("GET", "/proxies")
            self.assertEqual(a.call_args.kwargs["timeout"], 15)

    def test_mihomo_down_is_harmless(self):
        p, _ = make(lambda *a, **k: None)
        self.assertFalse(p.step())


if __name__ == "__main__":
    unittest.main()

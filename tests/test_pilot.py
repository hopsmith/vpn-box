"""Служба автовыбора входа: проверка цепочки вход → выход, переключение на запасной, виноватый выход."""
import unittest
import urllib.parse

from vpnbox import pilot
from vpnbox.mihomo import FAST_PREFIX, PROBE_PREFIX


class FakeMihomo:
    """API mihomo без mihomo: узел -> задержка цепочки через свой выход (0 — цепочка не проходит)."""

    def __init__(self, chain, exit_="Мой VPS", entry="AUTO"):
        self.chain = dict(chain)                 # имя узла -> мс через выход
        self.exit_ok = True
        self.stuck = set()                       # узлы, через которые «застрял» рабочий путь (пробники проходят)
        self.exit, self.entry = exit_, entry
        names = list(chain)
        self.sel = {"AUTO": FAST_PREFIX, "Авто · Тест": f"{FAST_PREFIX} · s1", "PROXY": exit_, "ENTRY": entry}
        self.all = {"AUTO": [FAST_PREFIX] + names, "Авто · Тест": [f"{FAST_PREFIX} · s1"] + names}
        self.puts = []

    def __call__(self, method, path, body=None):
        path = urllib.parse.unquote(path)
        if path == "/proxies":
            px = {g: {"type": "Selector", "now": self.sel[g], "all": self.all.get(g, [])} for g in self.sel}
            return {"proxies": px}
        if path == "/providers/proxies":
            return {"providers": {"s1": {"vehicleType": "HTTP",
                                         "proxies": [{"name": n, "type": "Vless"} for n in self.chain]}}}
        name = path[len("/proxies/"):]
        if method == "PUT":
            self.sel[name] = body["name"]
            if not name.startswith(PROBE_PREFIX):
                self.puts.append((name, body["name"]))
            return {}
        if name.startswith("PROXY/delay?"):
            node = self.sel[self.sel["ENTRY"]]
            ms = self.chain.get(node, 0) if self.exit_ok and node not in self.stuck else 0
            return {"delay": ms} if ms else None
        if "/delay?" in name:
            target = name.split("/delay?")[0]
            slot = target.split("|")[0]
            node = self.sel.get(slot)
            ms = self.chain.get(node, 0) if self.exit_ok else 0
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
        fake.chain["[Тест] A"] = 0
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

    def test_mihomo_down_is_harmless(self):
        p, _ = make(lambda *a, **k: None)
        self.assertFalse(p.step())


if __name__ == "__main__":
    unittest.main()

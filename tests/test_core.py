"""Конфиг mihomo, стратегии «Без VPN», версии и заметки к обновлению."""
import re
import unittest
from unittest import mock

from tests.fakes import SERVERS, SETTINGS, SUBS
from vpnbox import VERSION
from vpnbox.dpi import DPI_NAME
from vpnbox.dpi_strategies import DPI_ENGINES, DPI_PRESETS, dpi_bad_args
from vpnbox.mihomo import AUTO_EXCLUDE, FAST_PREFIX, PROBE_PREFIX, PROBE_SLOTS, RU_SERVERS, build_config, probe_clone
from vpnbox.update import upd_notes, ver_tuple


def config(settings=None, servers=None, uid=None):
    with mock.patch("vpnbox.mihomo.load_settings", return_value=dict(SETTINGS, **(settings or {}))), \
            mock.patch("vpnbox.mihomo.load_servers", return_value=list(SERVERS if servers is None else servers)), \
            mock.patch("vpnbox.mihomo.secret", return_value="test-secret"), \
            mock.patch("vpnbox.mihomo.dpi_uid", return_value=uid):
        return build_config(SUBS)


class MihomoConfig(unittest.TestCase):
    def groups(self, cfg):
        return {g["name"]: g for g in cfg["proxy-groups"]}

    def test_entry_and_exit_groups(self):
        g = self.groups(config())
        self.assertIn("AUTO", g["ENTRY"]["proxies"])
        self.assertIn("Авто · Тест", g)
        self.assertEqual(g["PROXY"]["proxies"][0], "ENTRY")          # по умолчанию выход — там же, где вход
        self.assertIn("Мой VPS", g["PROXY"]["proxies"])

    def test_empty_groups_block_instead_of_leaking(self):
        for name, grp in self.groups(config(servers=[])).items():
            self.assertEqual(grp.get("empty-fallback"), "REJECT", name)

    def test_auto_groups_driven_by_pilot_with_native_fallback(self):
        g = self.groups(config())
        for name, fast in (("AUTO", FAST_PREFIX), ("Авто · Тест", f"{FAST_PREFIX} · s1")):
            self.assertEqual(g[name]["type"], "select")
            self.assertEqual(g[name]["proxies"], [fast])           # пока служба не выбрала — url-test mihomo
            self.assertEqual(g[name]["exclude-filter"], AUTO_EXCLUDE)
            self.assertEqual((g[fast]["type"], g[fast]["hidden"]), ("url-test", True))
            self.assertEqual(g[fast]["exclude-filter"], AUTO_EXCLUDE)

    def test_probes_test_chains_without_touching_traffic(self):
        cfg = config()
        g = self.groups(cfg)
        px = {p["name"]: p for p in cfg["proxies"]}
        for k in range(1, PROBE_SLOTS + 1):
            probe = g[f"{PROBE_PREFIX}{k}"]
            self.assertTrue(probe["hidden"])
            self.assertEqual(probe["exclude-type"], "Direct")    # пробник не уводит на прямой путь
            clone = px[probe_clone(k, "Мой VPS")]
            self.assertEqual(clone["dialer-proxy"], f"{PROBE_PREFIX}{k}")
            self.assertEqual(clone["server"], px["Мой VPS"]["server"])
        visible = set(g["PROXY"]["proxies"]) | set(g["ENTRY"]["proxies"])
        self.assertFalse([n for n in visible if n.startswith("~")])
        self.assertEqual(px["Мой VPS"]["dialer-proxy"], "ENTRY")

    def test_subscription_downloads_go_direct(self):
        prov = config()["proxy-providers"]["s1"]
        self.assertEqual((prov["proxy"], prov["url"]), ("DIRECT", SUBS[0]["url"]))

    def test_dpi_entry_only_in_dpi_mode(self):
        names = lambda cfg: [p["name"] for p in cfg.get("proxies", [])]   # noqa: E731
        self.assertNotIn(DPI_NAME, names(config()))
        self.assertIn(DPI_NAME, names(config({"entry_dpi": True}, uid=999)))

    def test_vless_grpc_exit_goes_through_entry(self):
        grpc = {"id": "x2", "name": "Мой gRPC", "type": "vless-grpc", "server": "203.0.113.20", "port": 20445,
                "uuid": "00000000-0000-4000-8000-000000000000", "encryption": "mlkem768x25519plus.native.0rtt.KEY",
                "service_name": "svc"}
        cfg = config(servers=[grpc])
        p = next(x for x in cfg["proxies"] if x["name"] == "Мой gRPC")
        self.assertEqual((p["type"], p["network"], p["tls"], p["encryption"], p["grpc-opts"], p["dialer-proxy"]),
                         ("vless", "grpc", False, "mlkem768x25519plus.native.0rtt.KEY", {"grpc-service-name": "svc"},
                          "ENTRY"))
        self.assertIn("Мой gRPC", self.groups(cfg)["PROXY"]["proxies"])


class RussianServers(unittest.TestCase):
    """Серверы в России не используются: проверка выражения, которое mihomo применяет к названиям узлов."""
    # названия придуманы: так подписки обычно называют узлы (флаг, страна, город, код, цепочка «вход → выход»)
    RUSSIAN = ["🇷🇺Россия", "Russia 🇷🇺→ [🏛 Сервисы]", "🇷🇺 Москва", "RU-1", "ru 2", "Moscow #3", "[Тест] Russia",
               "Санкт-Петербург", "St. Petersburg", "СПб-2", "Сервер в России", "Госуслуги", "🇷🇺→🇩🇪 Германия 2",
               "MSK fast", "Екатеринбург", "Novosibirsk", "РФ"]
    OTHER = ["🇧🇪Бельгия", "Auto 🇪🇺→ [🚀 Быстрый]", "🇬🇧⚡Лондон-7 PLUS", "🇳🇱 Нидерланды", "Belarus",
             "Беларусь", "Белоруссия", "Peru", "Truro", "Brussels", "🇰🇿 Казахстан", "Белые списки 1", "Германия RUN"]

    def test_names(self):
        for name in self.RUSSIAN:
            self.assertTrue(re.search(RU_SERVERS, name), name)
        for name in self.OTHER:
            self.assertFalse(re.search(RU_SERVERS, name), name)

    def test_every_subscription_is_filtered(self):
        for prov in config()["proxy-providers"].values():
            self.assertEqual(prov["exclude-filter"], RU_SERVERS)

    def test_whitelist_and_kazakhstan_only_kept_out_of_auto(self):
        self.assertTrue(re.search(AUTO_EXCLUDE, "🇰🇿 Казахстан") and re.search(AUTO_EXCLUDE, "Белые списки 1"))
        g = {x["name"]: x for x in config()["proxy-groups"]}
        self.assertEqual(g["AUTO"]["exclude-filter"], AUTO_EXCLUDE)
        self.assertNotIn("exclude-filter", g["ENTRY"])   # вручную выбрать их можно


class DpiStrategies(unittest.TestCase):
    def test_presets_pass_own_validator(self):
        # функции zapret2 на Pi берутся из его lua-файлов; здесь — те, что упомянуты в наборах
        used = {t.split("=", 1)[1].split(":")[0] for _, a in DPI_PRESETS["zapret2"] for t in a.split()
                if t.startswith("--lua-desync=")}
        with mock.patch("vpnbox.dpi_strategies.dpi_z2_funcs", return_value=used):
            for eng in DPI_ENGINES:
                self.assertTrue(DPI_PRESETS[eng])
                for label, args in DPI_PRESETS[eng]:
                    self.assertEqual(dpi_bad_args(eng, args), "", f"{eng}: {label}")

    def test_rejects_dangerous_args(self):
        self.assertTrue(dpi_bad_args("byedpi", "--ip 0.0.0.0"))           # адрес и порт задаёт панель
        self.assertTrue(dpi_bad_args("byedpi", "-s1 /etc/passwd"))         # пути к файлам нельзя
        self.assertTrue(dpi_bad_args("zapret2", "--lua-init=os.execute"))   # своего Lua-кода нельзя
        self.assertTrue(dpi_bad_args("byedpi", ""))


class Versions(unittest.TestCase):
    def test_ver_tuple(self):
        self.assertEqual(ver_tuple("v1.2.10"), (1, 2, 10))
        self.assertGreater(ver_tuple("1.10.0"), ver_tuple("1.9.9"))
        self.assertIsNone(ver_tuple("1.2"))
        self.assertIsNone(ver_tuple("v1.2.0-rc1"))

    def test_notes_only_newer_than_installed(self):
        major, minor, patch = ver_tuple(VERSION)
        newer, older = f"{major}.{minor}.{patch + 1}", VERSION
        text = (f"# Изменения\n\n## v{newer} — 2030-01-01\n- новое\n  продолжение\n- ещё\n\nАбзац\nв две строки.\n\n"
                f"## v{older} — 2026-12-03\n- старое\n")
        self.assertEqual(upd_notes(text), [{"title": f"{newer} — 2030-01-01",
                                            "items": ["новое продолжение", "ещё", "Абзац в две строки."]}])


if __name__ == "__main__":
    unittest.main()

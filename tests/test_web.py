"""Панель: звенья пути и их состояния, сборка страницы, защита, проверка выбора подключения."""
import re
import unittest
from unittest import mock

from tests.fakes import SETTINGS, snapshot
from vpnbox.dpi import DPI_NAME
from vpnbox.web import actions, pages
from vpnbox.web.model import NODES, chain, summary
from vpnbox.web.server import host_ok

EXIT = {"text": "🇳🇱 Нидерланды", "ip": "198.51.100.7"}


def build(s, **kw):
    with mock.patch("vpnbox.web.model.exit_info", return_value=EXIT):
        n = chain(s)
        return n, summary(s, n)


def page(s, flash=None, open_key=""):
    with mock.patch("vpnbox.web.pages.Snapshot", return_value=s), \
            mock.patch("vpnbox.web.model.exit_info", return_value=EXIT), \
            mock.patch("vpnbox.web.view_dpi.dpi_domains", return_value=["youtube.com"]), \
            mock.patch("vpnbox.web.view_dpi.dpi_strategy", return_value="-s1"):
        return pages.render(s.client, flash, open_key)


class Chain(unittest.TestCase):
    def test_all_working(self):
        n, (state, title, _, action) = build(snapshot())
        self.assertEqual([n[k]["state"] for k in NODES], ["ok"] * 6)
        self.assertEqual((state, action), ("ok", None))
        self.assertIn("Нидерланды", n["sites"]["value"])

    def test_no_uplink_is_the_break(self):
        n, (state, title, _, action) = build(snapshot(uplinks=[]))
        self.assertEqual((n["uplink"]["state"], n["sites"]["state"], state), ("bad", "off", "bad"))
        self.assertEqual(action[1], "#n-uplink")

    def test_dead_entry_blocks_internet(self):
        dead = [{"name": "[Тест] A", "alive": False, "history": [{"delay": 0}]}]
        n, (state, title, _, action) = build(snapshot(nodes={"s1": dead}, auto={"now": "[Тест] A"}))
        self.assertEqual((n["entry"]["state"], state), ("bad", "bad"))
        self.assertIn("заблокирован", title)

    def test_dpi_mode_is_a_warning(self):
        n, (state, *_) = build(snapshot(dpi_on=True, dpi_running=True, in_dpi=True, entry_now=DPI_NAME))
        self.assertEqual((n["entry"]["state"], n["sites"]["state"], state), ("warn", "warn", "warn"))

    def test_vpn_stopped(self):
        n, (state, _, _, action) = build(snapshot(mihomo_on=False))
        self.assertEqual((n["entry"]["state"], action), ("bad", ("Перезапустить VPN", "POST /restart")))


class Page(unittest.TestCase):
    def test_renders_all_sections(self):
        html = page(snapshot())
        for anchor in ("id=path", "id=servers", "id=dpi", "id=update", "id=n-entry", "id=pathf"):
            self.assertIn(anchor, html)
        self.assertIn("<p class=mut>vpn-box ", html)   # по этой строке версию проверяют тесты установки

    def test_no_inline_scripts_or_styles(self):
        # Content-Security-Policy запрещает встроенные скрипты и стили — их в разметке быть не должно
        html = page(snapshot())
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")
        self.assertNotRegex(html, r"\sstyle=")
        self.assertNotRegex(html, r"\son[a-z]+=")

    def test_every_path_radio_belongs_to_the_draft(self):
        html = page(snapshot())
        for name in ("entry", "exit", "net_in", "net_out"):
            radios = re.findall(rf"<input type=radio name={name} [^>]*>", html)
            self.assertTrue(radios, name)
            self.assertTrue(all("form=pathf" in r for r in radios), name)
            self.assertEqual(sum(" checked" in r for r in radios), 1, name)

    def test_flash_shown_where_it_happened(self):
        html = page(snapshot(), actions.ok("Готово: вход.", "entry"))
        self.assertIn("Готово: вход.", html)
        self.assertLess(html.index("id=n-entry"), html.index("Готово: вход."))
        self.assertRegex(html, r"id=n-entry[^>]*><div class=conn>.*?<details name=node open>")
        self.assertEqual(html.count("id=flash"), 1)   # на него переходит фокус

    def test_flash_for_section_goes_into_section(self):
        html = page(snapshot(), actions.ok("Проверено.", "update"))
        self.assertLess(html.index("id=update"), html.index("Проверено."))

    def test_user_text_is_escaped(self):
        s = snapshot(subs=[{"id": "s1", "name": "<b>x</b>", "url": "https://e.invalid/a"}])
        html = page(s)
        self.assertNotIn("<b>x</b>", html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)


class Security(unittest.TestCase):
    def test_host_names(self):
        for ok in ("control.vpn", "control", "10.255.255.1", "192.168.240.1:80", "CONTROL.VPN."):
            self.assertTrue(host_ok(ok), ok)
        for bad in ("evil.example.com", "control.vpn.evil.com", "", "localhost"):
            self.assertFalse(host_ok(bad), bad)


class Route(unittest.TestCase):
    def test_vpn_not_answering(self):
        with mock.patch("vpnbox.web.actions.api", return_value=None), \
                mock.patch("vpnbox.web.actions.dpi_on", return_value=False):
            r = actions.act_path({"entry": "AUTO", "exit": "ENTRY"}, "eth")
        self.assertEqual(r.state, "bad")
        self.assertIn("VPN не отвечает", r.text)

    def test_unknown_choice(self):
        state = {"/proxies/ENTRY": {"now": "AUTO", "all": ["AUTO"]}, "/proxies/PROXY": {"now": "ENTRY", "all": ["ENTRY"]}}
        with mock.patch("vpnbox.web.actions.api", side_effect=lambda m, p, *a: state.get(p) if m == "GET" else None), \
                mock.patch("vpnbox.web.actions.dpi_on", return_value=False):
            r = actions.act_path({"entry": "Удалённый сервер", "exit": "ENTRY"}, "eth")
        self.assertIn("такого варианта уже нет", r.text)


class Transport(unittest.TestCase):
    def run_choice(self, ni, no, client="eth", wired=1):
        saved = {}
        with mock.patch("vpnbox.web.actions.load_settings", return_value=dict(SETTINGS)), \
                mock.patch("vpnbox.web.actions.save_settings", side_effect=saved.update), \
                mock.patch("vpnbox.web.actions.wired_ports", return_value=["eth0"] * wired):
            return actions.apply_transport(ni, no, client), saved

    def test_one_wifi_cannot_do_both(self):
        (text, err), saved = self.run_choice("wifi", "wifi")
        self.assertTrue(err)
        self.assertFalse(saved)

    def test_wire_to_wire_needs_second_port(self):
        self.assertTrue(self.run_choice("wire", "wire")[0][1])
        (text, err), saved = self.run_choice("wire", "wire", wired=2)
        self.assertFalse(err)
        self.assertEqual((saved["net_in"], saved["net_out"]), ("wire", "wire"))

    def test_warns_when_own_link_drops(self):
        (text, err), _ = self.run_choice("wifi", "wire", client="ap")
        self.assertIn("прервётся", text)

    def test_nothing_to_change(self):
        self.assertEqual(self.run_choice("auto", "auto")[0], None)


if __name__ == "__main__":
    unittest.main()

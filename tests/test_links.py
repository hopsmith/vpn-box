import base64
import json
import unittest
import zlib

from vpnbox.links import amnezia_is_premium_key, parse_awg_conf, parse_vless_grpc, parse_vless_reality


def amnezia_url(obj):
    data = zlib.compress(json.dumps(obj).encode())
    return "vpn://" + base64.urlsafe_b64encode(b"\0\0\0\0" + data).decode().rstrip("=")


class VlessReality(unittest.TestCase):
    def test_parses_reality_link(self):
        r = parse_vless_reality("vless://00000000-0000-4000-8000-000000000000@203.0.113.5:443"
                                "?security=reality&pbk=KEY&sid=ab&sni=example.com&fp=safari#Мой%20VPS")
        self.assertEqual((r["type"], r["server"], r["port"], r["pbk"], r["sid"], r["fp"], r["name"]),
                         ("vless-reality", "203.0.113.5", 443, "KEY", "ab", "safari", "Мой VPS"))

    def test_rejects_non_reality(self):
        self.assertIsNone(parse_vless_reality("vless://u@203.0.113.5:443?security=tls"))
        self.assertIsNone(parse_vless_reality("vless://u@203.0.113.5?security=reality&pbk=K"))   # без порта
        self.assertIsNone(parse_vless_reality("https://example.com"))


class VlessGrpc(unittest.TestCase):
    LINK = ("vless://00000000-0000-4000-8000-000000000000@203.0.113.5:20445?encryption=mlkem768x25519plus.native.0rtt.KEY"
            "&type=grpc&serviceName=svc&mode=gun#Мой%20gRPC")

    def test_parses_grpc_link(self):
        r = parse_vless_grpc(self.LINK)
        self.assertEqual((r["type"], r["server"], r["port"], r["encryption"], r["service_name"], r["name"]),
                         ("vless-grpc", "203.0.113.5", 20445, "mlkem768x25519plus.native.0rtt.KEY", "svc", "Мой gRPC"))
        self.assertIsNone(parse_vless_reality(self.LINK))

    def test_rejects_without_encryption_grpc_or_with_tls(self):
        self.assertIsNone(parse_vless_grpc(self.LINK.replace("encryption=mlkem768x25519plus.native.0rtt.KEY",
                                                             "encryption=none")))
        self.assertIsNone(parse_vless_grpc(self.LINK.replace("type=grpc", "type=ws")))
        self.assertIsNone(parse_vless_grpc(self.LINK.replace("&mode=gun", "&mode=gun&security=tls")))
        self.assertIsNone(parse_vless_grpc(self.LINK.replace("serviceName=svc&", "")))


class AmneziaWG(unittest.TestCase):
    CONF = """[Interface]
PrivateKey = aGVsbG8gd29ybGQgaGVsbG8gd29ybGQgaGVsbG8gd28=
Address = 10.8.1.2/32
Jc = 4
Jmin = 10
Jmax = 50
S1 = 20
S2 = 30
H1 = 1
H2 = 2
H3 = 3
H4 = 4

[Peer]
PublicKey = d29ybGQgaGVsbG8gd29ybGQgaGVsbG8gd29ybGQgaGU=
Endpoint = 203.0.113.7:51820
AllowedIPs = 0.0.0.0/0
"""

    def test_parses_conf(self):
        r = parse_awg_conf(self.CONF, "Мой AWG")
        self.assertIsNotNone(r)
        self.assertEqual((r["type"], r["name"]), ("awg", "Мой AWG"))

    def test_v3_conf_keeps_header_protection_and_ranges(self):
        # конфиг AmneziaWG v3 (новые клиенты Amnezia): без этих полей рукопожатие не проходит
        conf = """[Interface]
Address = 10.0.0.2/32
PrivateKey = cHJpdmF0ZQ==
Jc = 5
S3 = 12
H1 = 1
HeaderProtectionKey = AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=
RekeyAfterTime = 100-120
MaxHandshakeAttempts = 15-20
RandomTrailers = true
[Peer]
PublicKey = cHVibGlj
Endpoint = example.net:5582
PersistentKeepalive = 25-35
"""
        rec = parse_awg_conf(conf, "v3")
        from unittest import mock

        from vpnbox import mihomo
        with mock.patch.object(mihomo, "load_servers", return_value=[rec]):
            p = mihomo.manual_proxies()[0]
        o = p["amnezia-wg-option"]
        self.assertEqual(o["version"], 3)
        self.assertEqual(o["header-protection-key"], "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=")
        self.assertEqual(o["rekey-after-time"], "100-120")
        self.assertEqual(o["max-handshake-attempts"], "15-20")
        self.assertIs(o["random-trailers"], True)
        self.assertEqual((o["jc"], o["s3"], o["h1"]), (5, 12, "1"))
        self.assertEqual(p["persistent-keepalive"], 25)

    def test_premium_key_is_not_a_server(self):
        key = amnezia_url({"api_config": {"key": "x"}, "auth_data": {"api_key": "y"}})
        self.assertTrue(amnezia_is_premium_key(key))
        self.assertFalse(amnezia_is_premium_key("vless://x"))

    def test_native_vpn_url_with_server(self):
        url = amnezia_url({"containers": [{"awg": {"last_config": {"config": self.CONF}}}]})
        self.assertFalse(amnezia_is_premium_key(url))
        self.assertIsNotNone(parse_awg_conf(url, "AWG"))


if __name__ == "__main__":
    unittest.main()

"""Разбор ссылок и конфигов своих серверов: VLESS-Reality, VLESS-gRPC, Shadowsocks-2022, AmneziaWG (.conf и vpn://)."""

import base64
import json
import re
import secrets
import uuid
import zlib
import urllib.parse


def parse_vless_reality(link, name=""):
    """vless://…security=reality… -> запись servers.json, или None если ссылка не та."""
    link = (link or "").strip()
    u = urllib.parse.urlsplit(link)
    if u.scheme != "vless" or not u.hostname or not u.port:
        return None
    q = dict(urllib.parse.parse_qsl(u.query))
    if q.get("security") != "reality" or not q.get("pbk"):
        return None
    frag = urllib.parse.unquote(link.split("#", 1)[1]) if "#" in link else ""
    nm = (name or frag).strip() or u.hostname
    return {"id": "x" + uuid.uuid4().hex[:8], "name": nm, "type": "vless-reality",
            "server": u.hostname, "port": u.port, "uuid": urllib.parse.unquote(u.username or ""),
            "pbk": q["pbk"], "sid": q.get("sid", ""), "sni": q.get("sni", u.hostname),
            "flow": q.get("flow", "xtls-rprx-vision"), "fp": q.get("fp", "chrome")}


def parse_vless_grpc(link, name=""):
    """vless://…type=grpc… с VLESS Encryption, без TLS -> запись servers.json, или None если ссылка не та.
    На таком входе xray сам шлёт PING по HTTP/2 (idle_timeout), поэтому тихое соединение не закрывают серверы
    подписки, которые рвут простаивающие соединения примерно через две минуты."""
    link = (link or "").strip()
    u = urllib.parse.urlsplit(link)
    if u.scheme != "vless" or not u.hostname or not u.port:
        return None
    q = dict(urllib.parse.parse_qsl(u.query))
    enc = q.get("encryption", "none")
    if q.get("type") != "grpc" or enc == "none" or q.get("security", "none") != "none" or not q.get("serviceName"):
        return None
    frag = urllib.parse.unquote(link.split("#", 1)[1]) if "#" in link else ""
    nm = (name or frag).strip() or u.hostname
    return {"id": "x" + uuid.uuid4().hex[:8], "name": nm, "type": "vless-grpc",
            "server": u.hostname, "port": u.port, "uuid": urllib.parse.unquote(u.username or ""),
            "encryption": enc, "service_name": q["serviceName"]}


AWG_V3_INI = {"headerprotectionkey": "header-protection-key", "contentpaddingaddition": "content-padding-addition",
              "rekeyaftertime": "rekey-after-time", "rekeytimeout": "rekey-timeout",
              "rejectaftertime": "reject-after-time", "keepalivetimeout": "keepalive-timeout",
              "maxhandshakeattempts": "max-handshake-attempts", "randomtrailers": "random-trailers",
              "disablecookies": "disable-cookies"}


def keepalive_secs(v, default=25):
    """PersistentKeepalive: число или диапазон AmneziaWG v3 («25-35») -> секунды (int) для mihomo,
    который принимает только число: берётся нижняя граница диапазона."""
    m = re.match(r"\s*(\d+)", str(v if v not in (None, "") else default))
    return int(m.group(1)) if m else default


def awg_opts(a):
    """Параметры AmneziaWG -> amnezia-wg-option mihomo. h*/i* остаются СТРОКАМИ (диапазоны v2 вида
    «100000-199999» должны пережить JSON->YAML), числовые jc/jmin/jmax/s1-s4 — int. version:3
    добавляется только при наличии v3-only полей (иначе legacy-путь — без известных багов mihomo на v3)."""
    a = {str(k).lower(): v for k, v in (a or {}).items()}
    o = {}
    for k in ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4"):
        if a.get(k) not in (None, ""):
            try:
                o[k] = int(a[k])
            except (TypeError, ValueError):
                o[k] = a[k]
    for k in ("h1", "h2", "h3", "h4", "i1", "i2", "i3", "i4", "i5"):
        if a.get(k) not in (None, ""):
            o[k] = str(a[k])
    v3 = ("header-protection-key", "content-padding-addition", "rekey-after-time", "rekey-timeout",
          "reject-after-time", "keepalive-timeout", "max-handshake-attempts", "random-trailers", "disable-cookies")
    if any(a.get(k) not in (None, "") for k in v3):
        o["version"] = 3
        for k in v3:
            if a.get(k) not in (None, ""):
                o[k] = (str(a[k]).strip().lower() in ("1", "true", "yes", "on")
                        if k in ("random-trailers", "disable-cookies") else str(a[k]))
    return o


def _amnezia_unwrap(url):
    """Нативный Amnezia vpn:// (с containers) -> INI-текст AmneziaWG, или None.
    Premium-ключ (api_config без containers) -> None: самого сервера в нём нет."""
    try:
        b = base64.urlsafe_b64decode(url[6:].strip() + "===")
        obj = json.loads(zlib.decompress(b[4:]).decode())
    except Exception:  # noqa: BLE001
        return None
    for c in obj.get("containers", []):
        awg = c.get("awg") or c.get("amneziawg") or {}
        raw = (awg.get("last_config") or {}).get("config")
        if not raw:
            continue
        conf = raw
        if isinstance(raw, str) and raw.strip().startswith("{"):
            try:
                conf = (json.loads(raw) or {}).get("config", raw)
            except Exception:  # noqa: BLE001
                conf = raw
        if isinstance(conf, str) and "[interface]" in conf.lower():
            return conf
    return None


def amnezia_is_premium_key(link):
    """Premium-ключ Amnezia (vpn://…): в нём только ключ доступа к их сервису, самого сервера нет."""
    return link.strip().startswith("vpn://") and _amnezia_unwrap(link.strip()) is None


def parse_awg_conf(text, name=""):
    """AmneziaWG .conf ([Interface]/[Peer]) или нативный Amnezia vpn:// -> запись servers.json, или None.
    Premium-ключ (сервера внутри нет) -> None (его тянут из gateway отдельно: `vpnbox amnezia-fetch`)."""
    text = (text or "").strip()
    if text.startswith("vpn://"):
        text = _amnezia_unwrap(text) or ""
    if "[interface]" not in text.lower():
        return None
    iface, peer, sect = {}, {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low.startswith("[interface]"):
            sect = iface
            continue
        if low.startswith("[peer]"):
            sect = peer
            continue
        if sect is None or "=" not in line:
            continue
        k, _, v = line.partition("=")
        sect[k.strip().lower()] = v.strip()
    if not (iface.get("privatekey") and peer.get("publickey") and peer.get("endpoint")):
        return None
    host, _, port = peer["endpoint"].rpartition(":")
    if not host or not port.isdigit():
        return None
    awg = {k: iface[k] for k in ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4",
                                 "h1", "h2", "h3", "h4", "i1", "i2", "i3", "i4", "i5") if k in iface}
    # AmneziaWG v3: в .conf ключи слитно (HeaderProtectionKey), в mihomo — через дефис
    for ini, opt in AWG_V3_INI.items():
        if iface.get(ini):
            awg[opt] = iface[ini]
    rec = {"id": "a" + uuid.uuid4().hex[:8], "name": (name or "Amnezia AWG").strip()[:40] or "Amnezia AWG",
           "type": "awg", "server": host.strip("[]"), "port": int(port),
           "private_key": iface["privatekey"], "peer_public_key": peer["publickey"],
           "address": (iface.get("address", "") or "10.8.1.2/32").split(",")[0].strip(),
           "awg": awg}
    if peer.get("presharedkey"):
        rec["psk"] = peer["presharedkey"]
    if iface.get("mtu"):
        rec["mtu"] = iface["mtu"]
    if iface.get("dns"):
        rec["dns"] = [d.strip() for d in iface["dns"].split(",") if d.strip()]
    if peer.get("persistentkeepalive"):
        rec["keepalive"] = peer["persistentkeepalive"]
    return rec


def wg_keypair():
    """X25519 keypair (base64, как wg genkey/pubkey) без внешних зависимостей (проверено RFC 7748)."""
    P = 2**255 - 19

    def mul(k_bytes, u=9):
        k = bytearray(k_bytes); k[0] &= 248; k[31] &= 127; k[31] |= 64
        k = int.from_bytes(k, "little")
        x1, x2, z2, x3, z3, sw = u, 1, 0, u, 1, 0
        for t in range(254, -1, -1):
            kt = (k >> t) & 1; sw ^= kt
            if sw:
                x2, x3 = x3, x2; z2, z3 = z3, z2
            sw = kt
            A = (x2 + z2) % P; AA = A * A % P
            B = (x2 - z2) % P; BB = B * B % P
            E = (AA - BB) % P
            C = (x3 + z3) % P; D = (x3 - z3) % P
            DA = D * A % P; CB = C * B % P
            x3 = (DA + CB) ** 2 % P
            z3 = x1 * ((DA - CB) ** 2) % P
            x2 = AA * BB % P
            z2 = E * (AA + 121665 * E) % P
        if sw:
            x2, x3 = x3, x2; z2, z3 = z3, z2
        return (x2 * pow(z2, P - 2, P)) % P

    sk = bytearray(secrets.token_bytes(32)); sk[0] &= 248; sk[31] &= 127; sk[31] |= 64
    pk = mul(bytes(sk), 9).to_bytes(32, "little")
    return base64.b64encode(bytes(sk)).decode(), base64.b64encode(pk).decode()

"""Стратегии обхода блокировок для ByeDPI и zapret2 и проверка своих стратегий."""

import re


ZAPRET2 = "/usr/local/share/vpnbox/zapret2"   # lua/ и files/fake/ из архива zapret2
DPI_ENGINES = {"byedpi": "ByeDPI", "zapret2": "zapret2"}

# Наборы стратегий для подбора — в этом порядке их и перебирает «Подобрать». ByeDPI: два примера из README
# ByeDPI (github.com/hufrea/byedpi) и стратегии из списка ByeByeDPI (github.com/romanvht/ByeByeDPI,
# app/src/main/assets/proxytest_strategies.list), где {sni} — имя сайта для поддельного ClientHello: здесь
# нейтральный www.iana.org. Стратегии с триггером «-A…,c» не взяты: ciadpi 0.17.3 его не знает и не запускается.
# zapret2 (github.com/bol-van/zapret2): стратегия из config.default v1.0.8 без строки QUIC (в режиме «Без VPN»
# QUIC запрещён) и приёмы, которые перебирает его blockcheck2.
_Z2_HTTP = ("--filter-tcp=80 --filter-l7=http --payload=http_req "
            "--lua-desync=fake:blob=fake_default_http:tcp_md5 --lua-desync=multisplit:pos=method+2 --new ")
_Z2_TLS = _Z2_HTTP + "--filter-tcp=443 --filter-l7=tls --payload=tls_client_hello "
DPI_PRESETS = {
    "byedpi": [
        ("disorder + tlsrec, с автопереключением", "--disorder 1 --auto=torst --tlsrec 1+s"),
        ("fake с TTL 8", "--fake -1 --ttl 8"),
        ("disorder + tlsrec", "-d1 -d3:5:3+s -r1+s -a1"),
        ("много разрезов по SNI", "-d1 -s1+s -d3+s -s6+s -d9+s -s12+s -d15+s -s20+s -d25+s -s30+s -d35+s -a1"),
        ("oob + tlsrec + split + disorder", "-o1 -r1+s -s1+s -d3+s -a1"),
        ("disoob + oob + fake md5", "-q1+s -o5+s -s29+s -f-1 -S -a1"),
        ("split + tlsrec + fake TTL 8", "-d1 -s1+s -r1+s -f-1 -t8 -a1"),
        ("fake с чужим SNI", "-n www.iana.org -Qr -d1 -f-1 -a1"),
        ("fake TTL 4 с чужим SNI + tlsrec", "-f-1 -n www.iana.org -Qr -r6 -t4 -a1"),
        ("disorder, oob, tlsrec, fake TTL 2", "-d1 -s1+s -o2+s -r1+s -e1 -m1 -f-1 -t2 -a1"),
        ("только fake", "-f-1 -a1"),
        ("disorder + split", "-d1 -s3+s -a1"),
    ],
    "zapret2": [
        ("по умолчанию zapret2: fake md5 + multidisorder",
         _Z2_TLS + "--lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000 --lua-desync=multidisorder:pos=1,midsld"),
        ("multisplit 1", _Z2_TLS + "--lua-desync=multisplit:pos=1"),
        ("multisplit midsld", _Z2_TLS + "--lua-desync=multisplit:pos=midsld"),
        ("multidisorder 1,midsld", _Z2_TLS + "--lua-desync=multidisorder:pos=1,midsld"),
        ("multisplit sniext+1", _Z2_TLS + "--lua-desync=multisplit:pos=sniext+1"),
        ("fake badsum + multisplit 1", _Z2_TLS + "--lua-desync=fake:blob=fake_default_tls:badsum --lua-desync=multisplit:pos=1"),
        ("fake md5 + multisplit midsld", _Z2_TLS + "--lua-desync=fake:blob=fake_default_tls:tcp_md5 --lua-desync=multisplit:pos=midsld"),
        ("fake TTL 4 + multisplit 1", _Z2_TLS + "--lua-desync=fake:blob=fake_default_tls:ip_ttl=4 --lua-desync=multisplit:pos=1"),
        ("fakedsplit 1, md5", _Z2_TLS + "--lua-desync=fakedsplit:pos=1:tcp_md5"),
        ("fakeddisorder midsld, md5", _Z2_TLS + "--lua-desync=fakeddisorder:pos=midsld:tcp_md5"),
        ("hostfakesplit, md5", _Z2_TLS + "--lua-desync=hostfakesplit:tcp_md5"),
        ("wssize 1:6", _Z2_TLS + "--lua-desync=wssize:wsize=1:scale=6"),
    ],
}


def dpi_z2_funcs():
    """Приёмы обхода zapret2, которые можно звать в своей стратегии: функции из zapret-antidpi.lua — они только
    меняют пакеты. Не из zapret-lib.lua (luaexec выполняет Lua-код из параметра code=) и не из zapret-auto.lua
    (circular, condition и другие вызывают функцию по имени из параметров) — его vpn-box вовсе не загружает."""
    try:
        with open(f"{ZAPRET2}/lua/zapret-antidpi.lua", encoding="utf-8") as fh:
            return set(re.findall(r"^function\s+([A-Za-z_]\w*)\s*\(\s*ctx\s*,\s*desync\s*\)", fh.read(), re.M))
    except OSError:
        return set()


_BYEDPI_DENY = {"-i", "--ip", "-p", "--port", "-D", "--daemon", "-w", "--pidfile", "-E", "--transparent",
                "-y", "--cache-dump", "-I", "--conn-ip", "-c", "--max-conn", "-h", "--help", "-v", "--version"}
_Z2_ALLOW = {"filter-tcp", "filter-udp", "filter-l7", "payload", "lua-desync", "new", "out-range", "in-range",
             "hostlist-domains", "hostlist-exclude-domains"}


def dpi_bad_args(engine, text):
    """"" — стратегия допустима; иначе что не так. Аргументы уходят движку без оболочки, но всё равно:
    никаких путей к файлам, своих портов и Lua-кода — nfqws2 стартует от root."""
    toks = text.split()
    if not toks:
        return "стратегия пустая"
    if len(text) > 2000 or len(toks) > 120:
        return "слишком длинная стратегия"
    for t in toks:
        if not re.fullmatch(r"[A-Za-z0-9+\-=:,._~<]+", t):
            return f"недопустимые символы в «{t[:40]}» (пути к файлам, кавычки и пробелы внутри нельзя)"
        if engine == "byedpi":
            m = re.match(r"(--[a-z-]+|-[A-Za-z])", t)
            if m and m.group(1) in _BYEDPI_DENY:
                return f"параметр {m.group(1)} задаёт сама панель"
        else:
            m = re.fullmatch(r"--([a-z0-9-]+)(?:=(.*))?", t)
            if not m or m.group(1) not in _Z2_ALLOW:
                return f"параметр «{t[:40]}» в стратегии zapret2 не разрешён"
            if m.group(1) == "lua-desync":
                fn = (m.group(2) or "").split(":")[0]
                if fn not in dpi_z2_funcs():
                    return f"нет такой функции обхода zapret2: «{fn}»"
    return ""

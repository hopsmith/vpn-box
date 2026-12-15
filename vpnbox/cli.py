"""Команды vpnbox: «vpnbox КОМАНДА». Запускаются вручную или службами systemd (через bin/vpnbox)."""

import sys

from . import VERSION, amnezia, dpi, mihomo, netd, pilot, update, updater
from .web import server

USAGE = f"""vpnbox (vpn-box {VERSION}) — VPN-шлюз на mihomo для Raspberry Pi.

  vpnbox gen [--restart]     собрать /etc/mihomo/config.yaml из подписок и своих серверов
  vpnbox web                 панель управления на :80 (доступна только из раздаваемых сетей)
  vpnbox netd                выбор режима Wi-Fi: клиент (выход в интернет) или точка доступа (раздача)
  vpnbox pilot               автовыбор входа: проверяет цепочки вход → выход и сам меняет неработающий вход
         pilot --release     вернуть выбор входа mihomo (служба делает это сама при остановке)
  vpnbox dpi-test            проверить сайты через обход блокировок без VPN (режим «Без VPN» включён)
  vpnbox update              обновить vpn-box до последней версии с GitHub (настройки сохраняются)
         update --check      только узнать, есть ли новая версия и что в ней
         update --rollback   вернуть версию из копии, сделанной перед обновлением
         update --status     ход или итог последнего обновления
  vpnbox amnezia-fetch КЛЮЧ  экспериментально: вход AmneziaWG по Premium-ключу Amnezia (vpn://…)
  vpnbox version             версия

Служебные (их запускают службы systemd): dpi-exec ciadpi|nfqws2, dpi-nft on|off, update-run."""


def dpi_test():
    """vpnbox dpi-test: проверить сайты через движок «Без VPN»."""
    if not dpi.dpi_on():
        sys.exit("режим «Без VPN» выключен: включите его в панели (звено «Через что подключаемся»)")
    r = dpi.dpi_test()["results"][0]
    print(f"{dpi.DPI_ENGINES[dpi.dpi_engine()]}, стратегия «{r['label']}»: открылось {r['ok']} из {len(r['domains'])}")
    for d in r["domains"]:
        print(f"  {'ok ' if d['ok'] else 'нет'} {d['d']}: {d['info']}")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    cmd, rest = (args[0], args[1:]) if args else ("", [])
    if cmd == "gen":
        mihomo.gen(restart="--restart" in rest)
    elif cmd == "web":
        server.serve()
    elif cmd == "netd":
        netd.netd()
    elif cmd == "pilot":
        pilot.pilot(release="--release" in rest)
    elif cmd == "dpi-exec":
        dpi.dpi_exec(rest[0] if rest else "")
    elif cmd == "dpi-nft":
        sys.exit(dpi.dpi_nft(bool(rest) and rest[0] == "on"))
    elif cmd == "dpi-test":
        dpi_test()
    elif cmd == "update":
        update.upd_cli(rest)
    elif cmd == "update-run":
        if len(rest) != 2:
            sys.exit("служебная команда: её запускает vpnbox update")
        sys.exit(0 if updater.upd_run(*rest) else 1)
    elif cmd in ("version", "--version", "-V"):
        print(f"vpn-box {VERSION}")
    elif cmd == "amnezia-fetch":
        if not rest:
            print("использование: vpnbox amnezia-fetch '<vpn://…Premium-ключ>'  [gateway-url]")
            print("ВНИМАНИЕ: дёргает проприетарный gateway Amnezia, может занять слот устройства тарифа.")
            sys.exit(1)
        amnezia.amnezia_fetch(rest[0], rest[1] if len(rest) > 1 else None)
    else:
        print(USAGE)
        sys.exit(0 if cmd in ("-h", "--help", "help") else 1)

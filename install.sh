#!/usr/bin/env bash
# vpn-box: превращает Raspberry Pi в VPN-шлюз на mihomo.
#
#   curl -fsSL https://raw.githubusercontent.com/hopsmith/vpn-box/main/install.sh | sudo bash
#   sudo bash install.sh              # из клона репозитория
# или при первой загрузке через cloud-init (см. cloud-init/user-data.example).
# Повторный запуск — обновление: настройки, подписки, серверы и сети Wi-Fi сохраняются.
# С версии 1.2.0 обновляться можно и кнопкой в панели или командой «sudo vpnbox update».
# Параметры: install.sh --help. Подробный журнал: /var/log/vpnbox-install.log
#
# Сценарий целиком состоит из функций и запускается последней строкой: при «curl | bash»
# установка начнётся, только когда скрипт скачан полностью.
set -eu

REPO="hopsmith/vpn-box"
MIHOMO_VERSION="v1.19.32"
# SHA-256 архивов mihomo этой версии (github.com/MetaCubeX/mihomo/releases)
MIHOMO_SHA256_arm64="9dd862e28b46ff7d775f169cceebc28deccaa0a9e804237d421cd2571e0caba0"
MIHOMO_SHA256_armv7="f622cbe903ba1a11d30e9071d1c5373929c675b854856ff3e7f977255a25bb66"
MIHOMO_SHA256_amd64="8451100836c9eda194331c2babfad490b2faf30cebc1a04b0e76fd8ac2d35d10"
# движки режима «Без VPN» (обход блокировок) и SHA-256 их архивов
# (github.com/hufrea/byedpi/releases, github.com/bol-van/zapret2/releases)
BYEDPI_VERSION="v0.17.3"
BYEDPI_SHA256_aarch64="d5806504e159e8119ede5af1164a609251b0520cd4483a7db611b6d238b9404b"
BYEDPI_SHA256_armv7l="d231b95fc130a40994ef593ac87498ad8614e003b263e3a453bd62af096abb0c"
BYEDPI_SHA256_x86_64="98f73c32eacb571ebd88d790f6376ed9e70f02d44c1fe862472ecea75cd7117d"
ZAPRET2_VERSION="v1.0.8"
ZAPRET2_SHA256="fbd2c39941eea436dce5df4ab51fd19163f31d6b6b49131195400cc552fe77ff"
LOG=/var/log/vpnbox-install.log
VERSION="" FROM_DIR="" SRC="" LOGGING=0

usage() {
  cat <<EOF
vpn-box — установщик VPN-шлюза для Raspberry Pi.

  curl -fsSL https://raw.githubusercontent.com/$REPO/main/install.sh | sudo bash
  sudo bash install.sh [параметры]

  --version vX.Y.Z   скачать с GitHub и установить эту версию (по умолчанию — ветка main)
  --from-dir ПАПКА   установить из папки с исходниками
  -h, --help         эта справка

Повторная установка обновляет vpn-box и сохраняет настройки. Уже установленный vpn-box
обновляется и так: кнопкой в панели (раздел «Обновление») или командой sudo vpnbox update.

Подробный журнал установки: $LOG
EOF
}

# Сообщения — на экран (fd 3). Обрыв SSH-сессии не должен прерывать установку,
# поэтому ошибки вывода на экран игнорируются.
say() { printf '==> %s\n' "$*" >&3 2>/dev/null || true; }
die() {
  printf 'ошибка: %s\n' "$*" >&3 2>/dev/null || true
  if [ "$LOGGING" = 1 ]; then echo "ОШИБКА: $*"; fi
  exit 1
}

fetch_source() {   # скачать исходники с GitHub и запустить их установщик (stdin — уже не труба curl)
  local url tmp dir
  command -v curl >/dev/null 2>&1 || die "нужен curl"
  if [ -n "$VERSION" ]; then url="https://codeload.github.com/$REPO/tar.gz/refs/tags/$VERSION"
  else url="https://codeload.github.com/$REPO/tar.gz/refs/heads/main"; fi
  say "скачиваю vpn-box ${VERSION:-из ветки main} с github.com/$REPO"
  tmp="$(mktemp -d /tmp/vpnbox-src.XXXXXX)"
  curl -fsSL --retry 3 -o "$tmp/src.tar.gz" "$url" || die "не удалось скачать $url"
  tar -xzf "$tmp/src.tar.gz" -C "$tmp" --no-same-owner || die "не удалось распаковать архив"
  dir="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  { [ -n "$dir" ] && [ -f "$dir/install.sh" ] && [ -f "$dir/bin/vpnbox" ]; } || die "в архиве нет install.sh или bin/vpnbox"
  exec bash "$dir/install.sh" --from-dir "$dir" </dev/null
}

install_mihomo() {   # vendor/mihomo → уже стоит эта версия → скачать проверенную (обновить)
  local arch var sum name tmp cur
  if [ -f "$SRC/vendor/mihomo" ]; then
    install -m755 "$SRC/vendor/mihomo" /usr/local/bin/mihomo
    say "mihomo: из vendor/mihomo"
    return 0
  fi
  cur="$(/usr/local/bin/mihomo -v 2>/dev/null | head -n 1 || true)"   # «Mihomo Meta v1.19.32 linux arm64 …»
  case " $cur " in *" $MIHOMO_VERSION "*) say "mihomo $MIHOMO_VERSION уже установлен"; return 0 ;; esac
  case "$(uname -m)" in
    aarch64|arm64) arch=arm64 ;;
    armv7l|armv7*) arch=armv7 ;;
    x86_64|amd64)  arch=amd64 ;;
    *) [ -n "$cur" ] && { say "нет проверенной сборки mihomo для $(uname -m) — оставляю установленный: $cur"; return 0; }
       die "нет проверенной сборки mihomo для $(uname -m): положите её в vendor/mihomo (см. vendor/README.md)" ;;
  esac
  var="MIHOMO_SHA256_$arch"; sum="${!var}"
  name="mihomo-linux-$arch-$MIHOMO_VERSION.gz"
  command -v curl >/dev/null 2>&1 || die "нужен curl"
  say "скачиваю mihomo $MIHOMO_VERSION ($arch) и сверяю контрольную сумму"
  tmp="$(mktemp -d)"
  if ! curl -fsSL --retry 3 --max-time 600 -o "$tmp/$name" \
       "https://github.com/MetaCubeX/mihomo/releases/download/$MIHOMO_VERSION/$name"; then
    rm -rf "$tmp"
    # без интернета обновление mihomo подождёт: рабочий уже установлен
    [ -n "$cur" ] && { say "не удалось скачать mihomo $MIHOMO_VERSION — оставляю установленный: $cur"; return 0; }
    die "не удалось скачать $name — без интернета положите mihomo в vendor/mihomo (см. vendor/README.md)"
  fi
  echo "$sum  $tmp/$name" | sha256sum -c - >/dev/null || die "контрольная сумма $name не совпала — mihomo не установлен"
  gunzip -c "$tmp/$name" > "$tmp/mihomo"
  install -m755 "$tmp/mihomo" /usr/local/bin/mihomo
  rm -rf "$tmp"
  if [ -n "$cur" ]; then say "mihomo обновлён до $MIHOMO_VERSION (был: $cur)"; fi
}

fetch_verified() {   # $1 — имя архива, $2 — адрес, $3 — SHA-256, $4 — куда; сначала ищем в vendor/
  if [ -f "$SRC/vendor/$1" ]; then cp "$SRC/vendor/$1" "$4"
  else curl -fsSL --retry 3 -o "$4" "$2" || { echo "не удалось скачать $2"; return 1; }
  fi
  echo "$3  $4" | sha256sum -c - >/dev/null || { echo "контрольная сумма $1 не совпала"; return 1; }
}

install_dpi() {   # движки режима «Без VPN»: ByeDPI (ciadpi) и zapret2 (nfqws2). Необязательны: без них
                  # VPN работает как прежде, а в панели вход «Без VPN» помечен «не установлен»
  local barch zarch var sum name tmp v ok=0
  case "$(uname -m)" in
    aarch64|arm64) barch=aarch64; zarch=linux-arm64 ;;
    armv7l|armv7*) barch=armv7l;  zarch=linux-arm ;;
    x86_64|amd64)  barch=x86_64;  zarch=linux-x86_64 ;;
    *) say "обход блокировок: нет проверенных сборок для $(uname -m) — режим «Без VPN» недоступен"; return 0 ;;
  esac
  # от имени этого пользователя работают движки; mihomo пропускает его трафик мимо туннеля
  id -u vpnbox-dpi >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin --comment "vpn-box no-VPN DPI bypass" vpnbox-dpi || return 1
  install -m644 "$SRC/etc/vpnbox/dpi-resolv.conf" /etc/vpnbox/dpi-resolv.conf
  tmp="$(mktemp -d)"

  # ByeDPI: ciadpi — SOCKS-прокси для mihomo (нужен обоим движкам)
  v="${BYEDPI_VERSION#v}"; v="${v#0.}"            # v0.17.3 → 17.3, так названы архивы
  name="byedpi-$v-$barch.tar.gz"; var="BYEDPI_SHA256_$barch"; sum="${!var}"
  if [ -x /usr/local/bin/ciadpi ] && [ "$(cat /usr/local/share/vpnbox/byedpi.version 2>/dev/null)" = "$BYEDPI_VERSION" ]; then
    ok=1
  elif fetch_verified "$name" "https://github.com/hufrea/byedpi/releases/download/$BYEDPI_VERSION/$name" "$sum" "$tmp/$name" \
       && tar -xzf "$tmp/$name" -C "$tmp" --no-same-owner "ciadpi-$barch"; then
    install -m755 "$tmp/ciadpi-$barch" /usr/local/bin/ciadpi
    mkdir -p /usr/local/share/vpnbox
    echo "$BYEDPI_VERSION" > /usr/local/share/vpnbox/byedpi.version
    say "обход блокировок: ByeDPI $BYEDPI_VERSION установлен"
    ok=1
  else
    say "обход блокировок: ByeDPI не установлен (нет интернета?) — режим «Без VPN» недоступен"
  fi

  # zapret2: nfqws2 и его Lua-библиотеки
  name="zapret2-$ZAPRET2_VERSION.tar.gz"
  if [ "$ok" = 1 ] && [ -x /usr/local/bin/nfqws2 ] \
     && [ "$(cat /usr/local/share/vpnbox/zapret2.version 2>/dev/null)" = "$ZAPRET2_VERSION" ]; then
    :
  elif [ "$ok" = 1 ] \
       && fetch_verified "$name" "https://github.com/bol-van/zapret2/releases/download/$ZAPRET2_VERSION/$name" "$ZAPRET2_SHA256" "$tmp/$name" \
       && tar -xzf "$tmp/$name" -C "$tmp" --no-same-owner "zapret2-$ZAPRET2_VERSION/binaries/$zarch/nfqws2" \
            "zapret2-$ZAPRET2_VERSION/lua/zapret-lib.lua" "zapret2-$ZAPRET2_VERSION/lua/zapret-antidpi.lua"; then
    install -m755 "$tmp/zapret2-$ZAPRET2_VERSION/binaries/$zarch/nfqws2" /usr/local/bin/nfqws2
    mkdir -p /usr/local/share/vpnbox/zapret2/lua
    install -m644 "$tmp/zapret2-$ZAPRET2_VERSION"/lua/zapret-*.lua /usr/local/share/vpnbox/zapret2/lua/
    echo "$ZAPRET2_VERSION" > /usr/local/share/vpnbox/zapret2.version
    say "обход блокировок: zapret2 $ZAPRET2_VERSION установлен"
  elif [ "$ok" = 1 ]; then
    say "обход блокировок: zapret2 не установлен (нет интернета?) — в «Без VPN» доступен только ByeDPI"
  fi
  rm -rf "$tmp"
  return 0
}

install_package() {   # пакет vpnbox → /usr/local/lib/vpnbox: новая копия рядом, на место — переименованием
  local lib=/usr/local/lib/vpnbox
  rm -rf "$lib.new" "$lib.old"
  mkdir -p "$lib.new"
  cp -R "$SRC/vpnbox" "$lib.new/vpnbox"
  find "$lib.new" -name __pycache__ -prune -exec rm -rf {} +
  chown -R root:root "$lib.new"
  chmod -R u=rwX,go=rX "$lib.new"
  if [ -d "$lib" ]; then mv "$lib" "$lib.old"; fi
  mv "$lib.new" "$lib"
  rm -rf "$lib.old"
}

legacy_off() {   # выключить и остановить службу; что выключено — записать в $LEG
    local unit="$1"
    systemctl is-enabled -q "$unit" 2>/dev/null && { systemctl disable "$unit" || true; echo "$(date '+%F %T') $unit" >> "$LEG"; }
    systemctl is-active  -q "$unit" 2>/dev/null && systemctl stop "$unit" || true
}

install_steps() {
    # ---- программы -------------------------------------------------------------
    say "программы: mihomo и vpnbox"
    install_mihomo
    install_package
    install -m755 "$SRC/bin/vpnbox"           /usr/local/bin/vpnbox
    install -m755 "$SRC/bin/vpnbox-killswitch" /usr/local/bin/vpnbox-killswitch
    install -m755 "$SRC/bin/vpnbox-diag"      /usr/local/bin/vpnbox-diag

    # ---- каталоги состояния ----------------------------------------------------
    mkdir -p /etc/mihomo/providers /etc/vpnbox
    chmod 700 /etc/mihomo /etc/vpnbox
    # ключ API mihomo (доступен только самому Pi): создаётся один раз и переживает переустановку
    [ -f /etc/vpnbox/secret ] || { openssl rand -hex 8 > /etc/vpnbox/secret; chmod 600 /etc/vpnbox/secret; }
    # подписки: пустой список, если их ещё нет, — добавляются в панели или в этом файле
    [ -f /etc/vpnbox/subs.json ] || { echo '[]' > /etc/vpnbox/subs.json; chmod 600 /etc/vpnbox/subs.json; }
    # settings.json здесь не создаётся: панель заводит его сама, со случайным паролем точки доступа
    # (config/settings.example.json — только описание полей)

    # ---- службы systemd --------------------------------------------------------
    say "службы systemd, профили NetworkManager, сеть и время"
    install -m644 "$SRC"/systemd/mihomo.service "$SRC"/systemd/vpnbox-web.service \
                  "$SRC"/systemd/vpnbox-killswitch.service "$SRC"/systemd/vpnbox-netd.service \
                  "$SRC"/systemd/vpnbox-pilot.service \
                  "$SRC"/systemd/vpnbox-diag.service "$SRC"/systemd/vpnbox-diag.timer \
                  "$SRC"/systemd/vpnbox-dpi.service "$SRC"/systemd/vpnbox-zapret2.service \
                  /etc/systemd/system/

    # ---- NetworkManager --------------------------------------------------------
    for c in vpnbox-lan vpnbox-lan-static vpnbox-wan-eth vpnbox-wan-usb vpnbox-lan-usb; do
        install -m600 "$SRC/networkmanager/system-connections/$c.nmconnection" \
                      /etc/NetworkManager/system-connections/
    done
    install -m644 "$SRC/networkmanager/conf.d/vpnbox.conf"           /etc/NetworkManager/conf.d/vpnbox.conf
    mkdir -p /etc/NetworkManager/dnsmasq-shared.d
    install -m644 "$SRC/networkmanager/dnsmasq-shared.d/vpnbox.conf" /etc/NetworkManager/dnsmasq-shared.d/vpnbox.conf
    mkdir -p /etc/NetworkManager/dispatcher.d
    install -m755 -o root -g root "$SRC/networkmanager/dispatcher.d/90-vpnbox-timesync" \
                  /etc/NetworkManager/dispatcher.d/90-vpnbox-timesync

    # ---- синхронизация времени (у Pi нет батарейки часов) ----------------------
    mkdir -p /etc/systemd/timesyncd.conf.d
    install -m644 "$SRC/etc/timesyncd.conf.d/vpnbox.conf" /etc/systemd/timesyncd.conf.d/vpnbox.conf
    systemctl restart systemd-timesyncd || true

    # ---- ядро и пакеты ---------------------------------------------------------
    install -m644 "$SRC/etc/sysctl.d/90-vpnbox.conf" /etc/sysctl.d/90-vpnbox.conf
    sysctl -p /etc/sysctl.d/90-vpnbox.conf
    command -v iw >/dev/null 2>&1 && dpkg -s usbmuxd >/dev/null 2>&1 && command -v nft >/dev/null 2>&1 || \
        DEBIAN_FRONTEND=noninteractive timeout 300 sh -c 'apt-get update -q; apt-get install -y -q iw usbmuxd nftables' || true

    # ---- обход блокировок без VPN (необязательно) ------------------------------
    say "обход блокировок для режима «Без VPN»: ByeDPI и zapret2"
    install_dpi || say "обход блокировок не установлен — подробности в журнале"

    # ---- конфиг mihomo из подписок ---------------------------------------------
    /usr/local/bin/vpnbox gen
    # новый mihomo должен принять конфиг до перезапуска: иначе работающий VPN сменился бы неработающим
    /usr/local/bin/mihomo -t -d /etc/mihomo >/dev/null || die "mihomo не принимает конфиг /etc/mihomo/config.yaml — службы не перезапущены"
    systemctl daemon-reload

    # ---- старые службы файрвола и VPN ------------------------------------------
    # Pi мог работать по старой схеме nftables + AmneziaWG/WireGuard. mihomo сам управляет
    # маршрутами и kill switch, поэтому службы, которые при загрузке загружают правила nftables
    # или поднимают туннель wg/awg, мешали бы ему. Что выключено — записывается в $LEG.
    say "выключаю старые службы файрвола и VPN, если они есть (список — /etc/vpnbox/disabled-legacy.txt)"
    LEG=/etc/vpnbox/disabled-legacy.txt
    [ -f /etc/nftables.conf ] && cp -an /etc/nftables.conf /etc/vpnbox/nftables.conf.legacy || true
    legacy_off nftables.service
    legacy_off 'awg-quick@awg0.service'
    legacy_off 'wg-quick@wg0.service'
    # любая своя служба, которая при загрузке загружает правила nft или поднимает wg/awg
    for f in /etc/systemd/system/*.service; do
        n="$(basename "$f")"
        case "$n" in mihomo.service|vpnbox-*.service|userconfig.service) continue;; esac
        if grep -qE 'nft +-f|awg-quick|wg-quick|awg +setconf|wg +setconf' "$f" 2>/dev/null; then legacy_off "$n"; fi
    done

    # ---- включить и запустить ---------------------------------------------------
    say "включаю службы"
    for u in ssh vpnbox-killswitch mihomo vpnbox-web vpnbox-netd vpnbox-pilot vpnbox-diag.timer; do
        systemctl enable "$u"
    done
    systemctl restart vpnbox-killswitch
    systemctl start ssh

    # ---- проводные профили -----------------------------------------------------
    # ВНИМАНИЕ: удаляются проводные профили, кроме своих (vpnbox-*), чтобы стандартный
    # «Wired connection 1» (DHCP-клиент) не спорил с vpnbox-lan (раздаёт 192.168.239.1).
    # Профили, созданные вручную, тоже удаляются — ставьте на отдельный Pi.
    nmcli -t -f NAME,TYPE con show | awk -F: '$2=="802-3-ethernet" && $1 !~ /^vpnbox-/{print $1}' | \
        while read -r c; do [ -n "$c" ] && nmcli con delete id "$c" || true; done
    nmcli general reload conf || true
    nmcli con reload || true
    # Повторная установка (обновление): порт уже под vpn-box — оставить как есть, иначе Pi, который
    # берёт интернет по кабелю от роутера, потерял бы его, а компьютер по кабелю — связь с Pi.
    eth="$(nmcli -g GENERAL.CONNECTION dev show eth0 2>/dev/null || true)"
    case "$eth" in
      vpnbox-*) say "порт eth0 остаётся как есть ($eth)" ;;
      *) say "порт eth0 переходит в режим раздачи — SSH-сессия через кабель может оборваться, установка продолжится сама"
         timeout 60 nmcli con up id vpnbox-lan ifname eth0 || true ;;
    esac

    # ---- запуск ----------------------------------------------------------------
    # движки «Без VPN» перезапускаются, только если режим включён (тогда службы запущены)
    systemctl try-restart vpnbox-dpi vpnbox-zapret2 || true
    systemctl restart mihomo vpnbox-web vpnbox-netd vpnbox-pilot
    /usr/local/bin/vpnbox-diag || true
    echo DONE
}

finish() {   # итог — на экран; пароль Wi-Fi в журнал не попадает
  local v="$1" ssid="" psk=""
  say "готово: vpn-box $v"
  [ -t 3 ] || return 0                  # подсказки — только человеку у терминала (не панели и не cloud-init)
  for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s /etc/vpnbox/settings.json ] && break; sleep 1; done
  ssid="$(python3 -c 'import json; print(json.load(open("/etc/vpnbox/settings.json")).get("ap_ssid") or "")' 2>/dev/null || true)"
  psk="$(python3 -c 'import json; print(json.load(open("/etc/vpnbox/settings.json")).get("ap_psk") or "")' 2>/dev/null || true)"
  say "панель: http://control.vpn — с устройства, подключённого к Pi кабелем (http://192.168.239.1) или к его Wi-Fi (http://192.168.240.1)"
  if [ -n "$psk" ]; then
    say "Wi-Fi-сеть Pi (когда он её раздаёт): «${ssid:-VPN-box}», пароль $psk — поменять можно в панели, раздел «Дополнительно»"
  fi
  say "дальше в панели: подключите Pi к интернету (Wi-Fi или кабель от роутера) и добавьте подписку VPN"
  return 0
}

main() {
  trap '' HUP PIPE                      # обрыв SSH-сессии не прерывает установку
  exec 3>&1
  while [ $# -gt 0 ]; do
    case "$1" in
      --version)  VERSION="${2:-}"; [ -n "$VERSION" ] || die "после --version нужна версия, например v1.2.0"; shift 2 ;;
      --from-dir) FROM_DIR="${2:-}"; [ -d "$FROM_DIR" ] || die "нет папки «${2:-}»"; shift 2 ;;
      -h|--help)  usage >&3; exit 0 ;;
      *)          die "неизвестный параметр: $1 (справка: --help)" ;;
    esac
  done
  [ "$(id -u)" = 0 ] || die "нужны права root: sudo bash install.sh"

  local self="${BASH_SOURCE[0]:-}" v
  if [ -n "$FROM_DIR" ]; then
    SRC="$(cd "$FROM_DIR" && pwd)"
  elif [ -z "$VERSION" ] && [ -n "$self" ] && [ -f "$self" ] && [ -f "$(dirname "$self")/bin/vpnbox" ]; then
    SRC="$(cd "$(dirname "$self")" && pwd)"   # клон, /boot/firmware/vpnbox или распакованный архив
  else
    fetch_source                              # «curl | bash» или --version: скачать и перезапуститься
  fi
  { [ -f "$SRC/bin/vpnbox" ] && [ -f "$SRC/vpnbox/__init__.py" ]; } || die "в $SRC нет bin/vpnbox или пакета vpnbox"
  command -v nmcli >/dev/null 2>&1     || die "нужен NetworkManager (nmcli) — он есть в Raspberry Pi OS"
  command -v systemctl >/dev/null 2>&1 || die "нужен systemd"
  command -v openssl >/dev/null 2>&1   || die "нужен openssl"
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null \
    || die "нужен python3 версии 3.8 или новее"
  v="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$SRC/vpnbox/__init__.py" | head -n 1)"
  # исходники проверяются до того, как что-то изменится: повреждённая версия не заменит рабочую.
  # Загрузка vpnbox.cli подтягивает все модули пакета — так находятся и ошибки синтаксиса, и потерянные файлы.
  PYTHONDONTWRITEBYTECODE=1 python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import vpnbox.cli' "$SRC" \
    || die "программа vpnbox не загружается — исходники повреждены"
  python3 -c 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")' "$SRC/bin/vpnbox" \
    || die "bin/vpnbox не проходит проверку синтаксиса — исходники повреждены"
  sh -n "$SRC/bin/vpnbox-killswitch" && sh -n "$SRC/bin/vpnbox-diag" \
    || die "bin/vpnbox-killswitch или bin/vpnbox-diag не проходит проверку синтаксиса — исходники повреждены"

  say "установка vpn-box ${v:-?} (подробный журнал: $LOG)"
  ( umask 077; : >>"$LOG" ); chmod 600 "$LOG"   # журнал только для root
  exec >>"$LOG" 2>&1
  LOGGING=1
  echo "=== $(date '+%F %T') vpn-box ${v:-?}: установка из $SRC"
  trap 'rc=$?; if [ "$rc" != 0 ]; then printf "установка прервалась (код %s), журнал: %s\n" "$rc" "$LOG" >&3 2>/dev/null || true; fi' EXIT
  set -x
  install_steps
  set +x
  finish "${v:-?}"
}

main "$@"

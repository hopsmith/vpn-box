# vendor/

Сюда можно положить ядро **mihomo** (Clash.Meta) — файл `vendor/mihomo` — и архивы движков обхода блокировок
для режима «Без VPN». В git они не попадают (`.gitignore`).

Обычно класть ничего не нужно: `install.sh` сам скачивает mihomo v1.19.32 для архитектуры Pi
с [github.com/MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo/releases) и сверяет SHA-256.
Файл здесь нужен, если у Pi при установке не будет интернета (например, при установке через cloud-init
при первой загрузке) или нужна другая версия mihomo.

Вручную (64-битная Raspberry Pi OS — сборка `linux-arm64`, 32-битная — `linux-armv7`):

```sh
curl -L -o mihomo.gz \
  https://github.com/MetaCubeX/mihomo/releases/download/v1.19.32/mihomo-linux-arm64-v1.19.32.gz
sha256sum mihomo.gz        # на Mac: shasum -a 256 mihomo.gz
# должно быть: 9dd862e28b46ff7d775f169cceebc28deccaa0a9e804237d421cd2571e0caba0
gunzip mihomo.gz && mv mihomo vendor/mihomo && chmod +x vendor/mihomo
```

Нужна стандартная сборка mihomo (с gvisor — его использует стек TUN `mixed`).

## Движки обхода блокировок (режим «Без VPN»)

`install.sh` скачивает их сам и сверяет SHA-256. Без интернета положите сюда архивы как есть — установщик
возьмёт их отсюда и сверит те же суммы:

| Файл | Откуда | SHA-256 |
|---|---|---|
| `byedpi-17.3-aarch64.tar.gz` (`uname -m` на Pi — `aarch64`) | [hufrea/byedpi v0.17.3](https://github.com/hufrea/byedpi/releases/tag/v0.17.3) | `d5806504e159e8119ede5af1164a609251b0520cd4483a7db611b6d238b9404b` |
| `byedpi-17.3-armv7l.tar.gz` (`uname -m` — `armv7l`) | там же | `d231b95fc130a40994ef593ac87498ad8614e003b263e3a453bd62af096abb0c` |
| `zapret2-v1.0.8.tar.gz` (для любой системы) | [bol-van/zapret2 v1.0.8](https://github.com/bol-van/zapret2/releases/tag/v1.0.8) | `fbd2c39941eea436dce5df4ab51fd19163f31d6b6b49131195400cc552fe77ff` |

Без этих архивов и без интернета установка не прерывается: в панели вход «Без VPN» будет помечен
«не установлен».

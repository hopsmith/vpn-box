# vendor/

Сюда можно положить ядро **mihomo** (Clash.Meta) — файл `vendor/mihomo`. В git он не попадает (`.gitignore`).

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

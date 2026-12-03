"""Общие мелочи: запуск команд, журнал, надёжная запись и чтение файлов."""

import json
import os
import shutil
import subprocess
import time


def write_file(path, text, backup=False):
    """Атомарная запись с fsync: внезапное отключение питания не оставит пустой/битый файл.
    backup=True — предыдущая версия сохраняется в path.bak."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    if backup and os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    os.replace(tmp, path)
    fd = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_json(path, default):
    """Файл, при порче — его резервная копия, иначе default."""
    for p in (path, path + ".bak"):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            continue
        except ValueError:
            log(f"{p}: повреждён, пробую резервную копию")
    return default


def run(cmd, timeout=40):
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)

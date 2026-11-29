import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


application_file = sys.executable if getattr(sys, "frozen", False) else __file__
ROOT = (
    Path(os.getenv("PROXYMON_CONFIG_DIR") or Path(application_file).resolve().parent)
    .expanduser()
    .resolve()
)
_settings = {}
_env = ROOT / ".env"
if _env.is_file():
    for number, line in enumerate(_env.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not key.isidentifier():
            raise ValueError(f".env, строка {number}: ожидается ИМЯ=значение")
        _settings[key] = value.strip()


def setting(name, default=""):
    return os.getenv(name, _settings.get(name, default)).strip()


def integer(name, default, minimum, maximum):
    try:
        value = int(setting(name, str(default)))
        if minimum <= value <= maximum:
            return value
    except ValueError:
        pass
    raise ValueError(f"{name}: ожидается целое число от {minimum} до {maximum}")


def address(name, default):
    value = setting(name, default)
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https"
            and url.hostname
            and url.username is None
            and not url.fragment
        ):
            return value
    except ValueError:
        pass
    raise ValueError(f"{name}: ожидается HTTPS-адрес без учётных данных и фрагмента")


def file_path(name, default):
    return ROOT / setting(name, default)

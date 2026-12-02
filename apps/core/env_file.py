"""Read a KEY=VALUE env file the same way python-dotenv does.

Used by ``manage.py deployment_check --env-file`` and by
``tools/check_production_env.py``. Deliberately free of Django imports so both
the management command and a plain script can share one parser: a parser that
disagrees with python-dotenv reports a green profile the real process cannot
load.
"""
import os
import re
from pathlib import Path

LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


def parse_env(path):
    """Return the file's settings; quotes and trailing comments are handled."""
    path = Path(path)
    values = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = LINE.match(raw)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value[:1] in ('"', "'") and value[-1:] == value[:1] and len(value) > 1:
            value = value[1:-1]
        else:
            # .env.example documents values inline ("7200     # MinerU is slow").
            # python-dotenv stops at " #" for unquoted values, so do the same.
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key] = value
    return values


def merged_environ(path, settings_module=None):
    """This process' environment with ``path`` laid on top.

    settings.py calls ``load_dotenv(".env")`` without ``override=True``, so the
    values loaded here win, and an empty value stays empty instead of falling
    back to a development default.
    """
    env = dict(os.environ)
    env.update(parse_env(path))
    if settings_module:
        env["DJANGO_SETTINGS_MODULE"] = settings_module
    return env

"""Cloudflare Workers: генерация UUID/пути и кода Worker (VLESS over WebSocket)."""
from __future__ import annotations

import os
import secrets
import sys
import urllib.parse
import uuid as uuidlib

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

CF_DIR = os.path.join(ROOT, "cloudflare")
WORKER_TEMPLATE = os.path.join(CF_DIR, "worker.template.js")
WORKER_GENERATED = os.path.join(CF_DIR, "worker.generated.js")


def new_uuid() -> str:
    return str(uuidlib.uuid4())


def new_ws_path() -> str:
    return "/ws-" + secrets.token_hex(8)


def normalize_worker_host(value: str) -> str:
    """Из 'https://my.workers.dev/' или 'my.workers.dev' делает 'my.workers.dev'."""
    value = (value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    parsed = urllib.parse.urlsplit(value)
    return (parsed.hostname or "").lower()


def generate_worker_file(cf_uuid: str, ws_path: str, template: str = WORKER_TEMPLATE, out: str = WORKER_GENERATED) -> str:
    with open(template, "r", encoding="utf-8") as fh:
        code = fh.read()
    code = code.replace("__UUID__", cf_uuid).replace("__WS_PATH__", ws_path)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(code)
    return code

# -*- coding: utf-8 -*-
"""Обход DPI (ByeDPI / ciadpi): локальный SOCKS5-прокси с обманом DPI.

Способы (строки аргументов ciadpi) встроены в dpi_methods_data.py: списки NetFix Mobile
(GPL-3.0), ByeDPI Manager (romanvht/ByeDPIManager, GPL-3.0) и ByeByeDPI (romanvht/ByeByeDPI, GPL-3.0);
актуальные списки NetFix Mobile дополнительно загружаются с GitHub (берутся только строки аргументов). Каждый способ проверяется автоматически: ciadpi запускается на локальном порту,
и через него проверяются 13 хостов — YouTube (6) и Discord (7). Проверка идёт в режиме IP
(curl --socks5 + --resolve), как это происходит в TUN: sing-box передаёт в SOCKS уже IP-адрес.

TUN-режим: TUN (sing-box) → SOCKS5 127.0.0.1:<порт> (ciadpi) → интернет с обманом DPI.
"""
from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

from dpi_methods_data import BUILTIN  # noqa: E402

CIADPI_EXE = os.path.join(ROOT, "bin", "byedpi", "ciadpi.exe")
DPI_DIR = os.path.join(ROOT, "data", "byedpi")
REMOTE_CACHE = os.path.join(ROOT, "data", "dpi_methods_remote.json")
CREATE_NO_WINDOW = 0x08000000
CURL = shutil.which("curl") or "curl.exe"
DEFAULT_PORT = 1088
SNI_DOMAIN = "google.com"
MAX_USER_METHODS = 40

YOUTUBE_HOSTS = [
    "youtube.com",
    "i.ytimg.com",
    "yt3.ggpht.com",
    "youtubei.googleapis.com",
    "manifest.googlevideo.com",
    "rr1---sn-4axm-n8vs.googlevideo.com",
]
DISCORD_HOSTS = [
    "discord.com",
    "gateway.discord.gg",
    "cdn.discordapp.com",
    "media.discordapp.net",
    "discordapp.com",
    "dl.discordapp.net",
    "discord.gg",
]
# (группа, хост)
CHECK_HOSTS: list[tuple[str, str]] = [("yt", h) for h in YOUTUBE_HOSTS] + [("dc", h) for h in DISCORD_HOSTS]

# Актуальные списки способов из открытого репозитория NetFix Mobile (только строки аргументов).
_REMOTE_BASE = "https://github.com/rupleide/NetFixMobile/raw/refs/heads/main/app/src/main/java/com/rupleide/netfix/core/dpibypass/"
REMOTE_FILES = [
    ("StrategyTester.kt", [
        ("val COMMUNITY_STRATEGIES = listOf(", "Сообщество NetFix"),
        ("val MORE_USER_STRATEGIES = listOf(", "Сообщество NetFix"),
        ("val YOUTUBE_VIDEO_STRATEGIES = listOf(", "NetFix YouTube"),
        ("val defaultStrategies = listOf(", "NetFix"),
    ]),
    ("FreshStrategies.kt", [
        ("val LIST = listOf(", "NetFix свежие"),
    ]),
]

_STR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


# --------------------------------------------------------------------------- способы
def normalize_args(args: str) -> str | None:
    """Нормализует и проверяет строку аргументов ciadpi. Возвращает None, если строка не годится."""
    if not isinstance(args, str):
        return None
    text = args.replace("{sni}", SNI_DOMAIN).replace("\r", " ").replace("\n", " ").strip()
    if not text or len(text) > 900:
        return None
    if any(ord(c) < 32 or ord(c) > 126 for c in text):
        return None
    try:
        toks = shlex.split(text, posix=True)
    except ValueError:
        return None
    if not toks or not toks[0].startswith("-"):
        return None
    for t in toks:
        if not t:
            return None
        if t.startswith("--"):
            name = t[2:].split("=", 1)[0]
            if name in ("ip", "port", "pidfile", "daemon", "transparent", "help", "version"):
                return None
        elif t.startswith("-") and len(t) >= 2:
            # -i/--ip и -p/--port задаёт сама программа; --help/-h и прочие служебные не нужны
            if t[1] in ("i", "p", "h", "D", "w"):
                return None
        elif t.startswith("-"):
            return None
    return " ".join(text.split())


# В Windows-сборке ByeDPI опции --md5sig (-S) и --drop-sack (-Y) недоступны (только Linux);
# при запуске на Windows они убираются, чтобы способ запускался (эффект этих опций там всё равно не работает).
_WIN_UNSUPPORTED_FLAGS = {"-S", "--md5sig", "-Y", "--drop-sack"}


def platform_args(norm: str) -> list[str]:
    """Аргументы ciadpi для текущей ОС: на Windows без Linux-only флагов -S/--md5sig и -Y/--drop-sack."""
    toks = shlex.split(norm)
    if os.name == "nt":
        filtered = [t for t in toks if t not in _WIN_UNSUPPORTED_FLAGS]
        toks = filtered if filtered else ["-a1"]
    return toks


def parse_shared_text(text: str) -> tuple[str | None, str | None]:
    """Разбирает текст «Способ NetFix «Название»\\n-аргументы…» или просто строку аргументов.

    Возвращает (имя или None, нормализованные аргументы или None).
    """
    if not isinstance(text, str):
        return None, None
    text = text.strip()
    if not text or len(text) > 4000:
        return None, None
    name = None
    m = re.search(r"«([^»\n]{1,60})»", text)
    if m:
        name = " ".join(m.group(1).split()) or None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("Способ NetFix") or line.startswith("Чтобы добавить") or line.startswith("Код для"):
            continue
        norm = normalize_args(line)
        if norm:
            return name, norm
        # аргументы могут быть в середине строки (после двоеточия и т.п.)
        idx = line.find(" -")
        if idx > 0:
            norm = normalize_args(line[idx + 1:])
            if norm:
                return name, norm
    return name, None


def builtin_methods() -> list[dict]:
    out = []
    for i, (name, args) in enumerate(BUILTIN, 1):
        norm = normalize_args(args)
        if norm:
            out.append({"id": f"b{i}", "name": name, "args": norm, "cat": "builtin"})
    return out


def user_methods(raw) -> list[dict]:
    """Способы пользователя из config.json: [{"name": ..., "args": ...}, ...]."""
    out: list[dict] = []
    seen: set[str] = set()
    if not isinstance(raw, list):
        return out
    for item in raw:
        if len(out) >= MAX_USER_METHODS:
            break
        if not isinstance(item, dict):
            continue
        norm = normalize_args(item.get("args", ""))
        if not norm or norm in seen:
            continue
        seen.add(norm)
        name = " ".join(str(item.get("name") or "").split())[:50] or f"Свой способ {len(out) + 1}"
        out.append({"id": f"u{len(out) + 1}", "name": name, "args": norm, "cat": "user"})
    return out


def load_remote_cache() -> dict:
    """Кэш способов, полученных с GitHub: {"ts": float, "items": [{"name", "args"}]}."""
    try:
        with open(REMOTE_CACHE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            items = []
            seen: set[str] = set()
            for it in data["items"]:
                if not isinstance(it, dict):
                    continue
                norm = normalize_args(it.get("args", ""))
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                items.append({"name": str(it.get("name") or "Способ").strip(), "args": norm})
            return {"ts": float(data.get("ts") or 0.0), "items": items}
    except (OSError, ValueError, TypeError):
        pass
    return {"ts": 0.0, "items": []}


def _save_remote_cache(items: list[dict], ts: float) -> None:
    try:
        os.makedirs(os.path.dirname(REMOTE_CACHE), exist_ok=True)
        with open(REMOTE_CACHE, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"ts": ts, "items": items}, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _parse_kotlin_block(text: str, marker: str) -> list[str]:
    try:
        i = text.index(marker)
    except ValueError:
        return []
    j = text.find(")", i)
    if j < 0:
        return []
    seg = text[i + len(marker) - 1:j]
    out = []
    for m in _STR_RE.finditer(seg):
        s = m.group(1).replace('\\"', '"').replace("\\\\", "\\").replace("{sni}", SNI_DOMAIN)
        out.append(s)
    return out


def parse_remote_sources(texts: dict[str, str]) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    for fname, blocks in REMOTE_FILES:
        text = texts.get(fname, "")
        if not text:
            continue
        for marker, prefix in blocks:
            n = 0
            for raw in _parse_kotlin_block(text, marker):
                norm = normalize_args(raw)
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                n += 1
                items.append({"name": f"{prefix} {n}", "args": norm})
    return items


def fetch_remote_methods(timeout: float = 15.0) -> tuple[list[dict], str]:
    """Скачивает актуальные списки способов с GitHub. Возвращает (items, ошибка)."""
    texts: dict[str, str] = {}
    errs: list[str] = []
    for fname, _blocks in REMOTE_FILES:
        url = f"{_REMOTE_BASE}{fname}?t={int(time.time())}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "BypassKit"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(2_000_000)
            texts[fname] = data.decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{fname}: {exc}")
    items = parse_remote_sources(texts)
    if items:
        _save_remote_cache(items, time.time())
    return items, "; ".join(errs)


def remote_methods(raw_cache: dict | None = None) -> list[dict]:
    cache = raw_cache if isinstance(raw_cache, dict) else load_remote_cache()
    out = []
    for i, it in enumerate(cache.get("items") or [], 1):
        out.append({"id": f"r{i}", "name": it.get("name") or f"Из сети {i}", "args": it["args"], "cat": "remote"})
    return out


def all_methods(user_raw=None, remote_raw: dict | None = None, saved_args: str = "", saved_name: str = "") -> list[dict]:
    """Итоговый список: встроенные → из сети (без дублей) → свои → сохранённый (если его нет в списке)."""
    out: list[dict] = []
    seen: set[str] = set()
    for m in builtin_methods():
        if m["args"] not in seen:
            seen.add(m["args"])
            out.append(m)
    for m in remote_methods(remote_raw):
        if m["args"] not in seen:
            seen.add(m["args"])
            out.append(m)
    for m in user_methods(user_raw):
        if m["args"] not in seen:
            seen.add(m["args"])
            out.append(m)
    norm = normalize_args(saved_args or "")
    if norm and norm not in seen:
        out.append({"id": "saved", "name": (saved_name or "Сохранённый способ")[:50], "args": norm, "cat": "user"})
    return out


# --------------------------------------------------------------------------- проверка
def _port_open(port: int, timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _resolve_ip(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
        return infos[0][4][0] if infos else ""
    except OSError:
        return ""


_HOSTS_CACHE: dict = {"ts": 0.0, "ips": {}}
_HOSTS_CACHE_TTL = 300.0


def resolve_hosts(force: bool = False) -> dict[str, str]:
    """Резолвит все проверяемые хосты напрямую (как это делает система до подключения к SOCKS).

    Результат кэшируется на 5 минут, чтобы не тратить время на DNS перед каждой проверкой.
    """
    now = time.time()
    if not force and _HOSTS_CACHE["ips"] and now - _HOSTS_CACHE["ts"] < _HOSTS_CACHE_TTL:
        return dict(_HOSTS_CACHE["ips"])
    out: dict[str, str] = {}
    for _grp, host in CHECK_HOSTS:
        out[host] = _resolve_ip(host)
    _HOSTS_CACHE["ts"] = now
    _HOSTS_CACHE["ips"] = dict(out)
    return out


def _run_curl(cmd: list[str], timeout: float, cancel_event: threading.Event | None = None) -> tuple[bool, str]:
    """Запускает curl с возможностью мгновенной отмены. Возвращает (успех, http_code или ошибка)."""
    if cancel_event is not None and cancel_event.is_set():
        return False, "отменено"
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    except OSError as exc:
        return False, f"curl: {exc}"
    deadline = time.time() + timeout + 3.0
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.kill()
                except OSError:
                    pass
                return False, "отменено"
            if time.time() > deadline:
                try:
                    proc.kill()
                except OSError:
                    pass
                return False, "тайм-аут"
            time.sleep(0.05)
        out, err = proc.communicate()
        code = (out or b"").decode("utf-8", "replace").strip()[:3]
        if proc.returncode == 0 and len(code) == 3 and code.isdigit() and code != "000":
            return True, code
        msg_lines = (err or b"").decode("utf-8", "replace").strip().splitlines()
        return False, (msg_lines[-1][:90] if msg_lines else f"curl {proc.returncode}")
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass


def _check_host(port: int, host: str, ip: str, timeout: float, cancel_event: threading.Event | None) -> tuple[bool, str]:
    base = [CURL, "-sS", "--ssl-no-revoke", "-o", "NUL", "-w", "%{http_code}", "--max-time", f"{timeout:.1f}"]
    if ip:
        cmd = base + ["--socks5", f"127.0.0.1:{port}", "--resolve", f"{host}:443:{ip}", f"https://{host}/"]
    else:
        cmd = base + ["--socks5-hostname", f"127.0.0.1:{port}", f"https://{host}/"]
    return _run_curl(cmd, timeout, cancel_event)


def probe_method(args: str, port: int, idx: int = 0, cancel_event: threading.Event | None = None,
                 timeout: float = 4.0, ips: dict[str, str] | None = None, retry_timeout: float = 3.5) -> dict:
    """Проверяет один способ: запускает ciadpi и считает, сколько из 13 хостов отвечают.

    Первый проход — timeout на хост; если способ близок к рабочему (ответило ≥ 10 хостов),
    не ответившие хосты проверяются ещё раз с retry_timeout (разовые тайм-ауты).
    Возвращает {'ok', 'yt', 'dc', 'total', 'ms', 'err', 'fails', 'cancelled'}.
    """
    res: dict = {"ok": False, "yt": 0, "dc": 0, "total": 0, "ms": 0, "err": "", "fails": [], "cancelled": False}
    norm = normalize_args(args)
    if not norm:
        res["err"] = "некорректная команда способа"
        return res
    if not os.path.isfile(CIADPI_EXE):
        res["err"] = "не найден bin/byedpi/ciadpi.exe"
        return res
    if cancel_event is not None and cancel_event.is_set():
        res["err"] = "отменено"
        res["cancelled"] = True
        return res
    if port <= 0:
        port = DEFAULT_PORT + 1
    if _port_open(port):
        for p in range(port + 1, port + 20):
            if not _port_open(p):
                port = p
                break
    try:
        os.makedirs(DPI_DIR, exist_ok=True)
    except OSError:
        pass
    log_path = os.path.join(DPI_DIR, f"probe_{port}.log")
    logf = None
    proc = None
    t0 = time.time()
    try:
        logf = open(log_path, "wb")
        proc = subprocess.Popen([CIADPI_EXE, "-i", "127.0.0.1", "-p", str(port)] + platform_args(norm),
                                cwd=DPI_DIR, stdout=logf, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
        deadline = time.time() + 2.5
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if _port_open(port, 0.1):
                ready = True
                break
            time.sleep(0.05)
        if not ready:
            res["err"] = "ciadpi не запустился" + (f" (код {proc.returncode})" if proc.poll() is not None else "")
            return res
        hosts = [(grp, host, (ips or {}).get(host, "")) for grp, host in CHECK_HOSTS]

        def run_pass(todo, tmo: float) -> list[tuple[str, str, bool, str]]:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo)) as pool:
                futs = [pool.submit(_check_host, port, host, ip, tmo, cancel_event) for grp, host, ip in todo]
                out = []
                for (grp, host, _ip), fut in zip(todo, futs):
                    try:
                        ok, detail = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        ok, detail = False, str(exc)[:80]
                    out.append((grp, host, ok, detail))
                return out

        checks = run_pass(hosts, timeout)
        cancelled = cancel_event is not None and cancel_event.is_set()
        first_ok = sum(1 for _g, _h, ok, _d in checks if ok)
        if not cancelled and first_ok >= 10:
            # разовые тайм-ауты: перепроверяем не ответившие хосты ещё раз
            failed = [(grp, host, (ips or {}).get(host, "")) for grp, host, ok, detail in checks
                      if not ok and detail != "отменено"]
            if failed and not (cancel_event is not None and cancel_event.is_set()):
                retry = run_pass(failed, retry_timeout)
                by_host = {h: (ok, detail) for _g, h, ok, detail in retry}
                checks = [(grp, host, *by_host.get(host, (ok, detail))) if not ok else (grp, host, ok, detail)
                          for grp, host, ok, detail in checks]
                cancelled = cancel_event is not None and cancel_event.is_set()
        if cancelled and any(c[3] == "отменено" for c in checks):
            res["cancelled"] = True
            res["err"] = "отменено"
            # частичный результат всё равно полезен, если что-то успело ответить
        res["ok"] = True
        res["yt"] = sum(1 for grp, _h, ok, _d in checks if grp == "yt" and ok)
        res["dc"] = sum(1 for grp, _h, ok, _d in checks if grp == "dc" and ok)
        res["total"] = res["yt"] + res["dc"]
        res["fails"] = [h for _g, h, ok, d in checks if not ok and d != "отменено"]
        res["ms"] = int((time.time() - t0) * 1000)
        return res
    except Exception as exc:  # noqa: BLE001
        res["err"] = str(exc)[:120]
        return res
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    pass
        if logf is not None:
            try:
                logf.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            os.remove(log_path)
        except OSError:
            pass


# --------------------------------------------------------------------------- менеджер (боевой запуск)
class ByeDpiManager:
    """Запуск ciadpi для реального подключения (SOCKS5 на 127.0.0.1:<порт>)."""

    def __init__(self, on_log=None):
        self.on_log = on_log
        self.proc: subprocess.Popen | None = None
        self.port = DEFAULT_PORT
        self.args = ""
        self.status = "выключен"
        self.log_path = os.path.join(DPI_DIR, "ciadpi.log")
        self._log_file = None
        self._lock = threading.Lock()

    def _emit(self, text: str) -> None:
        if self.on_log:
            try:
                self.on_log(text)
            except Exception:  # noqa: BLE001
                pass

    def check_files(self) -> list[str]:
        return [] if os.path.isfile(CIADPI_EXE) else [CIADPI_EXE]

    def _pick_port(self, port: int) -> int:
        for p in range(port, port + 20):
            if not _port_open(p):
                return p
        return port

    def start(self, args: str, port: int = DEFAULT_PORT, conn_ip: str = "") -> bool:
        """Запускает ciadpi. conn_ip — локальный IPv4 физического интерфейса (параметр -I).

        Привязка исходящих соединений к физическому IP нужна, чтобы пакеты ciadpi
        (с обманом DPI) уходили в сеть напрямую, а не попадали обратно в TUN sing-box,
        который пересобрал бы TCP-поток и уничтожил бы эффект обмана DPI.
        """
        norm = normalize_args(args)
        if not norm:
            self.status = "некорректная команда способа"
            self._emit("Обход DPI: " + self.status)
            return False
        ip = ""
        if conn_ip:
            try:
                addr = ipaddress.ip_address(str(conn_ip).strip())
                ip = str(addr) if addr.version == 4 else ""
            except ValueError:
                ip = ""
        with self._lock:
            self._stop_locked()
            if self.check_files():
                self.status = "не найден ciadpi.exe"
                self._emit("Не найден bin/byedpi/ciadpi.exe — обход DPI недоступен.")
                return False
            os.makedirs(DPI_DIR, exist_ok=True)
            use_port = self._pick_port(int(port))
            cmd = [CIADPI_EXE, "-i", "127.0.0.1", "-p", str(use_port)]
            if ip:
                cmd += ["-I", ip]
            cmd += platform_args(norm)
            try:
                self._log_file = open(self.log_path, "wb")
                proc = subprocess.Popen(
                    cmd, cwd=DPI_DIR, stdout=self._log_file, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW,
                )
            except OSError as exc:
                self._close_log_locked()
                self.status = f"ошибка запуска ciadpi: {exc}"
                self._emit(self.status)
                return False
            self.proc = proc
            self.port = use_port
            self.args = norm
            self.status = "запуск…"
        try:
            from winjob import assign_process
            assign_process(proc)
        except Exception:  # noqa: BLE001
            pass
        deadline = time.time() + 2.5
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if _port_open(use_port, 0.1):
                ready = True
                break
            time.sleep(0.05)
        if self.proc is not proc:
            return False
        if proc.poll() is not None or not ready:
            detail = self.read_log(300).replace("\n", " | ")
            with self._lock:
                if self.proc is proc:
                    self._stop_locked()
            self.status = "ciadpi не запустился" + (f": {detail}" if detail else "")
            self._emit("Обход DPI: " + self.status)
            return False
        self.status = "работает"
        self._emit(f"Обход DPI: ciadpi слушает 127.0.0.1:{use_port}"
                   + (f", выход через физический интерфейс {ip}" if ip else "")
                   + f" (способ: {self.args[:56]}…)")
        return True

    def read_log(self, max_chars: int = 800) -> str:
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read().strip()[-max_chars:]
        except OSError:
            return ""

    def _close_log_locked(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_file = None

    def _stop_locked(self) -> None:
        proc = self.proc
        self.proc = None
        if proc and proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        self._close_log_locked()
        self.status = "выключен"

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def is_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

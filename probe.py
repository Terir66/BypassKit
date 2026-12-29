"""Проверка серверов (конфигураций из ссылок/подписок) без TUN.

Для каждой конфигурации временно запускается sing-box с локальным SOCKS5-входом:
  1) проверяется доступность интернета через прокси (cp.cloudflare.com/generate_204);
  2) измеряется скорость загрузки (Cloudflare speed, 3 МБ).
TUN и права администратора не нужны.
"""
from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

from singbox_manager import CREATE_NO_WINDOW, SINGBOX_EXE  # noqa: E402

PROBE_DIR = os.path.join(ROOT, "data", "probe")
CURL = "curl.exe"
CHECK_URL = "http://cp.cloudflare.com/generate_204"
SPEED_URL = "https://speed.cloudflare.com/__down?bytes=3000000"
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def probe_one(outbound: dict, port: int, idx: int, cancel_event: threading.Event | None = None,
              speed: bool = True, timeout: float = 7.0, speed_timeout: float = 9.0) -> dict:
    """Проверяет один outbound. Возвращает {'ok', 'kbps', 'exit_ip', 'err'}."""
    res: dict = {"ok": False, "kbps": 0, "exit_ip": "", "err": ""}
    if cancel_event is not None and cancel_event.is_set():
        res["err"] = "отменено"
        return res
    os.makedirs(PROBE_DIR, exist_ok=True)
    ob = dict(outbound)
    ob["tag"] = "proxy"
    cfg = {
        "log": {"level": "error"},
        "inbounds": [{"type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": int(port)}],
        "outbounds": [ob, {"type": "direct", "tag": "direct"}],
        "route": {"final": "proxy", "default_domain_resolver": {"server": "dns-local"}},
        "dns": {"servers": [{"type": "local", "tag": "dns-local"}]},
    }
    cp = os.path.join(PROBE_DIR, f"probe_{idx}.json")
    lp = os.path.join(PROBE_DIR, f"probe_{idx}.log")
    try:
        with open(cp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False)
    except OSError as exc:
        res["err"] = f"ошибка записи: {exc}"
        return res
    logf = None
    proc = None
    try:
        logf = open(lp, "wb")
        proc = subprocess.Popen([SINGBOX_EXE, "run", "-c", cp], stdout=logf, stderr=subprocess.STDOUT,
                                creationflags=CREATE_NO_WINDOW)
        t0 = time.time()
        ready = False
        while time.time() - t0 < 4.0:
            if cancel_event is not None and cancel_event.is_set():
                res["err"] = "отменено"
                return res
            if proc.poll() is not None:
                break
            if _port_open(port):
                ready = True
                break
            time.sleep(0.1)
        if not ready:
            res["err"] = "sing-box не запустился"
            return res
        # 1) доступность интернета через прокси
        r = subprocess.run(
            [CURL, "-sS", "-m", str(timeout), "-o", "NUL", "-w", "%{http_code}", "--socks5-hostname",
             f"127.0.0.1:{port}", CHECK_URL],
            capture_output=True, text=True, errors="replace", creationflags=CREATE_NO_WINDOW,
        )
        code = (r.stdout or "").strip()
        if r.returncode != 0 or code not in ("204", "200"):
            err = (r.stderr or "").strip().splitlines()
            res["err"] = (err[-1][:120] if err else f"HTTP {code or '000'} (curl {r.returncode})")
            return res
        res["ok"] = True
        if not speed or (cancel_event is not None and cancel_event.is_set()):
            return res
        # 2) внешний IP (заодно страна/колокация) и скорость
        r = subprocess.run(
            [CURL, "-sS", "-m", str(timeout), "--socks5-hostname", f"127.0.0.1:{port}", TRACE_URL],
            capture_output=True, text=True, errors="replace", creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode == 0 and "ip=" in (r.stdout or ""):
            info = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
            res["exit_ip"] = info.get("ip", "")
        r = subprocess.run(
            [CURL, "-sS", "-m", str(speed_timeout), "-o", "NUL", "-w", "%{speed_download} %{http_code}",
             "--socks5-hostname", f"127.0.0.1:{port}", SPEED_URL],
            capture_output=True, text=True, errors="replace", creationflags=CREATE_NO_WINDOW,
        )
        parts = (r.stdout or "").split()
        if len(parts) == 2:
            try:
                res["kbps"] = int(float(parts[0]) * 8 / 1000)
            except ValueError:
                res["kbps"] = 0
        return res
    except Exception as exc:  # noqa: BLE001
        res["err"] = str(exc)[:120]
        return res
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
            try:
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
        if logf is not None:
            try:
                logf.close()
            except Exception:  # noqa: BLE001
                pass
        for p in (cp, lp):
            try:
                os.remove(p)
            except OSError:
                pass


def probe_many(outbounds: list[dict], on_progress=None, cancel_event: threading.Event | None = None,
               max_workers: int = 6, base_port: int = 18600, speed: bool = True,
               timeout: float = 7.0, speed_timeout: float = 9.0) -> list[dict]:
    """Проверяет список outbound'ов параллельно. Возвращает список результатов в исходном порядке."""
    total = len(outbounds)
    results: list[dict] = [{"ok": False, "kbps": 0, "exit_ip": "", "err": "не проверено"} for _ in range(total)]
    q: queue.Queue = queue.Queue()
    for i, ob in enumerate(outbounds):
        q.put((i, ob))
    lock = threading.Lock()
    counters = {"done": 0, "ok": 0}

    def worker(wid: int):
        port = base_port + wid
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                idx, ob = q.get_nowait()
            except queue.Empty:
                return
            r = probe_one(ob, port, wid, cancel_event=cancel_event, speed=speed, timeout=timeout,
                          speed_timeout=speed_timeout)
            with lock:
                results[idx] = r
                counters["done"] += 1
                if r.get("ok"):
                    counters["ok"] += 1
                snap = (counters["done"], total, counters["ok"], idx)
            if on_progress is not None:
                try:
                    on_progress(snap[0], snap[1], snap[2], idx, r)
                except Exception:  # noqa: BLE001
                    pass

    threads = [threading.Thread(target=worker, args=(w,), daemon=True, name=f"probe{w}") for w in range(max(1, min(max_workers, total)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        os.rmdir(PROBE_DIR)
    except OSError:
        pass
    return results

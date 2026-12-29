"""Запуск Tor с мостом Snowflake (Tor Expert Bundle + встроенный в lyrebird Snowflake).

Tor поднимает локальный SocksPort для sing-box: весь трафик TUN-интерфейса (включая DoH-DNS)
уходит в Tor. DNS-резолвер Tor (DNSPort) не используется.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

TOR_DIR = os.path.join(ROOT, "bin", "tor")
TOR_EXE = os.path.join(TOR_DIR, "tor", "tor.exe")
LYREBIRD = os.path.join(TOR_DIR, "tor", "pluggable_transports", "lyrebird.exe")
GEOIP = os.path.join(TOR_DIR, "data", "geoip")
GEOIP6 = os.path.join(TOR_DIR, "data", "geoip6")
DATA_DIR = os.path.join(ROOT, "data", "tor")
TORRC_PATH = os.path.join(DATA_DIR, "torrc.txt")
TOR_LOG = os.path.join(DATA_DIR, "tor.log")

CREATE_NO_WINDOW = 0x08000000

# Снежинка из pt_config.json Tor Expert Bundle 16.0.4 (проверена на Пост ЛТД)
SNOWFLAKE_BRIDGE = (
    "snowflake 192.0.2.3:80 2B280B23E1107BB62ABFC40DDCC8824814F80A72 "
    "fingerprint=2B280B23E1107BB62ABFC40DDCC8824814F80A72 "
    "url=https://1098762253.rsc.cdn77.org/ "
    "fronts=app.datapacket.com,www.datapacket.com "
    "ice=stun:stun.epygi.com:3478,stun:stun.uls.co.za:3478,stun:stun.voipgate.com:3478,"
    "stun:stun.mixvoip.com:3478,stun:stun.telnyx.com:3478,stun:stun.hot-chilli.net:3478,"
    "stun:stun.fitauto.ru:3478,stun:stun.m-online.net:3478 utls-imitate=hellorandomizedalpn"
)


def _fwd(path: str) -> str:
    return os.path.abspath(path).replace("\\", "/")


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class TorManager:
    def __init__(self, socks_port: int = 9050, on_log=None, bridge_mode: str = "snowflake",
                 custom_bridges: str = ""):
        self.socks_port = socks_port
        self.on_log = on_log
        self.proc: subprocess.Popen | None = None
        self.progress = 0
        self.status = "выключен"
        self.bridge_mode = bridge_mode or "snowflake"
        self.custom_bridges = custom_bridges or ""
        self.verbose = False
        self._cancelled = threading.Event()

    def check_files(self) -> list[str]:
        return [p for p in (TOR_EXE, LYREBIRD, GEOIP, GEOIP6) if not os.path.isfile(p)]

    def _collect_bridges(self) -> tuple[list[str], list[str]]:
        """Возвращает (строки Bridge без префикса, используемые транспорты lyrebird)."""
        if self.bridge_mode == "custom":
            bridges: list[str] = []
            transports: list[str] = []
            for raw in (self.custom_bridges or "").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("bridge "):
                    line = line[7:].strip()
                if not line:
                    continue
                first = line.split()[0].lower()
                if first in ("obfs4", "webtunnel", "snowflake", "meek_lite", "meek"):
                    if first == "meek":
                        line = "meek_lite " + line[5:]
                        first = "meek_lite"
                    bridges.append(line)
                    if first not in transports:
                        transports.append(first)
                else:
                    # «ванильный» мост: host:port fingerprint
                    bridges.append(line)
            if bridges:
                return bridges, transports
        return [SNOWFLAKE_BRIDGE], ["snowflake"]

    def _write_torrc(self) -> str:
        os.makedirs(DATA_DIR, exist_ok=True)
        bridges, transports = self._collect_bridges()
        lines = [
            f"SocksPort 127.0.0.1:{self.socks_port}",
            "AvoidDiskWrites 1",
            f"Log {'info' if self.verbose else 'notice'} file {_fwd(TOR_LOG)}",
            f"DataDirectory {_fwd(os.path.join(DATA_DIR, 'data'))}",
            f"GeoIPFile {_fwd(GEOIP)}",
            f"GeoIPv6File {_fwd(GEOIP6)}",
        ]
        for tr in transports:
            lines.append(f"ClientTransportPlugin {tr} exec {_fwd(LYREBIRD)}")
        lines += ["UseBridges 1"]
        lines += [f"Bridge {b}" for b in bridges]
        lines += ["ConnectionPadding 1", ""]
        text = "\n".join(lines)
        with open(TORRC_PATH, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        if self.bridge_mode == "custom" and bridges != [SNOWFLAKE_BRIDGE]:
            return f"свои мосты ({len(bridges)} шт.)"
        return "Snowflake"

    def _emit(self, text: str):
        if self.on_log:
            try:
                self.on_log(text)
            except Exception:  # noqa: BLE001
                pass

    def start(self, timeout: float = 150.0, wait: bool = True) -> bool:
        if self.proc and self.proc.poll() is None:
            return self.progress >= 100
        missing = self.check_files()
        if missing:
            self.status = "нет файлов Tor"
            self._emit("Не найдены файлы: " + ", ".join(missing))
            return False
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            if os.path.exists(TOR_LOG):
                os.remove(TOR_LOG)
        except OSError:
            pass
        bridge_desc = self._write_torrc()
        self._cancelled.clear()
        self.progress = 0
        self.status = "запуск Tor…"
        try:
            self.proc = subprocess.Popen(
                [TOR_EXE, "-f", TORRC_PATH],
                cwd=TOR_DIR,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            self.status = f"ошибка запуска Tor: {exc}"
            self._emit(self.status)
            return False
        try:
            from winjob import assign_process
            assign_process(self.proc)
        except Exception:  # noqa: BLE001
            pass
        self._emit(f"Tor запущен (PID {self.proc.pid}), подключение через {bridge_desc}…")
        if not wait:
            return True
        return self.wait_ready(timeout)

    def wait_ready(self, timeout: float = 150.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._cancelled.is_set():
                self.status = "отменено"
                return False
            if self.proc is None or self.proc.poll() is not None:
                self.status = "Tor завершился"
                self._emit("Tor неожиданно завершился. Подробности в логе.")
                return False
            self._scan_log()
            if self.progress >= 100 and _port_open("127.0.0.1", self.socks_port):
                if self._cancelled.is_set():
                    self.status = "отменено"
                    return False
                time.sleep(0.15)
                self.status = "работает"
                self._emit(f"Tor готов: мост поднят (SOCKS5 127.0.0.1:{self.socks_port})")
                return True
            time.sleep(0.25)
        self.status = "таймаут подключения Tor"
        self._emit("Tor не успел подключиться (Snowflake иногда медленный — попробуйте ещё раз).")
        return False

    def _scan_log(self):
        if not os.path.exists(TOR_LOG):
            return
        try:
            with open(TOR_LOG, "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
        except OSError:
            return
        matches = re.findall(r"Bootstrapped (\d+)%", data)
        if matches:
            self.progress = max(self.progress, int(matches[-1]))

    def log_tail(self, max_chars: int = 4000) -> str:
        if not os.path.exists(TOR_LOG):
            return ""
        try:
            with open(TOR_LOG, "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
            lines = [ln for ln in data.splitlines() if ("[notice]" in ln or "[warn]" in ln or "[err]" in ln)]
            return "\n".join(lines)[-max_chars:]
        except OSError:
            return ""

    def stop(self) -> None:
        self._cancelled.set()
        proc = self.proc
        self.proc = None
        was_running = bool(proc and proc.poll() is None)
        if was_running and proc is not None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW, timeout=10,
                )
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        self.progress = 0
        self.status = "выключен"
        if was_running:
            self._emit("Tor остановлен")

    def is_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

"""VPN-ядро на sing-box: TUN-интерфейс, через который идёт весь трафик компьютера.

Четыре режима:
  * Tor Snowflake — TUN → локальный SOCKS5 Tor → Snowflake-мост;
  * Cloudflare Workers — TUN → VLESS over WebSocket (TLS) → Worker;
  * Свой сервер — TUN → VLESS (Reality/TLS), Hysteria2, TUIC, Trojan, Shadowsocks,
    VMess, AnyTLS из ссылки-конфигурации или подписки;
  * Обход DPI (ByeDPI) — TUN → локальный SOCKS5 ciadpi (127.0.0.1:<порт>) с обманом DPI;
    сам ciadpi исключён из TUN (правило по имени процесса).
DNS во всех режимах перехватывается sing-box (hijack-dns).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))

SINGBOX_EXE = os.path.join(ROOT, "bin", "sing-box", "sing-box.exe")
VPN_DIR = os.path.join(ROOT, "data", "vpn")
TOR_CONFIG = os.path.join(VPN_DIR, "sing-box-tor.json")
CF_CONFIG = os.path.join(VPN_DIR, "sing-box-cf.json")
LINK_CONFIG = os.path.join(VPN_DIR, "sing-box-link.json")
DPI_CONFIG = os.path.join(VPN_DIR, "sing-box-dpi.json")
SB_LOG = os.path.join(VPN_DIR, "sing-box.log")
SB_OUT = os.path.join(VPN_DIR, "sing-box-out.log")

IFACE_NAME = "BypassKit"
CREATE_NO_WINDOW = 0x08000000

PRIVATE_CIDRS = [
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "224.0.0.0/4", "fc00::/7", "fe80::/10",
]


def _fwd(path: str) -> str:
    return os.path.abspath(path).replace("\\", "/")


# DoH-серверы для DNS через VPN (ключ настройки → IP-адрес)
DOH_SERVERS = {
    "cloudflare": "1.1.1.1",
    "google": "8.8.8.8",
    "quad9": "9.9.9.9",
    "adguard": "94.140.14.14",
}
TUN_STACKS = ("mixed", "gvisor")


def _adv_of(adv: dict | None) -> dict:
    return adv if isinstance(adv, dict) else {}


def _log_level(adv: dict | None) -> str:
    return "info" if _adv_of(adv).get("log_level") == "info" else "warn"


def _doh_remote(adv: dict | None, detour: str | None = "proxy") -> dict:
    key = str(_adv_of(adv).get("doh") or "cloudflare").lower()
    server = DOH_SERVERS.get(key, "1.1.1.1")
    out = {"type": "https", "tag": "dns-remote", "server": server}
    if detour:
        out["detour"] = detour
    return out


def _tun_inbound(adv: dict | None = None) -> dict:
    # Только IPv4: если прокси-сервер (или Shadowsocks-выход) не умеет IPv6,
    # попытки приложений подключиться по IPv6 «зависают» на десятки секунд.
    # Без IPv6-адреса на TUN система сразу использует IPv4.
    a = _adv_of(adv)
    try:
        mtu = int(a.get("mtu") or 1500)
    except (TypeError, ValueError):
        mtu = 1500
    mtu = max(1280, min(1500, mtu))
    stack = a.get("stack") if a.get("stack") in TUN_STACKS else "mixed"
    strict = bool(a.get("strict", True))
    return {
        "type": "tun",
        "tag": "tun-in",
        "interface_name": IFACE_NAME,
        "address": ["172.19.0.1/30"],
        "mtu": mtu,
        "auto_route": True,
        "strict_route": strict,
        "stack": stack,
    }


def _direct_rules(adv: dict | None) -> list[dict]:
    """Правила маршрутизации «напрямую»: локальные сети + пользовательские домены/IP."""
    a = _adv_of(adv)
    rules: list[dict] = []
    doms = [d for d in (a.get("domains") or []) if d]
    if doms:
        # точное совпадение и все поддомены
        rules.append({"domain": doms, "outbound": "direct"})
        rules.append({"domain_suffix": ["." + d for d in doms], "outbound": "direct"})
    cidrs = list(PRIVATE_CIDRS)
    for c in (a.get("cidrs") or []):
        if c and c not in cidrs:
            cidrs.append(c)
    rules.append({"ip_cidr": cidrs, "outbound": "direct"})
    return rules


# Домены, которые транспорт Snowflake (lyrebird) резолвит сам до поднятия Tor:
# брокер, фронты и STUN-серверы. Их DNS идёт напрямую (мимо Tor), иначе бутстрап
# Snowflake зависит от уже работающего Tor (замкнутый круг).
BOOTSTRAP_DOMAINS = [
    "app.datapacket.com",
    "www.datapacket.com",
    "1098762253.rsc.cdn77.org",
    "stun.epygi.com",
    "stun.uls.co.za",
    "stun.voipgate.com",
    "stun.mixvoip.com",
    "stun.telnyx.com",
    "stun.hot-chilli.net",
    "stun.fitauto.ru",
    "stun.m-online.net",
]


def build_tor_config(socks_port: int, log_path: str | None = None, adv: dict | None = None) -> dict:
    """Конфиг sing-box: весь трафик (кроме локальной сети и самого Tor) → SOCKS5 Tor.

    DNS: обычные имена — DoH поверх SOCKS5-туннеля Tor (TCP, без UDP);
    домены бутстрапа Snowflake — напрямую через системный UDP-DNS (dns-direct).
    """
    return {
        "log": {"level": _log_level(adv), "output": _fwd(log_path or SB_LOG), "timestamp": True},
        "dns": {
            "servers": [
                # без detour → прямое подключение через физический интерфейс (auto_detect_interface)
                {"type": "udp", "tag": "dns-direct", "server": "1.1.1.1", "server_port": 53},
                _doh_remote(adv, "proxy"),
            ],
            "rules": [
                {"domain": BOOTSTRAP_DOMAINS, "action": "route", "server": "dns-direct"},
            ],
            "final": "dns-remote",
        },
        "inbounds": [_tun_inbound(adv)],
        "outbounds": [
            {"type": "socks", "tag": "proxy", "server": "127.0.0.1", "server_port": int(socks_port), "version": "5"},
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "rules": [
                # Tor и его транспорт не должны попадать в SOCKS5-туннель (иначе петля)
                {"process_name": ["tor.exe", "lyrebird.exe", "sing-box.exe"], "outbound": "direct"},
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *_direct_rules(adv),
            ],
            "final": "proxy",
            "auto_detect_interface": True,
            # для dial-полей без явного domain_resolver (все outbound-серверы — IP-адреса)
            "default_domain_resolver": {"server": "dns-direct"},
        },
    }


def apply_obfuscation(outbound: dict, obf: dict | None) -> dict:
    """Применяет маскировку TLS к outbound'у (не меняя исходный объект).

    obf = {"utls": "auto"|fingerprint, "fragment": "off"|"hello"|"full"}
      * utls — отпечаток браузера (uTLS) для TLS-рукопожатия; "auto" — как в конфиге;
      * fragment — "hello": дробит ClientHello (скрывает SNI от DPI),
        "full": дробит все TLS-записи (record_fragment).
    """
    obf = obf or {}
    ob = json.loads(json.dumps(outbound))
    tls = ob.get("tls")
    if not isinstance(tls, dict) or not tls.get("enabled"):
        return ob
    fp = str(obf.get("utls") or "auto").lower()
    if fp != "auto":
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    frag = str(obf.get("fragment") or "off").lower()
    if frag in ("hello", "full"):
        tls["fragment"] = True
        tls["fragment_fallback_delay"] = "500ms"
        if frag == "full":
            tls["record_fragment"] = True
    ob["tls"] = tls
    return ob


def _link_route(adv: dict | None = None) -> dict:
    return {
        "rules": [
            {"action": "sniff"},
            {"protocol": "dns", "action": "hijack-dns"},
            *_direct_rules(adv),
        ],
        "final": "proxy",
        "auto_detect_interface": True,
        "default_domain_resolver": {"server": "dns-direct"},
    }


def _link_dns(adv: dict | None = None) -> dict:
    return {
        "servers": [
            # адрес самого прокси-сервера резолвится напрямую (UDP), если он задан доменом
            {"type": "udp", "tag": "dns-direct", "server": "1.1.1.1", "server_port": 53},
            # весь остальной DNS — через DoH поверх прокси-туннеля (без утечек)
            _doh_remote(adv, "proxy"),
        ],
        "final": "dns-remote",
    }


def build_cf_config(cf_uuid: str, ws_path: str, worker_host: str, worker_ip: str,
                    log_path: str | None = None, obf: dict | None = None, adv: dict | None = None) -> dict:
    """Конфиг sing-box: TUN → VLESS over WebSocket/TLS на Worker."""
    outbound = {
        "type": "vless",
        "tag": "proxy",
        "server": worker_ip,
        "server_port": 443,
        "uuid": cf_uuid,
        "flow": "",
        "tls": {
            "enabled": True,
            "server_name": worker_host,
            "alpn": ["http/1.1"],
            "utls": {"enabled": True, "fingerprint": "chrome"},
        },
        "transport": {"type": "ws", "path": ws_path, "headers": {"Host": worker_host}},
    }
    return {
        "log": {"level": _log_level(adv), "output": _fwd(log_path or SB_LOG), "timestamp": True},
        "dns": {
            "servers": [
                _doh_remote(adv, "proxy"),
            ]
        },
        "inbounds": [_tun_inbound(adv)],
        "outbounds": [apply_obfuscation(outbound, obf), {"type": "direct", "tag": "direct"}],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *_direct_rules(adv),
            ],
            "final": "proxy",
            "auto_detect_interface": True,
        },
    }


def build_link_config(outbound: dict, log_path: str | None = None, obf: dict | None = None,
                      adv: dict | None = None) -> dict:
    """Конфиг sing-box: TUN → выбранный outbound (VLESS/Hysteria2/…/из подписки)."""
    out = apply_obfuscation(outbound, obf)
    out["tag"] = "proxy"
    return {
        "log": {"level": _log_level(adv), "output": _fwd(log_path or SB_LOG), "timestamp": True},
        "dns": _link_dns(adv),
        "inbounds": [_tun_inbound(adv)],
        "outbounds": [out, {"type": "direct", "tag": "direct"}],
        "route": _link_route(adv),
    }


def build_dpi_config(socks_port: int, log_path: str | None = None, adv: dict | None = None) -> dict:
    """Конфиг sing-box: TUN → локальный SOCKS5 ByeDPI (ciadpi) с обманом DPI.

    Трафик идёт напрямую через провайдера (без VPN-сервера), но TLS/HTTP-пакеты
    «запутываются» так, чтобы DPI не видел запрещённый домен. Сам ciadpi и sing-box
    исключены из TUN, чтобы не было петли.
    """
    return {
        "log": {"level": _log_level(adv), "output": _fwd(log_path or SB_LOG), "timestamp": True},
        "dns": _link_dns(adv),
        "inbounds": [_tun_inbound(adv)],
        "outbounds": [
            {"type": "socks", "tag": "proxy", "server": "127.0.0.1", "server_port": int(socks_port), "version": "5"},
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "rules": [
                {"process_name": ["ciadpi.exe", "sing-box.exe"], "outbound": "direct"},
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *_direct_rules(adv),
            ],
            "final": "proxy",
            "auto_detect_interface": True,
            "default_domain_resolver": {"server": "dns-direct"},
        },
    }


def resolve_ipv4(host: str) -> str:
    infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"не удалось разрешить {host}")
    return infos[0][4][0]


class SingBoxManager:
    def __init__(self, on_log=None):
        self.on_log = on_log
        self.proc: subprocess.Popen | None = None
        self.status = "выключен"
        self.mode: str | None = None
        self.log_path = SB_LOG
        self._log_file = None
        self._lock = threading.Lock()

    def _emit(self, text: str):
        if self.on_log:
            try:
                self.on_log(text)
            except Exception:  # noqa: BLE001
                pass

    def check_files(self) -> list[str]:
        return [] if os.path.isfile(SINGBOX_EXE) else [SINGBOX_EXE]

    def _start(self, config: dict, config_path: str, mode: str, timeout: float = 8.0) -> bool:
        with self._lock:
            self._stop_locked()
            if self.check_files():
                self.status = "не найден sing-box.exe"
                self._emit("Не найден bin/sing-box/sing-box.exe")
                return False
            os.makedirs(VPN_DIR, exist_ok=True)
            for p in (SB_LOG, SB_OUT):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            with open(config_path, "w", encoding="utf-8") as fh:
                json.dump(config, fh, ensure_ascii=False, indent=2)
            try:
                self._log_file = open(SB_OUT, "wb")
                proc = subprocess.Popen(
                    [SINGBOX_EXE, "run", "-c", config_path],
                    cwd=VPN_DIR,
                    stdout=self._log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                )
            except OSError as exc:
                self._close_log_locked()
                self.status = f"ошибка запуска sing-box: {exc}"
                self._emit(self.status)
                return False
            self.proc = proc
            self.mode = mode
            self.status = "запуск…"
        try:
            from winjob import assign_process
            assign_process(proc)
        except Exception:  # noqa: BLE001
            pass
        # даём ядру время создать TUN и упасть, если прав недостаточно
        wait_s = min(2.5, timeout)
        start = time.time()
        while time.time() - start < wait_s:
            if proc.poll() is not None or self.proc is not proc:
                break
            time.sleep(0.15)
        if self.proc is not proc:
            # запуск отменён/остановлен извне (stop() уже всё убрал)
            return False
        if proc.poll() is not None:
            detail = self.read_log(500).replace("\n", " | ")
            with self._lock:
                if self.proc is proc:
                    self._stop_locked()
            self.status = "sing-box завершился с ошибкой"
            self._emit("sing-box не запустился: " + detail)
            return False
        self.status = "работает"
        self._emit(f"VPN-интерфейс {IFACE_NAME} поднят (sing-box, режим {mode})")
        return True

    def start_tor(self, socks_port: int, adv: dict | None = None) -> bool:
        cfg = build_tor_config(socks_port, adv=adv)
        return self._start(cfg, TOR_CONFIG, "tor")

    def start_cf(self, cf_uuid: str, ws_path: str, worker_host: str, obf: dict | None = None,
                 adv: dict | None = None) -> bool:
        try:
            ip = resolve_ipv4(worker_host)
        except OSError as exc:
            self.status = "не удалось разрешить адрес Worker"
            self._emit(f"Не удалось разрешить {worker_host}: {exc}")
            return False
        cfg = build_cf_config(cf_uuid, ws_path, worker_host, ip, obf=obf, adv=adv)
        return self._start(cfg, CF_CONFIG, "cf")

    def start_link(self, outbound: dict, obf: dict | None = None, adv: dict | None = None) -> bool:
        cfg = build_link_config(outbound, obf=obf, adv=adv)
        return self._start(cfg, LINK_CONFIG, "link")

    def start_dpi(self, socks_port: int, adv: dict | None = None) -> bool:
        cfg = build_dpi_config(socks_port, adv=adv)
        return self._start(cfg, DPI_CONFIG, "dpi")

    def read_log(self, max_chars: int = 1200) -> str:
        for path in (SB_LOG, SB_OUT):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    data = fh.read().strip()
                if data:
                    return data[-max_chars:]
            except OSError:
                continue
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
        self._close_log_locked()
        self.status = "выключен"
        self.mode = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def is_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

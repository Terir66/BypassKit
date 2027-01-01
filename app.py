#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bypass Kit 0.2 — VPN-режим (TUN) поверх Tor Snowflake, Cloudflare Workers
или своего сервера (VLESS Reality, Hysteria2, TUIC, Trojan, Shadowsocks, VMess, AnyTLS),
а также «Обход DPI» (ByeDPI/ciadpi): способы обмана DPI для YouTube и Discord
с автопроверкой (13 хостов), автоподбором по всем способам и обновлением списка способов с GitHub.
Версия 0.2: 165 встроенных способов (NetFix Mobile, ByeDPI Manager, ByeByeDPI); рабочим считается
способ с 12+ сайтами из 13 (в т.ч. YouTube 5/6 + Discord 7/7); если при включённой проверке связи
YouTube через выбранный способ не открылся, автоматически пробуются следующие лучшие способы.

Оформление: тёмная боковая панель без логотипа, скруглённые карточки, большая круглая
кнопка подключения, плитки способов подключения и переключатели; две темы — светлая
и тёмная (кнопка в боковой панели или «Настройки» → «Оформление»). При включении
поднимается системный VPN-интерфейс BypassKit (sing-box TUN), через который идёт
весь трафик компьютера.

В «Настройках» — маскировка TLS (uTLS/фрагментация), мосты Tor и секция
«Дополнительно · глубокая настройка»: DNS через VPN (DoH), MTU/стек/strict route
TUN, маршрутизация «напрямую мимо VPN», проверка связи, автоподбор и его пороги,
таймаут Tor, подробный журнал.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import ipaddress
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import winreg
from tkinter import messagebox

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import sysproxy  # noqa: E402
import link_parser  # noqa: E402
import probe as probe_mod  # noqa: E402
import byedpi_manager as byedpi_mod  # noqa: E402
from singbox_manager import IFACE_NAME, SB_LOG, SingBoxManager  # noqa: E402
from tor_manager import TorManager  # noqa: E402
from byedpi_manager import ByeDpiManager  # noqa: E402
from cloudflare_utils import WORKER_GENERATED, generate_worker_file, new_uuid, new_ws_path, normalize_worker_host  # noqa: E402

APP_TITLE = "Обход блокировок"
VERSION = "0.2"
CONFIG_PATH = os.path.join(ROOT, "config.json")
ICON_PATH = os.path.join(ROOT, "app.ico")
DATA_DIR = os.path.join(ROOT, "data")
LINK_CACHE_FILE = os.path.join(DATA_DIR, "links_cache.txt")
LINK_CACHE_MAX = 2500000
MAX_LINK_ITEMS = 2500
CURL = shutil.which("curl") or "curl.exe"
CREATE_NO_WINDOW = 0x08000000
TASK_NAME = "BypassKit"

CHECK_HOSTS = [
    ("YouTube", "https://www.youtube.com/"),
    ("Instagram", "https://www.instagram.com/"),
    ("Telegram Web", "https://web.telegram.org/"),
    ("WhatsApp", "https://web.whatsapp.com/"),
    ("X (Twitter)", "https://x.com/"),
    ("Discord", "https://discord.com/"),
    ("Medium", "https://medium.com/"),
    ("ChatGPT", "https://chatgpt.com/"),
]

MODE_TITLES = {"tor": "Tor Snowflake", "cf": "Cloudflare Workers", "link": "Свой сервер", "dpi": "Обход DPI"}
# Обход DPI: способы (аргументы ByeDPI) обновляются с GitHub не чаще раза в 12 часов
DPI_REMOTE_TTL = 12 * 3600
DPI_SCAN_WORKERS = 6
DPI_SCAN_PORT = 18950
DPI_VERIFY_MAX_ATTEMPTS = 5   # сколько способов максимум перепробовать через VPN при проверке связи

# Публичные списки бесплатных конфигураций, проверяемых на работу в РФ (обновляются каждый час-сутки).
# Порядок важен: сначала источники с наибольшим числом рабочих и быстрых серверов — тогда «Подобрать»
# и автоподбор при запуске быстро находят быстрый сервер (ранняя остановка).
PUBLIC_MARKER = "__public__"
_IGA = "https://github.com/igareck/vpn-configs-for-russia/raw/refs/heads/main/"
_SPL = "https://github.com/splatedk-web/vless-splate-configs-country/raw/refs/heads/main/subscriptions/"
_RAD = "https://github.com/0xRadikal/Free-v2ray-Configs/raw/refs/heads/main/Tunnels/"
_SNK = "https://github.com/snakem982/proxypool/raw/refs/heads/main/source/"
PUBLIC_SOURCES = [
    ("splate: общий пул (VLESS/SS/Hysteria2)", _SPL + "vless.txt"),
    ("splate: AI (Gemini + ChatGPT)", _SPL + "ai.txt"),
    ("splate: только VLESS/Reality", _SPL + "only_vless.txt"),
    ("igareck: Shadowsocks (слабый DPI)", _IGA + "BLACK_SS_WEAK_DPI_RUS.txt"),
    ("splate: белые списки (БР)", _SPL + "whitelist.txt"),
    ("splate: Россия (RU)", _SPL + "ru.txt"),
    ("splate: Россия + YouTube", _SPL + "ru_youtube.txt"),
    ("radikal: туннели Россия", _RAD + "Russia.txt"),
    ("snakem: v2ray-2", _SNK + "v2ray-2.txt"),
    ("igareck: Reality White Lists", _IGA + "Vless-Reality-White-Lists-Rus-Mobile.txt"),
    ("igareck: VLESS для РФ", _IGA + "BLACK_VLESS_RUS.txt"),
    ("igareck: VLESS Mobile", _IGA + "BLACK_VLESS_RUS_mobile.txt"),
    ("igareck: Shadowsocks/Trojan/VMess", _IGA + "BLACK_SS+All_RUS.txt"),
]
PUBLIC_SOURCE_TITLES = [name for name, _ in PUBLIC_SOURCES]

UTLS_OPTIONS = [("auto", "Авто"), ("chrome", "Chrome"), ("firefox", "Firefox"), ("safari", "Safari"), ("randomized", "Random")]
UTLS_VALUES = {"auto", "chrome", "firefox", "safari", "edge", "randomized"}
FRAG_OPTIONS = [("off", "Выкл"), ("hello", "SNI (ClientHello)"), ("full", "Полная (все записи)")]
FRAG_VALUES = {"off", "hello", "full"}
BRIDGE_OPTIONS = [("snowflake", "Snowflake (авто)"), ("custom", "Свои мосты")]
# глубокая настройка
DOH_OPTIONS = [("cloudflare", "Cloudflare 1.1.1.1"), ("google", "Google 8.8.8.8"), ("quad9", "Quad9 9.9.9.9"), ("adguard", "AdGuard")]
DOH_VALUES = {"cloudflare", "google", "quad9", "adguard"}
MTU_OPTIONS = [("1500", "1500"), ("1400", "1400"), ("1280", "1280")]
MTU_VALUES = {"1500", "1400", "1280"}
STACK_OPTIONS = [("mixed", "mixed (рекомендуется)"), ("gvisor", "gvisor")]
STACK_VALUES = {"mixed", "gvisor"}
THEME_OPTIONS = [("light", "Светлая"), ("dark", "Тёмная")]
THEME_TITLES = {"light": "Светлая", "dark": "Тёмная"}
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z]{2,63}$")
PROTO_NAMES = {"vless": "VLESS", "vmess": "VMess", "trojan": "Trojan", "shadowsocks": "Shadowsocks",
               "hysteria2": "Hysteria2", "tuic": "TUIC", "anytls": "AnyTLS"}


def next_dpi_candidate(methods: list, results: dict, tried: list) -> tuple[int, dict] | None:
    """Следующий лучший проверенный способ обхода DPI (по YouTube, затем по числу сайтов) из ещё не пробованных."""
    tried_set = set(tried)
    best_key, best = None, None
    for i, mm in enumerate(methods):
        if mm["args"] in tried_set:
            continue
        r = results.get(mm["args"])
        if not r or not r.get("ok") or r.get("cancelled"):
            continue
        if int(r.get("total") or 0) <= 0:
            continue
        key = (int(r.get("yt") or 0), int(r.get("total") or 0), -int(r.get("ms") or 0))
        if best_key is None or key > best_key:
            best_key, best = key, (i, mm)
    return best


def split_direct_rules(text: str) -> tuple[list[str], list[str], list[str]]:
    """Разбирает список «напрямую мимо VPN»: домены и IP/CIDR через запятую, пробел или строку.

    Возвращает (domains, cidrs, bad). Домены — в нижнем регистре, без '*.' и ведущей точки.
    """
    domains: list[str] = []
    cidrs: list[str] = []
    bad: list[str] = []
    for raw in re.split(r"[\s,;]+", text or ""):
        tok = raw.strip().lower()
        if not tok or tok.startswith("#"):
            continue
        if tok.startswith("*."):
            tok = tok[2:]
        tok = tok.lstrip(".")
        if not tok:
            continue
        if "/" in tok or re.fullmatch(r"[0-9a-f:.]+", tok):
            try:
                net = ipaddress.ip_network(tok, strict=False)
                s = str(net)
                if s not in cidrs:
                    cidrs.append(s)
                continue
            except ValueError:
                if "/" in tok or ":" in tok or tok.count(".") == 3:
                    bad.append(raw.strip())
                    continue
        if _DOMAIN_RE.match(tok):
            if tok not in domains:
                domains.append(tok)
        else:
            bad.append(raw.strip())
    return domains, cidrs, bad


def local_source_ip() -> str:
    """IPv4-адрес физического интерфейса по умолчанию (вызывать до поднятия TUN).

    Нужен для запуска ciadpi с «-I <ip>»: так пакеты с обманом DPI уходят в сеть
    напрямую через физический адаптер, а не возвращаются в TUN sing-box.
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            return ip if ip and not ip.startswith("127.") else ""
        finally:
            s.close()
    except OSError:
        return ""


def load_link_cache() -> str:
    try:
        with open(LINK_CACHE_FILE, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def save_link_cache(text: str) -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(LINK_CACHE_FILE, "w", encoding="utf-8", newline="\n") as fh:
            fh.write((text or "")[:LINK_CACHE_MAX])
    except OSError:
        pass

# ---------------------------------------------------------------------------
# Палитра: светлая и тёмная темы. apply_theme() переключает глобальные цвета,
# поэтому вся отрисовка (canvas) сразу использует новую палитру при перерисовке.
# ---------------------------------------------------------------------------
THEMES = {
    "light": {
        "BG": "#F0F1F4", "CARD": "#FFFFFF", "CARD_BORDER": "#E7E8EF", "SHADOW_A": "#E4E5EC",
        "SHADOW_B": "#ECEDF2", "TEXT": "#17181E", "TEXT2": "#7E818D", "TEXT3": "#A6A8B4",
        "ACCENT": "#6063AA", "ACCENT_DARK": "#4C4F92", "ACCENT_LIGHT": "#ECEDF8", "ACCENT_SOFT": "#F4F5FC",
        "GRAD_A": "#6A6DBD", "GRAD_B": "#8A8DE3", "GREEN": "#25AE68", "AMBER": "#E39A36",
        "RED": "#D64B50", "GRAY_DOT": "#B9BCC8", "SIDEBAR_TOP": "#17162A", "SIDEBAR_BOTTOM": "#2B2A55",
        "ON_ACCENT": "#FFFFFF", "KNOB": "#FFFFFF", "ACCENT_DISABLED": "#C5C6D8", "PRIMARY_SHADOW": "#DADCEB",
        "BTN_DISABLED_BG": "#F7F8FA", "BTN_DISABLED_BORDER": "#EEF0F4", "TOGGLE_OFF": "#D5D7E1", "INPUT_BG": "#FAFAFC",
        "SEL_BG": "#DCE0F8", "LOG_TEXT": "#2B2D36", "ENTRY_DISABLED_BG": "#F5F6F9", "SOFT_BG": "#FBFBFD",
        "SOFT_DISABLED_BG": "#F8F8FA", "ARROW_OFF": "#C7C9D4", "ARROW_OFF2": "#DDDEE6", "DIVIDER": "#EFF0F4",
        "BTN_HOVER": "#EEF0F6", "SCROLL_TRACK": "#E3E4EC", "SCROLL_THUMB": "#B4B7C6", "DOT_MUTED": "#C9CBD6",
        "ACCENT_TITLE": "#4B4E92", "WARN_TEXT": "#8A5A14", "SIDEBAR_GLOW": "#34336A", "SIDEBAR_ICON": "#B4B5D6",
        "SIDEBAR_HILITE": "#FFFFFF", "SIDEBAR_STATUS_BG": "#2A2950", "SIDEBAR_MUTED": "#8586B0", "POWER_RING_OFF": "#E7E8EF",
        "POWER_RING_ON": "#E4E5F6", "POWER_FACE": "#FFFFFF", "POWER_FACE_OUTLINE": "#E3E4EC", "POWER_FACE_INNER": "#F3F4F8",
        "BUSY_A": "#7B7EC6", "BUSY_B": "#9A9DE4", "POWER_ON_OUTLINE": "#5C5FA8", "POWER_INNER_RING": "#FFFFFF",
        "POWER_GLINT": "#A9ACEC", "OK_BG": "#EAF7F0", "OK_BORDER": "#BFE5D1", "ERR_BG": "#FDF1F1",
        "ERR_BORDER": "#F3D2D3", "WARN_BG": "#FFF7EA", "WARN_BORDER": "#F2DDBC", "AMBER_TEXT": "#B9761E",
    },
    "dark": {
        "BG": "#0E0F18", "CARD": "#191B2A", "CARD_BORDER": "#2B2E44", "SHADOW_A": "#08080E",
        "SHADOW_B": "#0B0B13", "TEXT": "#F1F2F8", "TEXT2": "#9FA3B8", "TEXT3": "#70748C",
        "ACCENT": "#6266CC", "ACCENT_DARK": "#9A9EF5", "ACCENT_LIGHT": "#3C3F6B", "ACCENT_SOFT": "#232645",
        "GRAD_A": "#6669C8", "GRAD_B": "#8E91EC", "GREEN": "#3CD38A", "AMBER": "#F0AE4E",
        "RED": "#F26A70", "GRAY_DOT": "#5A5E78", "SIDEBAR_TOP": "#090A12", "SIDEBAR_BOTTOM": "#17183A",
        "ON_ACCENT": "#FFFFFF", "KNOB": "#FFFFFF", "ACCENT_DISABLED": "#3B3E5C", "PRIMARY_SHADOW": "#0C0D18",
        "BTN_DISABLED_BG": "#1D1F30", "BTN_DISABLED_BORDER": "#272A3E", "TOGGLE_OFF": "#3E4159", "INPUT_BG": "#12131F",
        "SEL_BG": "#303461", "LOG_TEXT": "#D9DCEC", "ENTRY_DISABLED_BG": "#141522", "SOFT_BG": "#1E2033",
        "SOFT_DISABLED_BG": "#1B1D2C", "ARROW_OFF": "#4E526E", "ARROW_OFF2": "#34374D", "DIVIDER": "#272A3E",
        "BTN_HOVER": "#2B2E45", "SCROLL_TRACK": "#262940", "SCROLL_THUMB": "#4C5070", "DOT_MUTED": "#4E526C",
        "ACCENT_TITLE": "#B0B4FF", "WARN_TEXT": "#F0B45C", "SIDEBAR_GLOW": "#22234E", "SIDEBAR_ICON": "#B7BAE0",
        "SIDEBAR_HILITE": "#FFFFFF", "SIDEBAR_STATUS_BG": "#1C1D42", "SIDEBAR_MUTED": "#8083AD", "POWER_RING_OFF": "#262940",
        "POWER_RING_ON": "#2A2D55", "POWER_FACE": "#1E2035", "POWER_FACE_OUTLINE": "#333652", "POWER_FACE_INNER": "#282B44",
        "BUSY_A": "#7B7FE0", "BUSY_B": "#A0A3F5", "POWER_ON_OUTLINE": "#B9BCFF", "POWER_INNER_RING": "#E9EAFF",
        "POWER_GLINT": "#C6C8FF", "OK_BG": "#143327", "OK_BORDER": "#1F5C44", "ERR_BG": "#3A1E25",
        "ERR_BORDER": "#6E3039", "WARN_BG": "#372B16", "WARN_BORDER": "#614A24", "AMBER_TEXT": "#F2B75C",
    },
}
THEME = "light"


def apply_theme(name: str) -> str:
    """Применяет тему ('light' | 'dark'): обновляет глобальные цвета палитры."""
    global THEME
    if name not in THEMES:
        name = "light"
    THEME = name
    g = globals()
    for key, value in THEMES[name].items():
        g[key] = value
    return name


apply_theme("light")


# ---------------------------------------------------------------------------
# Конфигурация и права
# ---------------------------------------------------------------------------

def default_config() -> dict:
    return {
        "uuid": "",
        "ws_path": "",
        "worker_url": "",
        "mode": "tor",
        "tor_socks": 9050,
        "auto_connect": False,
        # свой сервер / подписка
        "link_source": "manual",     # manual — ссылка/подписка в поле, public — публичные списки РФ
        "link_uri": "",
        "link_selected": 0,
        "auto_probe": True,          # при запуске в режиме «Публичные» сразу подбирать лучший сервер
        # маскировка пакетов
        "obf_utls": "auto",          # auto | chrome | firefox | safari | edge | randomized
        "obf_fragment": "off",       # off | hello | full
        # мост Tor
        "tor_bridge_mode": "snowflake",
        "tor_bridges": "",
        # глубокая настройка
        "doh": "cloudflare",         # cloudflare | google | quad9 | adguard — DoH для DNS через VPN
        "tun_mtu": 1500,             # 1280 | 1400 | 1500
        "tun_stack": "mixed",        # mixed | gvisor
        "strict_route": True,        # защита от утечек мимо VPN
        "direct_bypass": "",         # домены/IP, которые идут напрямую (мимо VPN)
        "verify_after_connect": True,
        "probe_stop_count": 5,       # ранняя остановка подбора: после N рабочих серверов (0 — не останавливать)
        "probe_min_mbps": 15,        # ... со скоростью не ниже X Мбит/с
        "tor_timeout": 150,          # ожидание подключения Tor, сек
        "verbose_log": False,        # подробный журнал (sing-box info, Tor info)
        # обход DPI (ByeDPI / ciadpi): способы для YouTube и Discord
        "dpi_method": "",            # выбранный способ — строка аргументов ciadpi
        "dpi_method_name": "",       # его название (для журнала и подписи)
        "dpi_user_methods": [],      # свои способы: [{"name": ..., "args": ...}]
        "dpi_port": 1088,            # локальный SOCKS5-порт ciadpi
        # оформление
        "theme": "light",            # light | dark — тема интерфейса
    }


def load_config() -> dict:
    cfg = default_config()
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict):
                for key in cfg:
                    if key in saved:
                        cfg[key] = saved[key]
        except Exception:  # noqa: BLE001
            pass
    changed = False
    if not cfg.get("uuid"):
        cfg["uuid"] = new_uuid()
        changed = True
    if not cfg.get("ws_path"):
        cfg["ws_path"] = new_ws_path()
        changed = True
    try:
        port = int(cfg.get("tor_socks", 9050))
        if not (1024 <= port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        cfg["tor_socks"] = 9050
        changed = True
    if cfg.get("mode") not in ("tor", "cf", "link", "dpi"):
        cfg["mode"] = "tor"
    if cfg.get("theme") not in THEMES:
        cfg["theme"] = "light"
    cfg["auto_probe"] = bool(cfg.get("auto_probe", True))
    if cfg.get("link_source") not in ("manual", "public"):
        cfg["link_source"] = "manual"
    try:
        cfg["link_selected"] = max(0, int(cfg.get("link_selected", 0)))
    except (TypeError, ValueError):
        cfg["link_selected"] = 0
    if cfg.get("obf_utls") not in UTLS_VALUES:
        cfg["obf_utls"] = "auto"
    if cfg.get("obf_fragment") not in FRAG_VALUES:
        cfg["obf_fragment"] = "off"
    if cfg.get("tor_bridge_mode") not in ("snowflake", "custom"):
        cfg["tor_bridge_mode"] = "snowflake"
    for key in ("link_uri", "tor_bridges", "worker_url", "direct_bypass"):
        if not isinstance(cfg.get(key), str):
            cfg[key] = ""
    if cfg.get("doh") not in DOH_VALUES:
        cfg["doh"] = "cloudflare"
    try:
        mtu = int(cfg.get("tun_mtu", 1500))
        cfg["tun_mtu"] = mtu if str(mtu) in MTU_VALUES else 1500
    except (TypeError, ValueError):
        cfg["tun_mtu"] = 1500
    if cfg.get("tun_stack") not in STACK_VALUES:
        cfg["tun_stack"] = "mixed"
    cfg["strict_route"] = bool(cfg.get("strict_route", True))
    cfg["verify_after_connect"] = bool(cfg.get("verify_after_connect", True))
    cfg["verbose_log"] = bool(cfg.get("verbose_log", False))
    for key, default, lo, hi in (("probe_stop_count", 5, 0, 50), ("probe_min_mbps", 15, 0, 1000), ("tor_timeout", 150, 20, 900),
                                 ("dpi_port", 1088, 1024, 65535)):
        try:
            val = int(cfg.get(key, default))
        except (TypeError, ValueError):
            val = default
        cfg[key] = max(lo, min(hi, val))
    for key in ("dpi_method", "dpi_method_name"):
        if not isinstance(cfg.get(key), str):
            cfg[key] = ""
    norm_dpi = byedpi_mod.normalize_args(cfg.get("dpi_method", ""))
    cfg["dpi_method"] = norm_dpi or ""
    # свои способы обхода DPI: только корректные команды, без дублей
    clean_user: list[dict] = []
    seen_dpi: set[str] = set()
    raw_user = cfg.get("dpi_user_methods")
    if isinstance(raw_user, list):
        for item in raw_user:
            if len(clean_user) >= byedpi_mod.MAX_USER_METHODS:
                break
            if not isinstance(item, dict):
                continue
            norm = byedpi_mod.normalize_args(item.get("args", ""))
            if not norm or norm in seen_dpi:
                continue
            seen_dpi.add(norm)
            name = " ".join(str(item.get("name") or "").split())[:50] or f"Свой способ {len(clean_user) + 1}"
            clean_user.append({"name": name, "args": norm})
    if raw_user != clean_user:
        cfg["dpi_user_methods"] = clean_user
    cfg.pop("link_cache", None)
    if changed:
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def is_admin() -> bool:
    if os.environ.get("BYPASSKIT_ASSUME_ADMIN") == "1":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Автозапуск (Планировщик задач, чтобы VPN стартовал без запроса UAC)
# ---------------------------------------------------------------------------

def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{os.path.abspath(sys.executable)}"'
    pythonw = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else os.path.abspath(sys.executable)
    return f'"{exe}" "{os.path.join(ROOT, "app.py")}"'


def autostart_enabled() -> bool:
    try:
        res = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=CREATE_NO_WINDOW, timeout=10)
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def set_autostart(enable: bool) -> None:
    # подчищаем старую запись автозагрузки из версии 2.0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, TASK_NAME)
    except OSError:
        pass
    if enable:
        res = subprocess.run(
            ["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/TR", _autostart_command(),
             "/SC", "ONLOGON", "/RL", "HIGHEST"],
            capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=15,
        )
        if res.returncode != 0:
            text = (res.stderr or res.stdout or b"").decode("cp866", "replace").strip()
            raise OSError(text or "schtasks завершился с ошибкой")
    else:
        subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=15)


# ---------------------------------------------------------------------------
# Проверки через TUN (обычный curl, без прокси)
# ---------------------------------------------------------------------------

def curl_direct(url: str, timeout: int = 15, code_only: bool = True):
    t0 = time.time()
    args = [CURL, "-sS", "--ssl-no-revoke", "--max-time", str(timeout)]
    if code_only:
        args += ["-o", "NUL", "-w", "%{http_code}"]
    args.append(url)
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace",
                             creationflags=CREATE_NO_WINDOW)
        out = (res.stdout or "").strip()
        if code_only:
            code = out or "000"
            err = ""
            if res.returncode != 0:
                lines = (res.stderr or "").strip().splitlines()
                err = lines[-1] if lines else f"curl exit {res.returncode}"
            return code, round(time.time() - t0, 2), err
        return ("200" if res.returncode == 0 else "000"), round(time.time() - t0, 2), out
    except Exception as exc:  # noqa: BLE001
        return "000", round(time.time() - t0, 2), str(exc)


# ---------------------------------------------------------------------------
# Векторная графика (Canvas)
# ---------------------------------------------------------------------------

def _rgb(color: str):
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _lerp_hex(a: str, b: str, t: float) -> str:
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return "#%02x%02x%02x" % (int(ra + (rb - ra) * t + 0.5), int(ga + (gb - ga) * t + 0.5), int(ba + (bb - ba) * t + 0.5))


def _rr_points(x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 7):
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = []
    if r <= 0.5:
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    for cx, cy, a0, a1 in ((x1 + r, y1 + r, 180, 270), (x2 - r, y1 + r, 270, 360),
                           (x2 - r, y2 - r, 0, 90), (x1 + r, y2 - r, 90, 180)):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# ---------------------------------------------------------------------------
# Приложение
# ---------------------------------------------------------------------------

class BypassApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        # тема оформления применяется до создания виджетов (глобальные цвета палитры)
        self.theme = apply_theme(self.cfg.get("theme", "light"))
        self.events: queue.Queue = queue.Queue()
        self.tor = TorManager(socks_port=int(self.cfg["tor_socks"]),
                              on_log=lambda s: self.events.put(("log", s)),
                              bridge_mode=self.cfg["tor_bridge_mode"],
                              custom_bridges=self.cfg["tor_bridges"])
        self.singbox = SingBoxManager(on_log=lambda s: self.events.put(("log", s)))
        self.byedpi = ByeDpiManager(on_log=lambda s: self.events.put(("log", s)))
        self.active_mode: str | None = None
        self.busy = False
        self.busy_mode: str | None = None
        self.selected_mode: str = self.cfg.get("mode", "tor")
        self.ip_text = "—"
        self.checking = False
        self.check_text = ""
        self._check_good: bool | None = None
        self.saved_text = ""
        self.worker_code = generate_worker_file(self.cfg["uuid"], self.cfg["ws_path"])
        self._closing = False
        self._cancel_event = threading.Event()
        self._last_visual = None
        self._active_page = "conn"
        self._dot_color = GRAY_DOT
        self._redraw_job = None
        self._sidebar_job = None
        self._saved_job = None
        self._fonts: dict = {}
        self.admin = is_admin()

        # --- «Свой сервер»: ссылка/подписка, выбранный сервер, подбор
        self.link_items: list[dict] = []
        self.link_selected = 0
        self.link_source = self.cfg.get("link_source", "manual")
        self.link_loading = False
        self.link_error = ""
        self._link_seq = 0
        self._link_parse_job = None
        self._link_var_internal = False
        self._link_fetched_for = ""
        self.probing = False
        self.probe_done = 0
        self.probe_total = 0
        self.probe_ok = 0
        self._probe_seq = 0
        self._probe_cancel = threading.Event()

        # --- «Обход DPI» (ByeDPI): способы, результаты проверки, подбор и обновление с GitHub
        self.dpi_methods: list[dict] = []
        self.dpi_selected = 0
        self.dpi_results: dict[str, dict] = {}       # args → {ok, yt, dc, total, ms, err, ts}
        self.dpi_cache: dict = {"ts": 0.0, "items": []}
        self.dpi_scanning = False
        self.dpi_scan_single = False
        self._dpi_scan_auto = False
        self.dpi_progress = 0
        self.dpi_total = 0
        self.dpi_checking_name = ""
        self._dpi_best: tuple | None = None          # (total, -ms, idx, res)
        self._dpi_run_idx: list[int] = []            # индексы способов, проверенных в текущем запуске
        self.dpi_remote_loading = False
        self._dpi_seq = 0
        self._dpi_remote_seq = 0
        self._dpi_cancel = threading.Event()
        self._dpi_auto_done = False

        # --- маскировка, мост Tor и глубокая настройка (в настройках — до нажатия «Сохранить»)
        self.sel_utls = self.cfg["obf_utls"]
        self.sel_fragment = self.cfg["obf_fragment"]
        self.sel_bridge_mode = self.cfg["tor_bridge_mode"]
        self.sel_doh = self.cfg["doh"]
        self.sel_mtu = str(self.cfg["tun_mtu"])
        self.sel_stack = self.cfg["tun_stack"]
        self._startup_autoprobe = bool(self.cfg.get("auto_probe", True))

        # --- прокрутка страницы настроек
        self._set_scroll = 0
        self._set_content_h = 0

        fams = set(tkfont.families(root))
        self._fam = "Segoe UI" if "Segoe UI" in fams else "Arial"
        self._fam_sb = "Segoe UI Semibold" if "Segoe UI Semibold" in fams else self._fam
        self._fam_mono = "Consolas" if "Consolas" in fams else "Courier New"

        root.title(APP_TITLE)
        root.configure(bg=BG)
        root.geometry("1000x680")
        root.minsize(900, 680)
        try:
            if os.path.isfile(ICON_PATH):
                root.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass

        self.auto_var = tk.BooleanVar(value=bool(self.cfg.get("auto_connect", False)))
        self.autostart_var = tk.BooleanVar(value=autostart_enabled())
        self.socks_var = tk.StringVar(value=str(self.cfg["tor_socks"]))
        self.worker_var = tk.StringVar(value=self.cfg.get("worker_url", ""))
        self.worker_var.trace_add("write", lambda *_: self._save_worker_url())
        self.link_var = tk.StringVar(value="")
        self.link_var.trace_add("write", self._on_link_var_write)
        # глубокая настройка
        self.strict_var = tk.BooleanVar(value=bool(self.cfg.get("strict_route", True)))
        self.verify_var = tk.BooleanVar(value=bool(self.cfg.get("verify_after_connect", True)))
        self.auto_probe_var = tk.BooleanVar(value=bool(self.cfg.get("auto_probe", True)))
        self.verbose_var = tk.BooleanVar(value=bool(self.cfg.get("verbose_log", False)))
        self.probe_count_var = tk.StringVar(value=str(self.cfg.get("probe_stop_count", 5)))
        self.probe_mbps_var = tk.StringVar(value=str(self.cfg.get("probe_min_mbps", 15)))
        self.tor_timeout_var = tk.StringVar(value=str(self.cfg.get("tor_timeout", 150)))

        self._build_ui()
        self._init_links()
        self._init_dpi()
        self._style_native_widgets()

        # если предыдущая версия оставила включённым системный прокси на наш локальный порт — выключаем
        self._cleanup_legacy_proxy()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(70, self._drain_events)
        root.after(200, self._tick)
        root.after(60, lambda: self._refresh_status(force=True))
        self._center()
        self._append_log(f"{APP_TITLE} {VERSION} запущен.")
        if not self.admin:
            self._append_log("Нет прав администратора: VPN-интерфейс не может быть создан. Запустите BypassKit.exe и подтвердите UAC.")
        if self.cfg.get("auto_connect"):
            root.after(500, self._auto_connect)
        else:
            # автоматическая проверка выбранного способа обхода DPI (если открыт этот режим)
            root.after(900, self._maybe_dpi_autocheck)

    # ------------------------------------------------------------------ шрифты
    def _font(self, size: float, weight: str = "normal", mono: bool = False):
        px = -int(round(size))
        if mono:
            return (self._fam_mono, px)
        if weight == "semibold":
            return (self._fam_sb, px)
        if weight == "bold":
            return (self._fam, px, "bold")
        return (self._fam, px)

    def _measure(self, text: str, font) -> int:
        f = self._fonts.get(font)
        if f is None:
            f = tkfont.Font(root=self.root, font=font)
            self._fonts[font] = f
        return int(f.measure(text))

    # ------------------------------------------------------------- примитивы
    def _rr(self, cv: tk.Canvas, x1, y1, x2, y2, r, fill, outline="", width=1, tags=()):
        flat = [c for p in _rr_points(x1, y1, x2, y2, r) for c in p]
        return cv.create_polygon(flat, fill=fill, outline=outline, width=width, joinstyle="round", tags=tags)

    def _card(self, cv: tk.Canvas, x1, y1, x2, y2, r=20, fill=None, shadow=True, tags=()):
        fill = CARD if fill is None else fill      # берём цвет темы в момент отрисовки, а не при определении функции
        if shadow:
            self._rr(cv, x1 + 1, y1 + 5, x2 - 1, y2 + 5, r, SHADOW_B, tags=tags)
            self._rr(cv, x1 + 2, y1 + 3, x2 - 2, y2 + 3, r, SHADOW_A, tags=tags)
        return self._rr(cv, x1, y1, x2, y2, r, fill, outline=CARD_BORDER, width=1, tags=tags)

    def _bind_click(self, cv: tk.Canvas, tag: str, command, cursor: bool = True, enabled: bool = True):
        if enabled:
            if cursor:
                cv.tag_bind(tag, "<Enter>", lambda e, c=cv: c.configure(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda e, c=cv: c.configure(cursor=""))
            cv.tag_bind(tag, "<Button-1>", lambda e, cmd=command: cmd())

    def _pill_button(self, cv: tk.Canvas, x: float, y_mid: float, text: str, tag: str, command,
                     style: str = "secondary", enabled: bool = True, h: int = 36, font_size: float = 11.5,
                     pad_x: int = 18, min_w: int = 0) -> float:
        f = self._font(font_size, "semibold")
        w = max(min_w, self._measure(text, f) + pad_x * 2)
        x1, x2, y1, y2 = x, x + w, y_mid - h / 2, y_mid + h / 2
        if style == "primary":
            fill = ACCENT if enabled else ACCENT_DISABLED
            outline, fg = "", ON_ACCENT
            if enabled:
                self._rr(cv, x1, y1 + 2, x2, y2 + 2, h / 2, PRIMARY_SHADOW, tags=(tag,))
        else:
            fill = CARD if enabled else BTN_DISABLED_BG
            outline = CARD_BORDER if enabled else BTN_DISABLED_BORDER
            fg = TEXT if enabled else TEXT3
        self._rr(cv, x1, y1, x2, y2, h / 2, fill, outline=outline, width=1, tags=(tag,))
        cv.create_text((x1 + x2) / 2, y_mid, text=text, font=f, fill=fg, tags=(tag,))
        self._bind_click(cv, tag, command, enabled=enabled)
        return w

    def _toggle(self, cv: tk.Canvas, x: float, y_mid: float, on: bool, tag: str, command):
        w, h = 48, 27
        x1, x2, y1, y2 = x, x + w, y_mid - h / 2, y_mid + h / 2
        fill = ACCENT if on else TOGGLE_OFF
        self._rr(cv, x1, y1, x2, y2, h / 2, fill, tags=(tag,))
        kx = x2 - h / 2 if on else x1 + h / 2
        cv.create_oval(kx - 10.5, y_mid - 10.5, kx + 10.5, y_mid + 10.5, fill=KNOB, outline="", tags=(tag,))
        self._bind_click(cv, tag, command)

    def _gradient_circle(self, cv: tk.Canvas, cx: float, cy: float, r: float, top: str, bottom: str, tags=()):
        n = max(2, int(r * 2))
        for i in range(n):
            y = cy - r + i + 0.5
            hw = math.sqrt(max(0.0, r * r - (y - cy) ** 2))
            if hw < 0.4:
                continue
            cv.create_line(cx - hw, y, cx + hw, y, fill=_lerp_hex(top, bottom, i / (n - 1)), width=1, tags=tags)

    def _power_glyph(self, cv: tk.Canvas, cx: float, cy: float, r: float, color: str, width: float, tags=()):
        cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=120, extent=300, style="arc",
                      outline=color, width=width, tags=tags)
        for ang in (120, 60):
            a = math.radians(ang)
            ex, ey = cx + r * math.cos(a), cy - r * math.sin(a)
            cv.create_oval(ex - width / 2, ey - width / 2, ex + width / 2, ey + width / 2,
                           fill=color, outline="", tags=tags)
        cv.create_line(cx, cy - r - width * 0.25, cx, cy - r * 0.08, fill=color, width=width,
                       capstyle="round", tags=tags)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(1, weight=1)

        self.sidebar = tk.Canvas(self.root, width=78, highlightthickness=0, bd=0, bg=SIDEBAR_TOP)
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.bind("<Configure>", lambda e: self._sidebar_resized())

        self.main = tk.Frame(self.root, bg=BG, highlightthickness=0, bd=0)
        self.main.grid(row=0, column=1, sticky="nsew")
        self.main.grid_rowconfigure(0, weight=1)
        self.main.grid_columnconfigure(0, weight=1)

        self.page_conn = tk.Canvas(self.main, bg=BG, highlightthickness=0, bd=0)
        self.page_set = tk.Canvas(self.main, bg=BG, highlightthickness=0, bd=0)
        self.page_log = tk.Canvas(self.main, bg=BG, highlightthickness=0, bd=0)
        for key, cv in (("conn", self.page_conn), ("settings", self.page_set), ("log", self.page_log)):
            cv.grid(row=0, column=0, sticky="nsew")
            cv.bind("<Configure>", lambda e, k=key: self._page_resized(k))
        self._raise_canvas(self.page_conn)

        # --- элементы ввода (живут как нативные виджеты внутри канваса)
        self.worker_box, self.worker_entry = self._make_entry_box(
            self.page_conn, self.worker_var, placeholder="https://имя.аккаунт.workers.dev")
        self.link_box, self.link_entry = self._make_entry_box(
            self.page_conn, self.link_var,
            placeholder="vless://…  ·  hysteria2://…  ·  ss://…  ·  https://…/sub")
        self.socks_box, self.socks_entry = self._make_entry_box(self.page_set, self.socks_var, justify="center")
        self.probe_count_box, self.probe_count_entry = self._make_entry_box(self.page_set, self.probe_count_var, justify="center")
        self.probe_mbps_box, self.probe_mbps_entry = self._make_entry_box(self.page_set, self.probe_mbps_var, justify="center")
        self.tor_timeout_box, self.tor_timeout_entry = self._make_entry_box(self.page_set, self.tor_timeout_var, justify="center")

        # --- поле «свои мосты Tor» (на странице настроек)
        self.bridges_box = tk.Frame(self.page_set, bg=INPUT_BG, highlightthickness=0, bd=0,
                                    highlightbackground=CARD_BORDER, highlightcolor=ACCENT)
        self.bridges_text = tk.Text(self.bridges_box, height=3, wrap="word", font=(self._fam_mono, -11),
                                    bg=INPUT_BG, fg=TEXT, relief="flat", bd=0, highlightthickness=0, padx=9, pady=7,
                                    insertbackground=ACCENT, selectbackground=SEL_BG, selectforeground=TEXT)
        self.bridges_text.pack(fill="both", expand=True)
        self.bridges_text.insert("1.0", self.cfg.get("tor_bridges", ""))
        self.bridges_ph = tk.Label(self.bridges_box, bg=INPUT_BG, fg=TEXT3, font=(self._fam_mono, -11), anchor="nw",
                                   justify="left", bd=0, padx=0, pady=0,
                                   text="obfs4 1.2.3.4:443 AAAA… cert=… iat-mode=0\nwebtunnel https://… AAAA… url=https://…\n(или snowflake … — по одной строке)")
        self.bridges_ph.bind("<Button-1>", lambda e: self.bridges_text.focus_set())
        self.bridges_text.bind("<KeyRelease>", lambda e: self._sync_bridges_placeholder(), add="+")
        self.bridges_text.bind("<FocusIn>", lambda e: self.root.after(10, self._sync_bridges_placeholder), add="+")
        self.bridges_text.bind("<FocusOut>", lambda e: self.root.after(10, self._sync_bridges_placeholder), add="+")
        self._sync_bridges_placeholder()

        # --- поле «напрямую мимо VPN» (глубокая настройка)
        self.direct_box = tk.Frame(self.page_set, bg=INPUT_BG, highlightthickness=0, bd=0)
        self.direct_text = tk.Text(self.direct_box, height=3, wrap="word", font=(self._fam_mono, -11),
                                   bg=INPUT_BG, fg=TEXT, relief="flat", bd=0, highlightthickness=0, padx=9, pady=7,
                                   insertbackground=ACCENT, selectbackground=SEL_BG, selectforeground=TEXT)
        self.direct_text.pack(fill="both", expand=True)
        self.direct_text.insert("1.0", self.cfg.get("direct_bypass", ""))
        self.direct_ph = tk.Label(self.direct_box, bg=INPUT_BG, fg=TEXT3, font=(self._fam_mono, -11), anchor="nw",
                                  justify="left", bd=0, padx=0, pady=0,
                                  text="gosuslugi.ru, sberbank.ru, mos.ru\n10.0.0.0/8, 192.168.0.0/16\n(через запятую или с новой строки)")
        self.direct_ph.bind("<Button-1>", lambda e: self.direct_text.focus_set())
        self.direct_text.bind("<KeyRelease>", lambda e: self._sync_direct_placeholder(), add="+")
        self.direct_text.bind("<FocusIn>", lambda e: self.root.after(10, self._sync_direct_placeholder), add="+")
        self.direct_text.bind("<FocusOut>", lambda e: self.root.after(10, self._sync_direct_placeholder), add="+")
        self._sync_direct_placeholder()

        # --- журнал
        self.log_box = tk.Text(self.page_log, wrap="word", font=(self._fam_mono, -12), bg=CARD, fg=LOG_TEXT,
                               relief="flat", bd=0, highlightthickness=0, padx=4, pady=4, state="disabled",
                               insertbackground=TEXT, selectbackground=SEL_BG, selectforeground=TEXT,
                               spacing1=2, spacing2=1)
        self.log_box.bind("<MouseWheel>", self._on_log_wheel)
        self.page_set.bind("<MouseWheel>", self._on_settings_wheel)

        self._sidebar_resized()
        self._refresh_status(force=True)

    def _sync_bridges_placeholder(self):
        try:
            empty = not self.bridges_text.get("1.0", "end-1c").strip()
            focused = self.root.focus_get() is self.bridges_text
            if empty and not focused:
                self.bridges_ph.place(x=11, y=8, anchor="nw")
            else:
                self.bridges_ph.place_forget()
        except Exception:  # noqa: BLE001
            pass

    def _sync_direct_placeholder(self):
        try:
            empty = not self.direct_text.get("1.0", "end-1c").strip()
            focused = self.root.focus_get() is self.direct_text
            if empty and not focused:
                self.direct_ph.place(x=11, y=8, anchor="nw")
            else:
                self.direct_ph.place_forget()
        except Exception:  # noqa: BLE001
            pass

    def _on_settings_wheel(self, event):
        if self._active_page != "settings":
            return
        h = int(self.page_set.winfo_height())
        if self._set_content_h <= h:
            return
        self._scroll_settings_by(-int(event.delta / 120) * 54)
        return "break"

    def _scroll_settings_by(self, delta: int):
        h = int(self.page_set.winfo_height())
        max_off = max(0, self._set_content_h - h)
        new_off = max(0, min(max_off, self._set_scroll + delta))
        if new_off == self._set_scroll:
            return
        self._set_scroll = new_off
        region = max(self._set_content_h, h)
        try:
            self.page_set.yview_moveto(new_off / region)
        except tk.TclError:
            pass
        self._draw_settings_scrollbar()

    def _make_entry_box(self, parent: tk.Canvas, var: tk.StringVar, justify: str = "left", placeholder: str = ""):
        box = tk.Frame(parent, bg=CARD, highlightthickness=0, bd=0)
        ent = tk.Entry(box, textvariable=var, relief="flat", bd=0, bg=CARD, fg=TEXT, insertbackground=ACCENT,
                       font=(self._fam, -13), justify=justify, highlightthickness=0, selectbackground=SEL_BG,
                       selectforeground=TEXT, disabledbackground=ENTRY_DISABLED_BG, disabledforeground=TEXT3)
        ent.pack(fill="both", expand=True, padx=11, pady=4)
        if placeholder:
            ph = tk.Label(box, text=placeholder, bg=CARD, fg=TEXT3, font=(self._fam, -13), anchor="w", bd=0, padx=0, pady=0)

            def sync(*_):
                try:
                    cur_bg = box.cget("bg")
                    if ph.cget("bg") != cur_bg:
                        ph.configure(bg=cur_bg)
                    if var.get() == "" and self.root.focus_get() is not ent:
                        ph.place(x=12, rely=0.5, anchor="w")
                    else:
                        ph.place_forget()
                except Exception:  # noqa: BLE001
                    pass

            ph.bind("<Button-1>", lambda e: ent.focus_set())
            var.trace_add("write", sync)
            ent.bind("<FocusIn>", lambda e: (ph.place_forget(), sync()), add="+")
            ent.bind("<FocusOut>", lambda e: sync(), add="+")
            box._placeholder_sync = sync  # type: ignore[attr-defined]
            box._ph_label = ph  # type: ignore[attr-defined]
        return box, ent

    def _on_log_wheel(self, event):
        try:
            self.log_box.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass
        return "break"

    # ------------------------------------------------------------------ тема
    def _style_entry_box(self, box: tk.Frame, ent: tk.Entry):
        disabled = str(ent.cget("state")) == "disabled"
        bg = ENTRY_DISABLED_BG if disabled else CARD
        box.configure(bg=bg)
        ent.configure(bg=bg, fg=TEXT, insertbackground=ACCENT, selectbackground=SEL_BG, selectforeground=TEXT,
                      disabledbackground=ENTRY_DISABLED_BG, disabledforeground=TEXT3)
        sync = getattr(box, "_placeholder_sync", None)
        if sync is not None:
            self.root.after_idle(sync)

    def _style_native_widgets(self):
        """Перекрашивает нативные виджеты (Entry/Text/Label/Frame) под текущую тему."""
        try:
            self.root.configure(bg=BG)
            self.main.configure(bg=BG)
            self.page_conn.configure(bg=BG)
            self.page_set.configure(bg=BG)
            self.page_log.configure(bg=BG)
            self.sidebar.configure(bg=SIDEBAR_TOP)
            for box, ent in ((self.worker_box, self.worker_entry), (self.link_box, self.link_entry),
                             (self.socks_box, self.socks_entry), (self.probe_count_box, self.probe_count_entry),
                             (self.probe_mbps_box, self.probe_mbps_entry), (self.tor_timeout_box, self.tor_timeout_entry)):
                self._style_entry_box(box, ent)
            for frame, txt, ph in ((self.bridges_box, self.bridges_text, self.bridges_ph),
                                   (self.direct_box, self.direct_text, self.direct_ph)):
                frame.configure(bg=INPUT_BG)
                txt.configure(bg=INPUT_BG, fg=TEXT, insertbackground=ACCENT, selectbackground=SEL_BG, selectforeground=TEXT)
                ph.configure(bg=INPUT_BG, fg=TEXT3)
            self.log_box.configure(bg=CARD, fg=LOG_TEXT, insertbackground=ACCENT, selectbackground=SEL_BG, selectforeground=TEXT)
        except tk.TclError:
            pass

    def _set_theme(self, name: str):
        if name not in THEMES or name == self.theme:
            return
        self.theme = apply_theme(name)
        self.cfg["theme"] = self.theme
        save_config(self.cfg)
        self._style_native_widgets()
        self._append_log(f"Тема оформления: {THEME_TITLES.get(self.theme, self.theme)}.")
        self._refresh_status(force=True)

    def _toggle_theme(self):
        self._set_theme("dark" if self.theme == "light" else "light")

    def _center(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        x = (self.root.winfo_screenwidth() - w) // 2
        y = max(0, (self.root.winfo_screenheight() - h) // 2 - 24)
        self.root.geometry(f"+{max(0, x)}+{y}")

    def _cleanup_legacy_proxy(self):
        try:
            st = sysproxy.get_state()
            server = str(st.get("ProxyServer") or "").strip().lower()
            if int(st.get("ProxyEnable") or 0) == 1 and server in ("127.0.0.1:8118", "127.0.0.1:10809", "127.0.0.1:1080"):
                sysproxy.disable()
                self._append_log("Отключён системный прокси, оставшийся от предыдущей версии.")
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------- перерисовка при resize
    def _sidebar_resized(self):
        if self._sidebar_job is not None:
            try:
                self.root.after_cancel(self._sidebar_job)
            except Exception:  # noqa: BLE001
                pass
        self._sidebar_job = self.root.after(15, self._draw_sidebar)

    def _page_resized(self, key: str):
        if key != self._active_page:
            return
        if self._redraw_job is not None:
            try:
                self.root.after_cancel(self._redraw_job)
            except Exception:  # noqa: BLE001
                pass
        self._redraw_job = self.root.after(15, self._force_redraw)

    def _force_redraw(self):
        self._redraw_job = None
        self._refresh_status(force=True)

    def _raise_canvas(self, cv: tk.Canvas):
        # у Canvas метод tkraise переопределён как tag_raise, поэтому поднимаем через Tcl
        cv.tk.call("raise", cv._w)

    def _switch_page(self, key: str):
        if key not in ("conn", "settings", "log") or key == self._active_page:
            return
        self._active_page = key
        self._raise_canvas({"conn": self.page_conn, "settings": self.page_set, "log": self.page_log}[key])
        self._refresh_status(force=True)

    # ------------------------------------------------------------ боковая панель
    def _draw_sidebar(self):
        self._sidebar_job = None
        cv = self.sidebar
        w = int(cv.winfo_width())
        h = int(cv.winfo_height())
        if w < 20 or h < 100:
            return
        cv.delete("all")
        # вертикальный градиент + мягкое индиго-свечение внизу
        for y in range(h):
            t = y / max(1, h - 1)
            col = _lerp_hex(SIDEBAR_TOP, SIDEBAR_BOTTOM, t ** 1.25)
            cv.create_line(0, y, w, y, fill=col)
        cv.create_oval(-80, h - 190, w + 80, h + 90, fill=SIDEBAR_GLOW, outline="")

        # навигация (без логотипа)
        items = (("conn", "Подключение"), ("settings", "Настройки"), ("log", "Журнал"))
        y0, step, size = 40, 62, 48
        x1 = (w - size) / 2
        for i, (key, title) in enumerate(items):
            yi = y0 + i * step
            tag = f"nav_{key}"
            active = key == self._active_page
            # цвет фона панели на этой высоте (для «прозрачной» подложки неактивного пункта)
            tmid = ((yi + size / 2) / max(1, h - 1)) ** 1.25
            grad_col = _lerp_hex(SIDEBAR_TOP, SIDEBAR_BOTTOM, tmid)
            bg = ACCENT if active else _lerp_hex(grad_col, SIDEBAR_HILITE, 0.07)
            self._rr(cv, x1, yi, x1 + size, yi + size, 15, bg, tags=(tag,))
            cx, cy = w / 2, yi + size / 2
            col = ON_ACCENT if active else SIDEBAR_ICON
            if key == "conn":
                self._power_glyph(cv, cx, cy + 1.5, 9.5, col, 2.3, tags=(tag,))
            elif key == "settings":
                for k, (dy, knob) in enumerate(((-8, -4), (0, 4), (8, -2))):
                    cv.create_line(cx - 10, cy + dy, cx + 10, cy + dy, fill=col, width=2.1, capstyle="round", tags=(tag,))
                    cv.create_oval(cx + knob - 3.2, cy + dy - 3.2, cx + knob + 3.2, cy + dy + 3.2,
                                   fill=bg, outline=col, width=2.0, tags=(tag,))
            else:
                for dy in (-8, 0, 8):
                    cv.create_oval(cx - 9.5, cy + dy - 1.6, cx - 6.3, cy + dy + 1.6, fill=col, outline="", tags=(tag,))
                    cv.create_line(cx - 3, cy + dy, cx + 10, cy + dy, fill=col, width=2.1, capstyle="round", tags=(tag,))
            self._bind_click(cv, tag, lambda k=key: self._switch_page(k))

        # переключатель темы (луна — включить тёмную, солнце — светлую)
        ty = y0 + len(items) * step + 14
        ttag = "theme_btn"
        tmid = ((ty + size / 2) / max(1, h - 1)) ** 1.25
        tgrad = _lerp_hex(SIDEBAR_TOP, SIDEBAR_BOTTOM, tmid)
        self._rr(cv, x1, ty, x1 + size, ty + size, 15, _lerp_hex(tgrad, SIDEBAR_HILITE, 0.07), tags=(ttag,))
        cx, cy = w / 2, ty + size / 2
        icol = SIDEBAR_ICON
        if self.theme == "dark":
            # солнце: круг и лучи
            cv.create_oval(cx - 5.2, cy - 5.2, cx + 5.2, cy + 5.2, outline=icol, width=2.0, tags=(ttag,))
            for ang in range(0, 360, 45):
                a = math.radians(ang)
                cv.create_line(cx + 8.4 * math.cos(a), cy + 8.4 * math.sin(a), cx + 11.2 * math.cos(a), cy + 11.2 * math.sin(a),
                               fill=icol, width=2.0, capstyle="round", tags=(ttag,))
        else:
            # месяц: дуга, открытая вправо-вверх
            cv.create_arc(cx - 9.6, cy - 9.6, cx + 9.6, cy + 9.6, start=60, extent=260, style="arc", outline=icol,
                          width=2.3, tags=(ttag,))
        self._bind_click(cv, ttag, self._toggle_theme)

        # нижний индикатор состояния
        dy = h - 64
        cv.create_oval(w / 2 - 11, dy - 11, w / 2 + 11, dy + 11, fill=SIDEBAR_STATUS_BG, outline="")
        cv.create_oval(w / 2 - 5, dy - 5, w / 2 + 5, dy + 5, fill=self._dot_color, outline="")
        cv.create_text(w / 2, h - 30, text=VERSION, font=self._font(10, "semibold"), fill=SIDEBAR_MUTED)

    # ------------------------------------------------------- страница «Подключение»
    def _draw_conn(self):
        cv = self.page_conn
        w, h = int(cv.winfo_width()), int(cv.winfo_height())
        if w < 200 or h < 200:
            return
        cv.delete("all")
        x0 = 34
        cw = w - 68
        busy, act, sel = self.busy, self.active_mode, self.selected_mode
        p = int(getattr(self.tor, "progress", 0) or 0) if (busy and self.busy_mode == "tor") else 0
        phase = (int(time.time() * 5) % 12) / 12.0 if busy else 0.0

        # ----- заголовок и статус-пилюля
        cv.create_text(x0, 22, text="Подключение", anchor="nw", font=self._font(25, "semibold"), fill=TEXT)
        if busy:
            pill_text, pill_dot = ("Отключение…" if self.busy_mode is None else "Подключение…"), AMBER
        elif act is not None:
            pill_text, pill_dot = "Подключено", GREEN
        else:
            pill_text, pill_dot = "Отключено", GRAY_DOT
        pf = self._font(11, "semibold")
        pw = self._measure(pill_text, pf) + 44
        px2 = x0 + cw
        px1 = px2 - pw
        self._rr(cv, px1, 24, px2, 58, 17, CARD, outline=CARD_BORDER, width=1)
        cv.create_oval(px1 + 14, 36, px1 + 24, 46, fill=pill_dot, outline="")
        cv.create_text(px1 + 31, 41, text=pill_text, anchor="w", font=pf, fill=TEXT)

        y = 76

        # ----- главная карточка с кнопкой
        card_y1 = y
        card_y2 = y + 344
        self._card(cv, x0, card_y1, x0 + cw, card_y2, 24)
        cx = x0 + cw / 2
        cy = card_y1 + 140
        R = 84
        ring = 14
        on = act is not None and not busy
        if busy:
            ring_bg, top, bottom = POWER_RING_ON, BUSY_A, BUSY_B
            icon_col, cap_col, cap_text = ON_ACCENT, ON_ACCENT, "ОТМЕНА"
        elif on:
            ring_bg, top, bottom = POWER_RING_ON, GRAD_A, GRAD_B
            icon_col, cap_col, cap_text = ON_ACCENT, ON_ACCENT, ("ВЫКЛЮЧИТЬ" if self.admin else "ВЫКЛЮЧИТЬ")
        else:
            ring_bg, top, bottom = POWER_RING_OFF, POWER_FACE, POWER_FACE
            icon_col, cap_col, cap_text = (ACCENT if self.admin else TEXT3), (ACCENT if self.admin else TEXT3), ("ВКЛЮЧИТЬ" if self.admin else "НУЖНЫ ПРАВА")

        cv.create_oval(cx - R - ring, cy - R - ring, cx + R + ring, cy + R + ring, fill=ring_bg, outline="", tags=("powerbtn",))
        if busy:
            box = (cx - R - ring, cy - R - ring, cx + R + ring, cy + R + ring)
            if self.busy_mode == "tor" and self.tor.is_running():
                if p > 0:
                    cv.create_arc(*box, start=90, extent=-360.0 * p / 100.0, style="arc", outline=ACCENT, width=5, tags=("powerbtn",))
                else:
                    cv.create_arc(*box, start=90, extent=-40, style="arc", outline=ACCENT, width=5, tags=("powerbtn",))
            else:
                start = 90 - phase * 360.0
                cv.create_arc(*box, start=start, extent=-95, style="arc", outline=ACCENT, width=5, tags=("powerbtn",))

        if on or busy:
            self._gradient_circle(cv, cx, cy, R, top, bottom, tags=("powerbtn",))
            cv.create_oval(cx - R, cy - R, cx + R, cy + R, outline=(POWER_ON_OUTLINE if on else BUSY_A), width=1.2, tags=("powerbtn",))
            cv.create_oval(cx - R + 10, cy - R + 10, cx + R - 10, cy + R - 10, outline=POWER_INNER_RING, width=1, tags=("powerbtn",))
            # полупрозрачный блик сверху
            cv.create_arc(cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6, start=35, extent=110, style="arc",
                          outline=POWER_GLINT, width=2, tags=("powerbtn",))
        else:
            cv.create_oval(cx - R, cy - R, cx + R, cy + R, fill=POWER_FACE, outline=POWER_FACE_OUTLINE, width=1.5, tags=("powerbtn",))
            cv.create_oval(cx - R + 9, cy - R + 9, cx + R - 9, cy + R - 9, outline=POWER_FACE_INNER, width=1.2, tags=("powerbtn",))

        self._power_glyph(cv, cx, cy - 13, 19, icon_col, 5.0, tags=("powerbtn",))
        cv.create_text(cx, cy + 31, text=cap_text, font=self._font(11, "semibold"), fill=cap_col, tags=("powerbtn",))
        self._bind_click(cv, "powerbtn", self._on_power_click)

        # ----- статус под кнопкой
        if busy and self.busy_mode == "tor":
            if self.tor.is_running():
                title = f"Подключение… {p}%"
                detail = "Tor Snowflake · установка соединения через Snowflake-мост"
            else:
                title = "Подключение…"
                detail = "Tor Snowflake · подготовка VPN-интерфейса"
        elif busy and self.busy_mode == "cf":
            title, detail = "Подключение…", "Cloudflare Workers · запуск VPN-ядра"
        elif busy and self.busy_mode == "link":
            title, detail = "Подключение…", "Свой сервер · запуск VPN-ядра и проверка связи"
        elif busy and self.busy_mode == "dpi":
            title, detail = "Подключение…", "Обход DPI · запуск ByeDPI и VPN-ядра"
        elif busy:
            title, detail = "Отключение…", "Останавливаю VPN-интерфейс"
        elif act == "tor":
            title, detail = "Подключено", "Tor Snowflake · весь трафик компьютера идёт через VPN"
        elif act == "cf":
            title, detail = "Подключено", f"Cloudflare Workers · {normalize_worker_host(self.worker_var.get())}"
        elif act == "link":
            title, detail = "Подключено", f"Свой сервер · {self._link_display_title()}"
        elif act == "dpi":
            title, detail = "Подключено", f"Обход DPI · {self._dpi_selected_name()}"
        elif not self.admin:
            title, detail = "Нужны права администратора", "Запустите BypassKit.exe и подтвердите запрос UAC"
        else:
            title, detail = "Отключено", "Нажмите кнопку, чтобы включить VPN для всего компьютера"

        ty = cy + R + 40
        cv.create_text(cx, ty, text=title, font=self._font(25, "semibold"),
                       fill=(TEXT if not busy else ACCENT_TITLE) if (self.admin or act is not None or busy) else WARN_TEXT)
        cv.create_text(cx, ty + 28, text=detail, font=self._font(11, "normal"), fill=TEXT2)

        # пилюля с внешним IP
        if act is not None and not busy:
            if self.ip_text and self.ip_text != "—":
                ip_line = f"Внешний IP: {self.ip_text}"
                ip_dot = GREEN
            else:
                ip_line = "Внешний IP: определяется…"
                ip_dot = DOT_MUTED
        else:
            ip_line, ip_dot = "Внешний IP: —", DOT_MUTED
        ipf = self._font(10.8, "semibold")
        iw = max(170, self._measure(ip_line, ipf) + 46)
        iy = ty + 56
        self._rr(cv, cx - iw / 2, iy - 14, cx + iw / 2, iy + 14, 14, SOFT_BG, outline=CARD_BORDER, width=1)
        cv.create_oval(cx - iw / 2 + 14, iy - 4, cx - iw / 2 + 22, iy + 4, fill=ip_dot, outline="")
        cv.create_text(cx - iw / 2 + 29, iy, text=ip_line, anchor="w", font=ipf, fill=TEXT)

        # ----- плитки способов подключения (четыре режима)
        ty1 = card_y2 + 16
        ty2 = ty1 + 72
        gap = 10
        tw = (cw - 3 * gap) / 4
        tiles = (
            ("tor", x0, "Tor Snowflake", "Скрытно · без регистрации"),
            ("cf", x0 + tw + gap, "Cloudflare Workers", "Быстро · свой Worker"),
            ("link", x0 + 2 * (tw + gap), "Свой сервер", "Подписка · до 4K · VLESS"),
            ("dpi", x0 + 3 * (tw + gap), "Обход DPI", "ByeDPI · YouTube и Discord"),
        )
        for key, tx, t_title, t_sub in tiles:
            tag = f"tile_{key}"
            selected = sel == key
            enabled = not busy
            if selected:
                fill, outline, ow = ACCENT_SOFT, ACCENT, 2
            else:
                fill, outline, ow = (CARD if enabled else SOFT_DISABLED_BG), CARD_BORDER, 1
            if not selected and enabled:
                self._rr(cv, tx + 1, ty1 + 4, tx + tw - 1, ty2 + 4, 18, SHADOW_B, tags=(tag,))
            self._rr(cv, tx, ty1, tx + tw, ty2, 18, fill, outline=outline, width=ow, tags=(tag,))
            rcx, rcy = tx + 26, (ty1 + ty2) / 2
            rcol = ACCENT if selected else (ARROW_OFF if enabled else ARROW_OFF2)
            cv.create_oval(rcx - 8.5, rcy - 8.5, rcx + 8.5, rcy + 8.5, outline=rcol, width=2, tags=(tag,))
            if selected:
                cv.create_oval(rcx - 4.4, rcy - 4.4, rcx + 4.4, rcy + 4.4, fill=ACCENT, outline="", tags=(tag,))
            # тексты плиток подстраиваются под ширину (на минимальном окне 900 px подписи чуть мельче)
            tfont, sfont, txx = self._font(13, "semibold"), self._font(9.9, "normal"), tx + 43
            avail = tw - 43 - 5
            if self._measure(t_sub, sfont) > avail:
                sfont, txx, avail = self._font(9.2, "normal"), tx + 40, tw - 40 - 4
            if self._measure(t_title, tfont) > avail:
                tfont = self._font(12.2, "semibold")
            cv.create_text(txx, ty1 + 25, text=self._fit_text(t_title, tfont, avail), anchor="w", font=tfont,
                           fill=(TEXT if enabled else TEXT3), tags=(tag,))
            cv.create_text(txx, ty1 + 47, text=self._fit_text(t_sub, sfont, avail), anchor="w", font=sfont,
                           fill=(TEXT2 if enabled else TEXT3), tags=(tag,))
            self._bind_click(cv, tag, lambda k=key: self._select_mode(k), enabled=enabled)

        # ----- дополнительная строка для Cloudflare Workers
        if sel == "cf":
            row_mid = ty2 + 34
            btn1_text = "Скопировать код"
            btn2_text = "Открыть файл"
            f_small = self._font(10.5, "semibold")
            w1 = max(140, self._measure(btn1_text, f_small) + 30)
            w2 = max(112, self._measure(btn2_text, f_small) + 30)
            xb2 = x0 + cw - w2
            xb1 = xb2 - 8 - w1
            ex1, ex2 = x0, xb1 - 10
            self._rr(cv, ex1, row_mid - 18, ex2, row_mid + 18, 12, CARD, outline=CARD_BORDER, width=1)
            cv.create_window(ex1 + 2, row_mid, window=self.worker_box, width=ex2 - ex1 - 4, height=32, anchor="w")
            sync_ph = getattr(self.worker_box, "_placeholder_sync", None)
            if sync_ph is not None:
                self.root.after_idle(sync_ph)
            # подсказка (фрагментация/отпечаток применяются из настроек)
            cv.create_text(x0 + 2, ty2 + 63, anchor="nw", font=self._font(9.8, "normal"), fill=TEXT3,
                           text="Код Worker уже содержит ваш ключ · разверните его в Cloudflare и вставьте адрес вида https://….workers.dev")
            self._pill_button(cv, xb1, row_mid, btn1_text, "cf_copy", self._copy_worker_code,
                              style="secondary", h=34, font_size=10.5, pad_x=15, min_w=int(w1))
            self._pill_button(cv, xb2, row_mid, btn2_text, "cf_open", self._open_worker_file,
                              style="secondary", h=34, font_size=10.5, pad_x=15, min_w=int(w2))
        elif sel == "link":
            self._draw_link_rows(cv, x0, cw, ty2)
        elif sel == "dpi":
            self._draw_dpi_rows(cv, x0, cw, ty2)
        else:
            cv.create_text(x0 + 2, ty2 + 18, anchor="nw", font=self._font(10.2, "normal"), fill=TEXT2, width=cw - 4,
                           text="При включении создаётся системный VPN-интерфейс BypassKit: через него идёт весь трафик "
                                "компьютера и приложений — браузеров, Telegram, игр. Выключение полностью возвращает обычный интернет.")

        # ----- нижняя строка: проверка и подпись
        by = h - 42
        can_check = act is not None and not busy and not self.checking
        chk_text = "Проверка…" if self.checking else "Проверить подключение"
        bw = self._pill_button(cv, x0, by, chk_text, "check_btn", self._check_sites, style="secondary",
                               enabled=can_check, h=36, font_size=11.2, pad_x=18)
        if self.check_text:
            ccol = TEXT2
            if self.check_text.startswith("Доступно"):
                ccol = GREEN if self._check_good else AMBER
            cv.create_text(x0 + bw + 14, by, text=self.check_text, anchor="w", font=self._font(11, "semibold"), fill=ccol)
        cv.create_text(x0 + cw, by, text=f"Bypass Kit {VERSION} · VPN-интерфейс {IFACE_NAME}", anchor="e",
                       font=self._font(9.8, "normal"), fill=TEXT3)

    # ------------------------------------------------------------ режим «Свой сервер»
    def _link_display_title(self) -> str:
        if 0 <= self.link_selected < len(self.link_items):
            it = self.link_items[self.link_selected]
            t = " ".join(str(it.get("title") or "").split())
            return t or self._link_detail()
        return ""

    def _link_detail(self) -> str:
        if not (0 <= self.link_selected < len(self.link_items)):
            return ""
        it = self.link_items[self.link_selected]
        ob = it.get("outbound") or {}
        proto = PROTO_NAMES.get(it.get("type", ""), str(it.get("type", "")).upper())
        tls = ob.get("tls") or {}
        if isinstance(tls, dict) and tls.get("reality"):
            proto += " Reality"
        elif isinstance(tls, dict) and tls.get("enabled"):
            proto += " TLS"
        return f"{proto} · {ob.get('server', '')}:{ob.get('server_port', '')}"

    def _fit_text(self, text: str, font, max_w: float) -> str:
        if max_w <= 10:
            return ""
        if self._measure(text, font) <= max_w:
            return text
        while len(text) > 1 and self._measure(text + "…", font) > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def _draw_link_rows(self, cv, x0, cw, ty2):
        busy, act = self.busy, self.active_mode
        # ---- строка ввода ссылки / подписки
        row_a = ty2 + 32
        manual = self.link_source == "manual"
        btn_label = "Публичные" if manual else "Своя ссылка"
        fb = self._font(10.5, "semibold")
        bw = max(112, self._measure(btn_label, fb) + 28)
        ex1, ex2 = x0, x0 + cw - bw - 8
        self._rr(cv, ex1, row_a - 18, ex2, row_a + 18, 12, CARD, outline=CARD_BORDER, width=1, tags=("link_row",))
        cv.create_window(ex1 + 2, row_a, window=self.link_box, width=ex2 - ex1 - 4, height=32, anchor="w")
        sync_ph = getattr(self.link_box, "_placeholder_sync", None)
        if sync_ph is not None:
            self.root.after_idle(sync_ph)
        self._pill_button(cv, ex2 + 8, row_a, btn_label, "link_source_btn", self._toggle_link_source,
                          style="secondary", enabled=not busy and not self.probing, h=36, font_size=10.5,
                          pad_x=14, min_w=int(bw))
        # ---- строка выбранного сервера
        row_b = ty2 + 76
        btn_w_probe, btn_w_ref = 104, 92
        x_ref = x0 + cw - btn_w_ref
        x_probe = x_ref - 8 - btn_w_probe
        sx1, sx2 = x0, x_probe - 8
        self._rr(cv, sx1, row_b - 18, sx2, row_b + 18, 12, SOFT_BG, outline=CARD_BORDER, width=1, tags=("srv",))
        can_cycle = bool(self.link_items) and not busy and not self.probing
        for ax, d, atag, glyph in ((sx1 + 20, -1, "srv_prev", "‹"), (sx2 - 20, 1, "srv_next", "›")):
            acol = ACCENT if can_cycle else ARROW_OFF
            cv.create_text(ax, row_b - 1, text=glyph, font=self._font(20, "semibold"), fill=acol, tags=(atag, "srv"))
            self._bind_click(cv, atag, lambda dd=d: self._cycle_link(dd), enabled=can_cycle)
        bold = False
        if self.probing:
            stxt = f"Проверка серверов: {self.probe_done} из {self.probe_total} · рабочих {self.probe_ok}"
            scol, bold = ACCENT_DARK, True
        elif not self.link_items:
            if self.link_loading:
                stxt, scol = "Загрузка списка серверов…", TEXT2
            elif self.link_error:
                stxt, scol = self.link_error, RED
            elif self.link_source == "public":
                stxt, scol = "Нажмите «Обновить», чтобы загрузить публичные серверы", TEXT2
            else:
                stxt, scol = "Вставьте ссылку или адрес подписки — сервер появится здесь", TEXT2
        else:
            bold = True
            stxt = f"{self.link_selected + 1} из {len(self.link_items)} · {self._link_display_title()} · {self._link_detail()}"
            scol = TEXT
        sf = self._font(10.6, "semibold" if bold else "normal")
        stxt = self._fit_text(stxt, sf, (sx2 - sx1) - 72)
        cv.create_text((sx1 + sx2) / 2, row_b, text=stxt, font=sf, fill=scol, tags=("srv",))
        can_probe = bool(self.link_items) and not busy and not self.probing and act is None
        self._pill_button(cv, x_probe, row_b, "Подобрать", "probe_btn", self._start_probe, style="secondary",
                          enabled=can_probe, h=36, font_size=10.5, pad_x=12, min_w=btn_w_probe)
        manual_url = self.link_source == "manual" and link_parser.looks_like_url(self.link_var.get().strip())
        can_refresh = (not self.link_loading) and (not busy) and (self.link_source == "public" or manual_url)
        self._pill_button(cv, x_ref, row_b, "Обновить", "refresh_btn", self._refresh_links, style="secondary",
                          enabled=can_refresh, h=36, font_size=10.5, pad_x=12, min_w=btn_w_ref)

    # --------------------------------------------------- «Свой сервер»: ссылка/подписка
    def _set_link_var(self, value: str):
        self._link_var_internal = True
        try:
            self.link_var.set(value)
        finally:
            self._link_var_internal = False

    def _on_link_var_write(self, *_):
        if self._link_var_internal or self._closing:
            return
        if self.link_source != "manual":
            self.link_source = "manual"
            self.cfg["link_source"] = "manual"
            self._link_seq += 1
            self.link_loading = False
        if self._link_parse_job is not None:
            try:
                self.root.after_cancel(self._link_parse_job)
            except Exception:  # noqa: BLE001
                pass
        self._link_parse_job = self.root.after(450, self._parse_link_input)

    def _init_links(self):
        """Восстанавливает список серверов из кэша и обновляет подписку в фоне."""
        if self.link_source == "public":
            self._set_link_var("Публичные списки (РФ) · GitHub · обновляются каждый час")
            cache = load_link_cache()
            if cache:
                self._set_link_items(link_parser.parse_subscription_text(cache), keep=False)
                self._append_log(f"Свой сервер: из кэша публичных списков — {len(self.link_items)} конфигураций.")
            self._start_link_fetch(PUBLIC_MARKER, announce=False)
            return
        uri = self.cfg.get("link_uri", "").strip()
        self._set_link_var(uri)
        cache = load_link_cache()
        if uri and link_parser.looks_like_url(uri):
            if cache:
                self._set_link_items(link_parser.parse_subscription_text(cache), keep=False)
                self._link_fetched_for = uri
            self._start_link_fetch(uri, announce=False)
        elif uri:
            self.cfg["link_selected"] = 0
            items = link_parser.parse_subscription_text(uri)
            self._set_link_items(items, keep=False)
            if items:
                self._append_log(f"Свой сервер: {self._link_detail()} · {self._link_display_title()} (серверов: {len(items)})")
            else:
                self.link_error = "Не удалось разобрать ссылку — проверьте формат"
                self._append_log("Сохранённая ссылка не распознана. Поддерживаются vless://, vmess://, trojan://, ss://, hysteria2://, tuic://, anytls:// и подписки https://…")

    def _set_link_items(self, items: list[dict], keep: bool = True):
        prev_sig = None
        if keep and 0 <= self.link_selected < len(self.link_items):
            prev_sig = json.dumps(self.link_items[self.link_selected]["outbound"], sort_keys=True)
        self.link_items = list(items[:MAX_LINK_ITEMS])
        idx = 0
        if prev_sig:
            for i, it in enumerate(self.link_items):
                if json.dumps(it["outbound"], sort_keys=True) == prev_sig:
                    idx = i
                    break
        elif self.link_items:
            try:
                idx = min(max(0, int(self.cfg.get("link_selected", 0))), len(self.link_items) - 1)
            except (TypeError, ValueError):
                idx = 0
        self.link_selected = idx
        self.cfg["link_selected"] = idx

    def _parse_link_input(self):
        self._link_parse_job = None
        if self._closing or self.link_source != "manual":
            return
        text = self.link_var.get().strip()
        if self.cfg.get("link_uri") != text:
            self.cfg["link_uri"] = text
            save_config(self.cfg)
        if not text:
            self.link_error = ""
            self._link_fetched_for = ""
            self._set_link_items([], keep=False)
            self._refresh_status(force=True)
            return
        if link_parser.looks_like_url(text):
            if text == self._link_fetched_for and self.link_items:
                return
            self._start_link_fetch(text)
            return
        self._link_fetched_for = ""
        self.cfg["link_selected"] = 0
        items = link_parser.parse_subscription_text(text)
        self._set_link_items(items, keep=False)
        self.link_error = "" if items else "Не удалось разобрать ссылку (vless, vmess, trojan, ss, hysteria2, tuic, anytls)"
        if items:
            self._append_log(f"Конфигурация: {self._link_detail()} · {self._link_display_title()} (серверов: {len(items)})")
        else:
            self._append_log("Ссылка не распознана. Поддерживаются vless://, vmess://, trojan://, ss://, hysteria2://, tuic://, anytls:// и подписки https://…")
        self._refresh_status(force=True)

    def _start_link_fetch(self, url: str, announce: bool = False):
        self._link_seq += 1
        seq = self._link_seq
        self.link_loading = True
        self.link_error = ""
        if announce:
            self._append_log("Загрузка публичных списков…" if url == PUBLIC_MARKER else "Загрузка подписки…")
        self._refresh_status(force=True)

        def work():
            try:
                if url == PUBLIC_MARKER:
                    # все источники загружаются параллельно (порядок результатов сохраняется)
                    results: list[tuple[str, str | None, str]] = [("", None, "")] * len(PUBLIC_SOURCES)

                    def fetch_one(idx: int, name: str, src: str):
                        try:
                            results[idx] = (src, link_parser.fetch_subscription(src, timeout=15), "")
                        except Exception as exc:  # noqa: BLE001
                            results[idx] = (src, None, f"{name}: {exc}")

                    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                        futs = [pool.submit(fetch_one, i, name, src) for i, (name, src) in enumerate(PUBLIC_SOURCES)]
                        for f in futs:
                            try:
                                f.result()
                            except Exception:  # noqa: BLE001
                                pass
                    parts = [txt for (_src, txt, _err) in results if txt]
                    errs = [err for (_src, _txt, err) in results if err]
                    self.events.put(("sub", seq, url, "\n".join(parts), "; ".join(errs)))
                else:
                    text = link_parser.fetch_subscription(url, timeout=15)
                    self.events.put(("sub", seq, url, text, ""))
            except Exception as exc:  # noqa: BLE001
                self.events.put(("sub", seq, url, "", str(exc)))

        threading.Thread(target=work, daemon=True, name="sub-fetch").start()

    def _on_sub_loaded(self, seq: int, url: str, text: str, err: str):
        if seq != self._link_seq:
            return
        self.link_loading = False
        if text:
            items = link_parser.parse_subscription_text(text)
            if items:
                self._set_link_items(items, keep=True)
                save_link_cache(text)
                self.cfg["link_source"] = self.link_source
                if url == PUBLIC_MARKER:
                    self.cfg["link_uri"] = ""
                else:
                    self.cfg["link_uri"] = url
                    self._link_fetched_for = url
                save_config(self.cfg)
                self.link_error = ""
                msg = f"Загружено серверов: {len(self.link_items)} · выбран: {self._link_display_title()}"
                if err:
                    msg += f" (часть списков не загрузилась: {err[:120]})"
                self._append_log(msg)
                self._refresh_status(force=True)
                self._maybe_autoprobe()
                return
            self.link_error = "В списке не найдено поддерживаемых конфигураций"
            self._append_log(self.link_error + (f" ({err[:120]})" if err else ""))
        else:
            self.link_error = f"Не удалось загрузить: {(err or 'нет ответа')[:110]}"
            self._append_log("Не удалось загрузить список: " + (err or "нет ответа")[:200])
        self._refresh_status(force=True)
        if self.link_items and self._startup_autoprobe:
            # список не обновился, но в кэше есть серверы — подберём лучший из них
            self._maybe_autoprobe()
            return
        self._startup_autoprobe = False

    def _maybe_autoprobe(self):
        """Первый запуск в режиме «Публичные»: сразу подобрать самый быстрый рабочий сервер."""
        if not self._startup_autoprobe:
            return
        self._startup_autoprobe = False
        if (self.link_source == "public" and self.selected_mode == "link" and not self.busy
                and not self.probing and self.active_mode is None and self.link_items):
            self._append_log("Автоподбор: ищу самый быстрый рабочий сервер…")
            self._start_probe()

    def _toggle_link_source(self):
        if self.busy or self.probing:
            return
        if self.link_source == "manual":
            self.link_source = "public"
            self.cfg["link_source"] = "public"
            self.cfg["link_uri"] = self.link_var.get().strip()
            save_config(self.cfg)
            self._set_link_var("Публичные списки (РФ) · GitHub · обновляются каждый час")
            self._append_log("Источник конфигураций: публичные списки (РФ).")
            self._start_link_fetch(PUBLIC_MARKER, announce=True)
        else:
            self.link_source = "manual"
            self.cfg["link_source"] = "manual"
            save_config(self.cfg)
            self._link_seq += 1
            self.link_loading = False
            self._set_link_var(self.cfg.get("link_uri", ""))
            self._link_fetched_for = ""
            self.link_error = ""
            self._append_log("Источник конфигураций: своя ссылка или подписка.")
            self._parse_link_input()
        self._refresh_status(force=True)

    def _refresh_links(self):
        if self.link_loading or self.busy:
            return
        if self.link_source == "public":
            self._start_link_fetch(PUBLIC_MARKER, announce=True)
        else:
            text = self.link_var.get().strip()
            if link_parser.looks_like_url(text):
                self._start_link_fetch(text, announce=True)
            else:
                self._parse_link_input()

    def _cycle_link(self, delta: int):
        if self.busy or self.probing or not self.link_items:
            return
        self.link_selected = (self.link_selected + delta) % len(self.link_items)
        self.cfg["link_selected"] = self.link_selected
        save_config(self.cfg)
        self._append_log(f"Сервер {self.link_selected + 1} из {len(self.link_items)}: {self._link_display_title()} · {self._link_detail()}")
        if self.active_mode == "link" and not self.busy:
            self._stop_active(then="link")
        else:
            self._refresh_status(force=True)

    def _start_probe(self):
        if self.probing or self.busy or self.active_mode is not None or not self.link_items:
            return
        self._probe_seq += 1
        seq = self._probe_seq
        self._probe_cancel = threading.Event()
        cancel = self._probe_cancel
        self.probing = True
        self.probe_total = len(self.link_items)
        self.probe_done = 0
        self.probe_ok = 0
        self._probe_best_kbps = 0
        try:
            stop_count = int(self.cfg.get("probe_stop_count", 5))
        except (TypeError, ValueError):
            stop_count = 5
        try:
            stop_min_kbps = int(self.cfg.get("probe_min_mbps", 15)) * 1000
        except (TypeError, ValueError):
            stop_min_kbps = 15000
        self._append_log(f"Подбор сервера: проверяю {self.probe_total} конфигураций (доступность и скорость)…")
        self._refresh_status(force=True)
        cands = [(i, json.loads(json.dumps(it["outbound"]))) for i, it in enumerate(self.link_items)]

        def on_progress(done, total, ok, idx, r):
            kbps = int(r.get("kbps") or 0) if r.get("ok") else 0
            if kbps > self._probe_best_kbps:
                self._probe_best_kbps = kbps
            self.events.put(("probe_progress", seq, done, total, ok))
            # ранняя остановка (порог настраивается в «Дополнительно»): уже есть N рабочих
            # серверов и лучший из них не медленнее X Мбит/с
            if stop_count > 0 and ok >= stop_count and self._probe_best_kbps >= stop_min_kbps:
                cancel.set()

        def work():
            try:
                results = probe_mod.probe_many([ob for _, ob in cands], on_progress=on_progress, cancel_event=cancel,
                                               max_workers=8, base_port=18600, timeout=4.5, speed_timeout=7.0)
            except Exception as exc:  # noqa: BLE001
                results = []
                self.events.put(("log", f"Ошибка подбора: {exc}"))
            self.events.put(("probe_done", seq, cands, results))

        threading.Thread(target=work, daemon=True, name="probe").start()

    def _cancel_probe(self, silent: bool = False) -> bool:
        if not self.probing:
            return False
        self._probe_seq += 1
        self._probe_cancel.set()
        self.probing = False
        if not silent:
            self._append_log("Подбор сервера прерван.")
        return True

    def _finish_probe(self, cands: list, results: list[dict]):
        tested = 0
        ok_list = []
        for k, r in enumerate(results):
            if k >= len(cands):
                break
            err = str(r.get("err") or "")
            if err in ("не проверено", "отменено"):
                continue
            tested += 1
            if r.get("ok"):
                src_idx = cands[k][0]
                if src_idx < len(self.link_items):
                    ok_list.append((int(r.get("kbps") or 0), src_idx))
        if ok_list:
            ok_list.sort(key=lambda t: (-t[0], t[1]))
            kbps, best = ok_list[0]
            self.link_selected = best
            self.cfg["link_selected"] = best
            save_config(self.cfg)
            speed = f"{kbps / 1000:.1f} Мбит/с" if kbps else "скорость не измерена"
            self.link_error = ""
            self._append_log(
                f"Подбор завершён: проверено {tested}, рабочих {len(ok_list)}. Лучший — «{self._link_display_title()}» "
                f"({self._link_detail()}), {speed}.")
        else:
            self._append_log(
                f"Подбор завершён: рабочих серверов не найдено (проверено {tested}). Нажмите «Обновить» позже "
                "или вставьте свою ссылку.")
        self._refresh_status(force=True)

    # ------------------------------------------------------ режим «Обход DPI» (ByeDPI)
    def _init_dpi(self):
        """Загружает способы (встроенные + кэш GitHub + свои) и выбирает сохранённый."""
        self.dpi_cache = byedpi_mod.load_remote_cache()
        self._reload_dpi_methods()
        if time.time() - float(self.dpi_cache.get("ts") or 0) > DPI_REMOTE_TTL:
            self.root.after(1200, lambda: self._refresh_dpi_methods(auto=True))

    def _reload_dpi_methods(self, prefer_args: str | None = None):
        cur = prefer_args
        if cur is None:
            m = self._dpi_sel()
            cur = m["args"] if m else ""
        saved = str(self.cfg.get("dpi_method") or "")
        self.dpi_methods = byedpi_mod.all_methods(self.cfg.get("dpi_user_methods"), self.dpi_cache, saved,
                                                  self.cfg.get("dpi_method_name", ""))
        want = cur or saved
        idx = None
        if want:
            for i, mm in enumerate(self.dpi_methods):
                if mm["args"] == want:
                    idx = i
                    break
        if idx is None and not saved:
            # по умолчанию — «От пользователей 2» (стабильно набирает 13 из 13), если он есть
            for i, mm in enumerate(self.dpi_methods):
                if mm.get("id") == "b2":
                    idx = i
                    break
        if idx is None:
            idx = 0
        self.dpi_selected = max(0, min(idx, max(0, len(self.dpi_methods) - 1)))
        m = self._dpi_sel()
        if m:
            self.cfg["dpi_method"] = m["args"]
            self.cfg["dpi_method_name"] = m["name"]

    def _dpi_sel(self) -> dict | None:
        if 0 <= self.dpi_selected < len(self.dpi_methods):
            return self.dpi_methods[self.dpi_selected]
        return None

    def _dpi_selected_name(self) -> str:
        m = self._dpi_sel()
        return m["name"] if m else "—"

    def _dpi_status_info(self) -> tuple[str, str, str, str, str]:
        """Текст и цвета карточки статуса выбранного способа: (текст, цвет текста, фон, рамка, точка)."""
        if self.dpi_scanning:
            if self.dpi_scan_single:
                return (f"Проверка способа «{self.dpi_checking_name}»…", ACCENT_DARK, ACCENT_SOFT, ACCENT_LIGHT, ACCENT)
            best_txt = f" · лучший результат {self._dpi_best[0]}/13" if self._dpi_best is not None else ""
            return (f"Идёт подбор способов: проверено {self.dpi_progress} из {self.dpi_total}{best_txt}",
                    ACCENT_DARK, ACCENT_SOFT, ACCENT_LIGHT, ACCENT)
        m = self._dpi_sel()
        if not m:
            return ("Нет доступных способов — нажмите «Обновить»", TEXT2, SOFT_BG, CARD_BORDER, GRAY_DOT)
        r = self.dpi_results.get(m["args"])
        if r is None:
            return ("Не проверен — нажмите «Проверить» или «Подобрать»", TEXT2, SOFT_BG, CARD_BORDER, GRAY_DOT)
        if not r.get("ok"):
            return (f"Ошибка проверки: {r.get('err') or 'не удалось запустить ciadpi'}"[:64], RED, ERR_BG, ERR_BORDER, RED)
        yt, dc, total = int(r.get("yt", 0)), int(r.get("dc", 0)), int(r.get("total", 0))
        # 12 из 13 — уже рабочий способ: YouTube 6/6 + Discord 6/7 либо YouTube 5/6 + Discord 7/7
        if total >= 12:
            return (f"Работает · сайты {total} из 13 · YouTube {yt}/6 · Discord {dc}/7", GREEN, OK_BG, OK_BORDER, GREEN)
        if total > 0:
            return (f"Работает частично · сайты {total} из 13 · YouTube {yt}/6 · Discord {dc}/7",
                    AMBER_TEXT, WARN_BG, WARN_BORDER, AMBER)
        return ("Не работает · сайты 0 из 13 · YouTube 0/6 · Discord 0/7", RED, ERR_BG, ERR_BORDER, RED)

    def _draw_dpi_rows(self, cv, x0, cw, ty2):
        busy, act = self.busy, self.active_mode
        scanning = self.dpi_scanning
        m = self._dpi_sel()
        n = len(self.dpi_methods)
        idle = (not busy) and (not scanning) and (not self.probing)

        # ---- строка A: выбор способа ‹ › + «Проверить» + «Подобрать» / «Остановить»
        y_a = ty2 + 31
        w_check, w_scan = 100, 112
        x_scan = x0 + cw - w_scan
        x_check = x_scan - 8 - w_check
        sx1, sx2 = x0, x_check - 8
        self._rr(cv, sx1, y_a - 18, sx2, y_a + 18, 12, SOFT_BG, outline=CARD_BORDER, width=1, tags=("dpi_sel",))
        can_cycle = bool(self.dpi_methods) and idle
        for ax, d, atag, glyph in ((sx1 + 20, -1, "dpi_prev", "‹"), (sx2 - 20, 1, "dpi_next", "›")):
            acol = ACCENT if can_cycle else ARROW_OFF
            cv.create_text(ax, y_a - 1, text=glyph, font=self._font(20, "semibold"), fill=acol, tags=(atag, "dpi_sel"))
            self._bind_click(cv, atag, lambda dd=d: self._cycle_dpi(dd), enabled=can_cycle)
        bold = False
        if scanning:
            if self.dpi_scan_single:
                stxt, scol, bold = f"Проверка · {self.dpi_checking_name}", ACCENT_DARK, True
            else:
                stxt, scol, bold = f"Подбор: проверено {self.dpi_progress} из {self.dpi_total}", ACCENT_DARK, True
        elif not m:
            stxt, scol = "Способы не загружены", TEXT2
        else:
            bold = True
            stxt, scol = f"{self.dpi_selected + 1} из {n} · {m['name']}", TEXT
        sf = self._font(10.6, "semibold" if bold else "normal")
        stxt = self._fit_text(stxt, sf, (sx2 - sx1) - 72)
        cv.create_text((sx1 + sx2) / 2, y_a, text=stxt, font=sf, fill=scol, tags=("dpi_sel",))
        can_single = bool(m) and idle and act is None
        self._pill_button(cv, x_check, y_a, "Проверить", "dpi_check_btn", self._check_dpi_method, style="secondary",
                          enabled=can_single, h=36, font_size=10.5, pad_x=12, min_w=w_check)
        scan_label = "Остановить" if scanning else "Подобрать"
        can_scan = (scanning and not busy) or (bool(self.dpi_methods) and idle and act is None)
        self._pill_button(cv, x_scan, y_a, scan_label, "dpi_scan_btn",
                          (lambda: self._cancel_dpi_scan()) if scanning else self._start_dpi_scan,
                          style=("primary" if (not scanning and bool(self.dpi_methods) and idle and act is None) else "secondary"),
                          enabled=can_scan, h=36, font_size=10.5, pad_x=12, min_w=w_scan)

        # ---- строка B: карточка статуса + «Обновить» + «Добавить» / «Удалить»
        y_b = ty2 + 72
        w_ref, w_edit = 96, 96
        x_edit = x0 + cw - w_edit
        x_ref = x_edit - 8 - w_ref
        st1, st2 = x0, x_ref - 8
        stxt, sfg, sfill, sout, sdot = self._dpi_status_info()
        self._rr(cv, st1, y_b - 18, st2, y_b + 18, 12, sfill, outline=sout, width=1, tags=("dpi_status",))
        cv.create_oval(st1 + 12, y_b - 4, st1 + 20, y_b + 4, fill=sdot, outline="", tags=("dpi_status",))
        sfont = self._font(10.5, "semibold")
        stxt = self._fit_text(stxt, sfont, (st2 - st1) - 38)
        cv.create_text(st1 + 28, y_b, text=stxt, anchor="w", font=sfont, fill=sfg, tags=("dpi_status",))
        can_ref = idle and not self.dpi_remote_loading
        self._pill_button(cv, x_ref, y_b, "Загрузка…" if self.dpi_remote_loading else "Обновить", "dpi_refresh_btn",
                          self._refresh_dpi_methods, style="secondary", enabled=can_ref, h=36, font_size=10.5,
                          pad_x=10, min_w=w_ref)
        is_user = bool(m) and m.get("cat") == "user"
        self._pill_button(cv, x_edit, y_b, "Удалить" if is_user else "Добавить", "dpi_edit_btn",
                          self._delete_dpi_method if is_user else self._add_dpi_method, style="secondary",
                          enabled=idle, h=36, font_size=10.5, pad_x=10, min_w=w_edit)

        # ---- строка C: команда способа + копирование
        y_c = ty2 + 103
        cmd_txt = ("Команда: " + m["args"]) if m else ""
        cf = self._font(9.3, "normal", mono=True)
        cmd_txt = self._fit_text(cmd_txt, cf, cw - 100)
        cv.create_text(x0 + 2, y_c, text=cmd_txt, anchor="w", font=cf, fill=TEXT3)
        self._pill_button(cv, x0 + cw - 88, y_c, "Копировать", "dpi_copy_btn", self._copy_dpi_command, style="secondary",
                          enabled=bool(m), h=24, font_size=9.4, pad_x=8, min_w=88)

    def _cycle_dpi(self, delta: int):
        if self.busy or self.dpi_scanning or not self.dpi_methods:
            return
        self._dpi_select((self.dpi_selected + delta) % len(self.dpi_methods))

    def _dpi_select(self, idx: int):
        if self.busy or self.dpi_scanning or not self.dpi_methods:
            return
        idx %= len(self.dpi_methods)
        if idx == self.dpi_selected:
            return
        self.dpi_selected = idx
        m = self.dpi_methods[idx]
        self.cfg["dpi_method"] = m["args"]
        self.cfg["dpi_method_name"] = m["name"]
        save_config(self.cfg)
        self._append_log(f"Способ обхода DPI {idx + 1} из {len(self.dpi_methods)}: {m['name']}")
        if self.active_mode == "dpi" and not self.busy:
            self._stop_active(then="dpi")
        else:
            self._refresh_status(force=True)

    def _maybe_dpi_autocheck(self):
        """Автопроверка выбранного способа при открытии режима «Обход DPI» (если включён автоподбор)."""
        if self._closing or self.selected_mode != "dpi":
            return
        if self._dpi_auto_done or self.busy or self.dpi_scanning or self.probing or self.active_mode is not None:
            return
        if not bool(self.auto_probe_var.get()):
            return
        m = self._dpi_sel()
        if not m:
            return
        r = self.dpi_results.get(m["args"])
        if r is not None and r.get("ok") and not r.get("cancelled"):
            self._dpi_auto_done = True
            return
        self._dpi_auto_done = True
        self._append_log(f"Автопроверка способа обхода DPI: «{m['name']}»…")
        self._start_dpi_scan(single=True, auto=True)

    def _check_dpi_method(self):
        """Кнопка «Проверить»: проверяет выбранный способ (13 хостов YouTube + Discord)."""
        if self.busy or self.dpi_scanning or self.probing or self.active_mode is not None:
            return
        self._start_dpi_scan(single=True, auto=False)

    def _start_dpi_scan(self, single: bool = False, auto: bool = False):
        if self._closing or self.busy or self.dpi_scanning or self.probing or self.active_mode is not None:
            return
        if single:
            m = self._dpi_sel()
            if not m:
                return
            todo = [m]
        else:
            if not self.dpi_methods:
                return
            todo = list(self.dpi_methods)
        self._dpi_seq += 1
        seq = self._dpi_seq
        self._dpi_cancel = threading.Event()
        cancel = self._dpi_cancel
        self.dpi_scanning = True
        self.dpi_scan_single = single
        self._dpi_scan_auto = bool(auto) and single
        self.dpi_progress = 0
        self.dpi_total = len(todo)
        self.dpi_checking_name = todo[0]["name"]
        self._dpi_best = None
        self._dpi_run_idx = []
        if single:
            self._append_log(f"Проверка способа «{todo[0]['name']}»: YouTube 6 + Discord 7…")
        else:
            self._append_log(f"Подбор способа обхода DPI: проверяю {len(todo)} способов (YouTube 6 + Discord 7)…")
        self._refresh_status(force=True)

        def work():
            try:
                ips = byedpi_mod.resolve_hosts()
            except Exception:  # noqa: BLE001
                ips = {}
            q = list(enumerate(todo))
            lock = threading.Lock()

            def worker(wid: int):
                port = DPI_SCAN_PORT + wid
                while True:
                    if cancel.is_set():
                        return
                    with lock:
                        if not q:
                            return
                        k, mm = q.pop(0)
                    r = byedpi_mod.probe_method(mm["args"], port, k, cancel_event=cancel, timeout=4.0,
                                                retry_timeout=3.5, ips=ips)
                    if r.get("cancelled") and not r.get("total"):
                        return
                    self.events.put(("dpi_result", seq, k, mm["args"], r))
                    # 12+ из 13 (в т.ч. YouTube 5/6 + Discord 7/7) — способ рабочий, подбор останавливаем
                    if int(r.get("total") or 0) >= 12:
                        cancel.set()
                        with lock:
                            q.clear()
                        return

            n_workers = 1 if single else min(DPI_SCAN_WORKERS, len(todo))
            threads = [threading.Thread(target=worker, args=(i,), daemon=True, name=f"dpi-probe{i}") for i in range(n_workers)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.events.put(("dpi_scan_done", seq, single, len(todo)))

        threading.Thread(target=work, daemon=True, name="dpi-scan").start()

    def _cancel_dpi_scan(self, silent: bool = False) -> bool:
        if not self.dpi_scanning:
            return False
        self._dpi_cancel.set()
        if not silent:
            self._append_log("Подбор способа прерван — беру лучший из уже проверенных.")
        return True

    def _on_dpi_result(self, seq: int, k: int, args: str, r: dict):
        if seq != self._dpi_seq:
            return
        res = dict(r)
        res["ts"] = time.time()
        self.dpi_results[args] = res
        self.dpi_progress += 1
        self._dpi_run_idx.append(k)
        name = ""
        if self.dpi_scan_single:
            name = self.dpi_checking_name
        else:
            for mm in self.dpi_methods:
                if mm["args"] == args:
                    name = mm["name"]
                    break
            if not name:
                name = f"Способ #{k + 1}"
        if not res.get("ok"):
            self._append_log(f"[ошибка] {name}: {res.get('err') or 'не удалось проверить'}")
        elif not res.get("cancelled") or res.get("total"):
            yt, dc, total, ms = int(res.get("yt", 0)), int(res.get("dc", 0)), int(res.get("total", 0)), int(res.get("ms", 0))
            mark = "OK " if total >= 12 else "нет"
            tail = " (прервано)" if res.get("cancelled") else ""
            fails = [str(h) for h in (res.get("fails") or []) if h]
            fails_txt = (" · не прошли: " + ", ".join(fails[:3])) if fails else ""
            self._append_log(f"[{mark}] {name}: сайты {total}/13 (YouTube {yt}/6, Discord {dc}/7) · {ms / 1000:.1f} с{tail}{fails_txt}")
            if res.get("ok") and not res.get("cancelled"):
                cand = (total, -ms, k, res)
                if self._dpi_best is None or (cand[0], cand[1]) > (self._dpi_best[0], self._dpi_best[1]):
                    self._dpi_best = cand
        self._refresh_status(force=True)

    def _finish_dpi_scan(self, seq: int, single: bool, total: int):
        if seq != self._dpi_seq:
            return
        self.dpi_scanning = False
        if self.busy or self.active_mode is not None or self._closing:
            self._refresh_status(force=True)
            return
        tested = sorted(set(k for k in self._dpi_run_idx if 0 <= k < len(self.dpi_methods)))
        best_idx, best_res, best_key = None, None, None
        for k in tested:
            r = self.dpi_results.get(self.dpi_methods[k]["args"])
            if not r or not r.get("ok") or r.get("cancelled"):
                continue
            key = (int(r.get("total", 0)), int(r.get("yt", 0)), -int(r.get("ms", 0)))
            if best_key is None or key > best_key:
                best_key, best_idx, best_res = key, k, r
        if best_res is not None:
            m = self.dpi_methods[best_idx]
            yt, dc, tt = int(best_res.get("yt", 0)), int(best_res.get("dc", 0)), int(best_res.get("total", 0))
            if single:
                self._append_log(f"Проверка «{m['name']}»: сайты {tt} из 13 (YouTube {yt}/6, Discord {dc}/7).")
                if tt < 12:
                    if tt <= 0:
                        self._append_log("Способ не работает — нажмите «Подобрать», чтобы найти рабочий.")
                    else:
                        self._append_log("Способ работает частично — нажмите «Подобрать», чтобы найти лучший.")
            else:
                if best_idx != self.dpi_selected or self.cfg.get("dpi_method") != m["args"]:
                    self.dpi_selected = best_idx
                    self.cfg["dpi_method"] = m["args"]
                    self.cfg["dpi_method_name"] = m["name"]
                    save_config(self.cfg)
                self._append_log(
                    f"Подбор способа завершён: проверено {len(tested)} из {total}, лучший — «{m['name']}» — сайты {tt} из 13 "
                    f"(YouTube {yt}/6, Discord {dc}/7), {int(best_res.get('ms', 0)) / 1000:.1f} с.")
                if tt < 12:
                    self._append_log("Способ с 12 из 13 сайтов не найден — выбран лучший из проверенных (дальше проверю его через VPN).")
        elif single or not self._dpi_cancel.is_set():
            self._append_log("Не удалось проверить способ — проверьте bin/byedpi/ciadpi.exe и интернет.")
        self._dpi_scan_auto = False
        self._refresh_status(force=True)

    def _refresh_dpi_methods(self, auto: bool = False):
        """«Обновить» / автообновление: загружает актуальные списки способов с GitHub (NetFix Mobile)."""
        if self.dpi_remote_loading or self.busy or self._closing:
            return
        if self.dpi_scanning and not auto:
            return
        self.dpi_remote_loading = True
        self._dpi_remote_seq += 1
        seq = self._dpi_remote_seq
        if not auto:
            self._append_log("Обновление способов обхода DPI с GitHub…")
        self._refresh_status(force=True)

        def work():
            try:
                items, err = byedpi_mod.fetch_remote_methods(timeout=15)
            except Exception as exc:  # noqa: BLE001
                items, err = [], str(exc)
            self.events.put(("dpi_remote", seq, items, err, auto))

        threading.Thread(target=work, daemon=True, name="dpi-remote").start()

    def _on_dpi_remote(self, seq: int, items: list, err: str, auto: bool):
        if seq != self._dpi_remote_seq:
            return
        self.dpi_remote_loading = False
        if items:
            self.dpi_cache = {"ts": time.time(), "items": items}
            before = len(self.dpi_methods)
            cur = self._dpi_sel()
            self._reload_dpi_methods(prefer_args=cur["args"] if cur else "")
            added = max(0, len(self.dpi_methods) - before)
            if not auto or added:
                self._append_log(f"Список способов обновлён: получено с GitHub {len(items)}, новых {added}.")
        elif not auto:
            self._append_log("Не удалось обновить способы с GitHub: " + (err or "нет ответа")[:160])
        self._refresh_status(force=True)

    def _copy_dpi_command(self):
        m = self._dpi_sel()
        if not m:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(m["args"])
            self.root.update()
            self._append_log(f"Команда способа «{m['name']}» скопирована в буфер обмена.")
        except tk.TclError as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось скопировать: {exc}", parent=self.root)

    def _add_dpi_method(self):
        if self.busy or self.dpi_scanning or self.probing:
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Добавить способ обхода DPI")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        w, h = 660, 340
        try:
            x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
            y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - h) // 2)
            dlg.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        tk.Label(dlg, text="Команда способа (аргументы ByeDPI)", bg=BG, fg=TEXT, font=self._font(15, "semibold"),
                 anchor="w").pack(fill="x", padx=20, pady=(16, 4))
        tk.Label(dlg, bg=BG, fg=TEXT2, font=self._font(10.5, "normal"), justify="left", anchor="w", wraplength=w - 40,
                 text="Вставьте строку аргументов, например:  -d1 -s1+s -f-1 -Qr -a1\n"
                      "Можно вставить и текст «Поделиться» из NetFix («Способ NetFix «Название» …») — название подхватится.\n"
                      "После добавления способ сразу проверится на YouTube (6 хостов) и Discord (7 хостов).").pack(fill="x", padx=20)
        box = tk.Frame(dlg, bg=CARD, highlightthickness=1, highlightbackground=CARD_BORDER)
        box.pack(fill="both", expand=True, padx=20, pady=10)
        txt = tk.Text(box, height=5, wrap="word", font=(self._fam_mono, -11), bg=CARD, fg=TEXT, relief="flat", bd=0,
                      highlightthickness=0, padx=10, pady=8, insertbackground=ACCENT, selectbackground=SEL_BG,
                      selectforeground=TEXT)
        txt.pack(fill="both", expand=True)
        txt.focus_set()
        btns = tk.Frame(dlg, bg=BG)
        btns.pack(fill="x", padx=20, pady=(0, 16))

        def submit():
            text = txt.get("1.0", "end-1c").strip()
            name, args = byedpi_mod.parse_shared_text(text)
            if not args:
                messagebox.showerror("Способ обхода DPI",
                                     "Не удалось распознать команду способа.\nНужны аргументы ByeDPI, начинающиеся с «-» "
                                     "(например: -d1 -s1+s -f-1 -Qr -a1).", parent=dlg)
                return
            existing = next((i for i, mm in enumerate(self.dpi_methods) if mm["args"] == args), None)
            if existing is not None:
                dlg.destroy()
                self._append_log("Такой способ уже есть в списке.")
                self._dpi_select(existing)
                return
            raw = list(self.cfg.get("dpi_user_methods") or [])
            base_name = name or f"Свой способ {len(raw) + 1}"
            raw.append({"name": base_name, "args": args})
            self.cfg["dpi_user_methods"] = raw
            save_config(self.cfg)
            dlg.destroy()
            self._reload_dpi_methods(prefer_args=args)
            m = self._dpi_sel()
            if m:
                self.cfg["dpi_method"] = m["args"]
                self.cfg["dpi_method_name"] = m["name"]
                save_config(self.cfg)
                self._append_log(f"Способ добавлен: «{m['name']}». Запускаю проверку…")
            self._refresh_status(force=True)
            self._start_dpi_scan(single=True)

        def paste():
            try:
                txt.insert("insert", self.root.clipboard_get())
            except tk.TclError:
                pass

        def mk_btn(parent, text, command, primary=False):
            return tk.Button(parent, text=text, command=command, relief="flat", bd=0, cursor="hand2",
                             font=self._font(10.5, "semibold"), bg=(ACCENT if primary else CARD),
                             fg=(ON_ACCENT if primary else TEXT), activebackground=(ACCENT_DARK if primary else BTN_HOVER),
                             activeforeground=(ON_ACCENT if primary else TEXT), highlightthickness=(0 if primary else 1),
                             highlightbackground=CARD_BORDER, padx=16, pady=7)

        mk_btn(btns, "Вставить из буфера", paste).pack(side="left")
        mk_btn(btns, "Отмена", dlg.destroy).pack(side="right")
        mk_btn(btns, "Проверить и добавить", submit, primary=True).pack(side="right", padx=(0, 8))
        try:
            dlg.grab_set()
        except tk.TclError:
            pass

    def _delete_dpi_method(self):
        m = self._dpi_sel()
        if not m or m.get("cat") != "user" or self.busy or self.dpi_scanning or self.probing:
            return
        if not messagebox.askyesno(APP_TITLE, f"Удалить способ «{m['name']}»?", parent=self.root):
            return
        raw = [it for it in (self.cfg.get("dpi_user_methods") or [])
               if isinstance(it, dict) and byedpi_mod.normalize_args(it.get("args", "")) != m["args"]]
        self.cfg["dpi_user_methods"] = raw
        if self.cfg.get("dpi_method") == m["args"]:
            self.cfg["dpi_method"] = ""
            self.cfg["dpi_method_name"] = ""
        self.dpi_results.pop(m["args"], None)
        save_config(self.cfg)
        self._reload_dpi_methods(prefer_args="")
        m2 = self._dpi_sel()
        if m2:
            self.cfg["dpi_method"] = m2["args"]
            self.cfg["dpi_method_name"] = m2["name"]
            save_config(self.cfg)
        self._append_log(f"Способ «{m['name']}» удалён.")
        self._refresh_status(force=True)

    def _obf_options(self) -> dict:
        return {"utls": self.cfg.get("obf_utls", "auto"), "fragment": self.cfg.get("obf_fragment", "off")}

    def _adv_options(self) -> dict:
        """Глубокая настройка (сохранённые значения) → параметры для sing-box."""
        domains, cidrs, _bad = split_direct_rules(self.cfg.get("direct_bypass", ""))
        return {
            "mtu": int(self.cfg.get("tun_mtu", 1500)),
            "stack": self.cfg.get("tun_stack", "mixed"),
            "strict": bool(self.cfg.get("strict_route", True)),
            "doh": self.cfg.get("doh", "cloudflare"),
            "log_level": "info" if self.cfg.get("verbose_log") else "warn",
            "domains": domains,
            "cidrs": cidrs,
        }

    # --------------------------------------------------------- страница «Настройки»
    def _pills_row(self, cv: tk.Canvas, x: float, y_mid: float, options, selected: str, tag_prefix: str, command,
                   enabled: bool = True, h: int = 32, font_size: float = 10.6, gap: int = 8) -> float:
        """Ряд «пилюль» с выбором одного значения. Возвращает правую границу ряда."""
        f = self._font(font_size, "semibold")
        cx = x
        for value, label in options:
            w = self._measure(label, f) + 28
            tag = f"{tag_prefix}_{value}"
            sel = (value == selected)
            if sel:
                fill, outline, ow, fg = ACCENT, ACCENT, 1, ON_ACCENT
            else:
                fill = CARD if enabled else SOFT_DISABLED_BG
                outline = CARD_BORDER if enabled else BTN_DISABLED_BORDER
                ow, fg = 1, (TEXT if enabled else TEXT3)
            self._rr(cv, cx, y_mid - h / 2, cx + w, y_mid + h / 2, h / 2, fill, outline=outline, width=ow, tags=(tag,))
            cv.create_text(cx + w / 2, y_mid, text=label, font=f, fill=fg, tags=(tag,))
            if enabled:
                self._bind_click(cv, tag, lambda v=value: command(v))
            cx += w + gap
        return cx - gap

    def _draw_settings_scrollbar(self):
        cv = self.page_set
        try:
            cv.delete("sb")
            h = int(cv.winfo_height())
            if self._set_content_h <= h + 2:
                return
            w = int(cv.winfo_width())
            x = w - 11
            off = self._set_scroll
            top = 72
            track_h = h - 96
            thumb_h = max(36, int(track_h * h / self._set_content_h))
            max_off = self._set_content_h - h
            ty = top + int((track_h - thumb_h) * (off / max_off if max_off > 0 else 0.0))
            self._rr(cv, x - 3, off + top, x + 3, off + top + track_h, 3, SCROLL_TRACK, tags=("sb",))
            self._rr(cv, x - 3, off + ty, x + 3, off + ty + thumb_h, 3, SCROLL_THUMB, tags=("sb",))
        except tk.TclError:
            pass

    def _draw_settings(self):
        cv = self.page_set
        w, h = int(cv.winfo_width()), int(cv.winfo_height())
        if w < 200 or h < 200:
            return
        cv.delete("all")
        x0 = 34
        cw = w - 68

        cv.create_text(x0, 22, text="Настройки", anchor="nw", font=self._font(25, "semibold"), fill=TEXT)
        vf = self._font(11, "semibold")
        vtxt = f"Bypass Kit {VERSION}"
        vw = self._measure(vtxt, vf) + 36
        self._rr(cv, x0 + cw - vw, 24, x0 + cw, 58, 17, CARD, outline=CARD_BORDER, width=1)
        cv.create_text(x0 + cw - vw / 2, 41, text=vtxt, font=vf, fill=TEXT)

        # ---------------- ОФОРМЛЕНИЕ (тема)
        cv.create_text(x0 + 4, 86, text="ОФОРМЛЕНИЕ", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        th_y1, th_y2 = 100, 178
        self._card(cv, x0, th_y1, x0 + cw, th_y2, 22)
        th_mid = (th_y1 + th_y2) / 2
        cv.create_text(x0 + 24, th_mid - 11, text="Тема оформления", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, th_mid + 11, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Светлая или тёмная — применяется сразу (переключатель также в боковой панели)")
        tf = self._font(10.6, "semibold")
        th_w = sum(self._measure(lbl, tf) + 28 for _v, lbl in THEME_OPTIONS) + 8 * (len(THEME_OPTIONS) - 1)
        self._pills_row(cv, x0 + cw - 24 - th_w, th_mid, THEME_OPTIONS, self.theme, "theme", self._set_theme)

        # ---------------- ЗАПУСК
        cv.create_text(x0 + 4, 200, text="ЗАПУСК", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        c1y, c2y = 214, 350
        self._card(cv, x0, c1y, x0 + cw, c2y, 22)
        rows = (
            (c1y + 36, "bolt", "Подключаться автоматически при запуске",
             "Сразу включать VPN при открытии программы", self.auto_var, "t_auto", self._toggle_auto),
            (c1y + 102, "win", "Запускать при входе в Windows",
             "Задача в Планировщике с правами администратора — без запроса UAC при входе", self.autostart_var,
             "t_autostart", self._toggle_autostart),
        )
        cv.create_line(x0 + 84, c1y + 69, x0 + cw - 24, c1y + 69, fill=DIVIDER, width=1)
        for ry, icon, r_title, r_sub, var, tag, cmd in rows:
            self._icon_badge(cv, x0 + 44, ry, icon, 19)
            cv.create_text(x0 + 84, ry - 10, text=r_title, anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
            cv.create_text(x0 + 84, ry + 11, text=r_sub, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2)
            self._toggle(cv, x0 + cw - 24 - 48, ry, bool(var.get()), tag, cmd)

        # ---------------- ОБХОД И МАСКИРОВКА
        cv.create_text(x0 + 4, 372, text="ОБХОД И МАСКИРОВКА", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        b_y = 386
        blk_h = 86
        b_y2 = b_y + 8 + 3 * blk_h + 4
        self._card(cv, x0, b_y, x0 + cw, b_y2, 22)
        blk0 = b_y + 8
        # 1) способ обхода
        cv.create_text(x0 + 24, blk0 + 16, text="Способ обхода", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, blk0 + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Что использовать для выхода в интернет — то же, что плитки на странице «Подключение»")
        self._pills_row(cv, x0 + 24, blk0 + 62, [(k, MODE_TITLES[k]) for k in ("tor", "cf", "link", "dpi")],
                        self.selected_mode, "smode", self._select_mode, enabled=not self.busy)
        # 2) отпечаток TLS
        y2 = blk0 + blk_h
        cv.create_line(x0 + 24, y2, x0 + cw - 24, y2, fill=DIVIDER, width=1)
        cv.create_text(x0 + 24, y2 + 16, text="Отпечаток TLS (uTLS)", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, y2 + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Притворяться браузером при TLS-рукопожатии · Cloudflare Workers и свои конфиги")
        self._pills_row(cv, x0 + 24, y2 + 62, UTLS_OPTIONS, self.sel_utls, "utls", self._set_utls)
        # 3) фрагментация TLS
        y3 = y2 + blk_h
        cv.create_line(x0 + 24, y3, x0 + cw - 24, y3, fill=DIVIDER, width=1)
        cv.create_text(x0 + 24, y3 + 16, text="Фрагментация TLS (скрывание SNI)", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, y3 + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Дробит TLS-рукопожатие на части, чтобы DPI не увидел имя сервера · для Cloudflare Workers и своих конфигов")
        self._pills_row(cv, x0 + 24, y3 + 62, FRAG_OPTIONS, self.sel_fragment, "frag", self._set_fragment)

        # ---------------- TOR
        t_lab = b_y2 + 24
        cv.create_text(x0 + 4, t_lab, text="TOR", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        t_y = t_lab + 14
        custom = self.sel_bridge_mode == "custom"
        t_bottom = t_y + (258 if custom else 170)
        self._card(cv, x0, t_y, x0 + cw, t_bottom, 22)
        ry = t_y + 36
        self._icon_badge(cv, x0 + 44, ry, "port", 19)
        cv.create_text(x0 + 84, ry - 10, text="Локальный порт Tor SOCKS5", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 84, ry + 11, text="Диапазон 1024–65535 · применяется при следующем подключении к Tor",
                       anchor="w", font=self._font(10.2, "normal"), fill=TEXT2)
        ex2 = x0 + cw - 24
        ex1 = ex2 - 92
        self._rr(cv, ex1, ry - 18, ex2, ry + 18, 12, CARD, outline=CARD_BORDER, width=1)
        cv.create_window(ex1 + 2, ry, window=self.socks_box, width=88, height=32, anchor="w")
        cv.create_line(x0 + 24, t_y + 72, x0 + cw - 24, t_y + 72, fill=DIVIDER, width=1)
        yb = t_y + 76
        cv.create_text(x0 + 24, yb + 16, text="Мост Tor", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, yb + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Snowflake работает сразу. «Свои мосты» (obfs4, WebTunnel, snowflake) — если у вас есть строки мостов Tor")
        self._pills_row(cv, x0 + 24, yb + 62, BRIDGE_OPTIONS, self.sel_bridge_mode, "bridge",
                        self._set_bridge_mode, enabled=not self.busy)
        if custom:
            by1 = yb + 92
            by2 = by1 + 76
            self._rr(cv, x0 + 24, by1, x0 + cw - 24, by2, 12, INPUT_BG, outline=CARD_BORDER, width=1)
            cv.create_window(x0 + 25, (by1 + by2) / 2, window=self.bridges_box, width=cw - 50, height=72, anchor="w")
            self.root.after_idle(self._sync_bridges_placeholder)

        # ---------------- ДОПОЛНИТЕЛЬНО (глубокая настройка)
        a_lab = t_bottom + 24
        cv.create_text(x0 + 4, a_lab, text="ДОПОЛНИТЕЛЬНО · ГЛУБОКАЯ НАСТРОЙКА", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        a_y = a_lab + 14
        a_bottom = self._draw_advanced(cv, x0, cw, a_y)

        # ---------------- кнопки сохранения
        sy = a_bottom + 32
        self._pill_button(cv, x0, sy, "Сохранить настройки", "save_btn", self._save_settings, style="primary",
                          h=38, font_size=11.8, pad_x=20)
        if self.saved_text:
            sw = self._measure("Сохранить настройки", self._font(11.8, "semibold")) + 40
            cv.create_text(x0 + sw + 14, sy, text=self.saved_text, anchor="w", font=self._font(11.2, "semibold"), fill=GREEN)
        self._pill_button(cv, x0 + cw - 208, sy, "Открыть папку программы", "open_folder", self._open_app_folder,
                          style="secondary", h=38, font_size=11.2, pad_x=16, min_w=208)

        # ---------------- О ПРОГРАММЕ
        oy_lab = sy + 42
        cv.create_text(x0 + 4, oy_lab, text="О ПРОГРАММЕ", anchor="w", font=self._font(10, "semibold"), fill=TEXT3)
        c5y, c6y = oy_lab + 14, oy_lab + 100
        self._card(cv, x0, c5y, x0 + cw, c6y, 22)
        my = (c5y + c6y) / 2
        cv.create_text(x0 + 24, my - 11, text=f"Bypass Kit {VERSION}", anchor="w", font=self._font(13, "semibold"), fill=TEXT)
        cv.create_text(x0 + 24, my + 11, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                       text="Tor 0.4.9 · sing-box 1.14.12 · ByeDPI 0.17.3 · Windows 10/11 x64")
        badge = ("Права администратора", GREEN) if self.admin else ("Запущено без прав администратора", AMBER)
        bf = self._font(10.3, "semibold")
        bw = self._measure(badge[0], bf) + 42
        bx2 = x0 + cw - 22
        bx1 = bx2 - bw
        self._rr(cv, bx1, my - 15, bx2, my + 15, 15, SOFT_BG, outline=CARD_BORDER, width=1)
        cv.create_oval(bx1 + 14, my - 4.5, bx1 + 23, my + 4.5, fill=badge[1], outline="")
        cv.create_text(bx1 + 30, my, text=badge[0], anchor="w", font=bf, fill=TEXT)

        # ---------------- прокрутка (колесо мыши / тонкий ползунок справа)
        content_h = c6y + 24
        region_h = max(content_h, h)
        self._set_content_h = content_h
        try:
            cv.configure(scrollregion=(0, 0, w, region_h))
            max_off = max(0, content_h - h)
            self._set_scroll = max(0, min(self._set_scroll, max_off))
            cv.yview_moveto(self._set_scroll / region_h)
        except tk.TclError:
            pass
        self._draw_settings_scrollbar()

    def _draw_advanced(self, cv: tk.Canvas, x0: float, cw: float, top: float) -> float:
        """Секция «Дополнительно · глубокая настройка». Возвращает нижнюю границу карточки."""
        H = {"dns": 86, "mtu": 86, "stack": 86, "strict": 58, "direct": 132, "verify": 58,
             "autoprobe": 58, "probe": 104, "tor_timeout": 58, "verbose": 58}
        order = ["dns", "mtu", "stack", "strict", "direct", "verify", "autoprobe", "probe", "tor_timeout", "verbose"]
        card_y2 = top + 8 + sum(H[k] for k in order) + 6
        self._card(cv, x0, top, x0 + cw, card_y2, 22)
        y = top + 8
        first = True
        for k in order:
            bh = H[k]
            if not first:
                cv.create_line(x0 + 24, y, x0 + cw - 24, y, fill=DIVIDER, width=1)
            first = False
            if k == "dns":
                cv.create_text(x0 + 24, y + 16, text="DNS через VPN (DoH)", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Какой DNS-сервер использовать через VPN (DNS-over-HTTPS): Cloudflare, Google, Quad9 или AdGuard")
                self._pills_row(cv, x0 + 24, y + 62, DOH_OPTIONS, self.sel_doh, "doh", self._set_doh)
            elif k == "mtu":
                cv.create_text(x0 + 24, y + 16, text="MTU VPN-интерфейса", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Размер пакета TUN: 1500 — по умолчанию; 1400 или 1280 — если соединение рвётся на больших пакетах")
                self._pills_row(cv, x0 + 24, y + 62, MTU_OPTIONS, str(self.sel_mtu), "mtu", self._set_mtu)
            elif k == "stack":
                cv.create_text(x0 + 24, y + 16, text="Стек TUN", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="mixed — рекомендуется (быстрее); gvisor — изолированный TCP/IP-стек в пользовательском режиме")
                self._pills_row(cv, x0 + 24, y + 62, STACK_OPTIONS, self.sel_stack, "stack", self._set_stack)
            elif k == "strict":
                cv.create_text(x0 + 24, y + 21, text="Strict route (защита от утечек)", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 40, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Запрещает трафик мимо VPN, если туннель недоступен")
                self._toggle(cv, x0 + cw - 24 - 48, y + 29, bool(self.strict_var.get()), "t_strict", self._toggle_strict)
            elif k == "direct":
                cv.create_text(x0 + 24, y + 16, text="Напрямую мимо VPN", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Домены и IP-адреса, которые идут напрямую, минуя VPN (банки, госуслуги, локальные сервисы)")
                dy1, dy2 = y + 50, y + 124
                self._rr(cv, x0 + 24, dy1, x0 + cw - 24, dy2, 12, INPUT_BG, outline=CARD_BORDER, width=1)
                cv.create_window(x0 + 25, (dy1 + dy2) / 2, window=self.direct_box, width=cw - 50, height=72, anchor="w")
                self.root.after_idle(self._sync_direct_placeholder)
            elif k == "verify":
                cv.create_text(x0 + 24, y + 21, text="Проверять связь после включения", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 40, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Если через VPN нет интернета — подключение отменится с сообщением")
                self._toggle(cv, x0 + cw - 24 - 48, y + 29, bool(self.verify_var.get()), "t_verify", self._toggle_verify)
            elif k == "autoprobe":
                cv.create_text(x0 + 24, y + 21, text="Автоподбор при запуске (сервер / способ DPI)", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 40, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="«Свой сервер» → «Публичные»: выбрать самый быстрый сервер; «Обход DPI»: проверить способ и подобрать рабочий")
                self._toggle(cv, x0 + cw - 24 - 48, y + 29, bool(self.auto_probe_var.get()), "t_autoprobe", self._toggle_auto_probe)
            elif k == "probe":
                cv.create_text(x0 + 24, y + 16, text="Ранняя остановка подбора", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 35, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Хватит N рабочих серверов со скоростью не ниже X Мбит/с (0 — проверять весь список)")
                cy = y + 70
                rf = self._font(10.8, "normal")
                cx = x0 + 24
                t1, t2, t3 = "остановиться после", "рабочих со скоростью ≥", "Мбит/с"
                cv.create_text(cx, cy, text=t1, anchor="w", font=rf, fill=TEXT)
                cx += self._measure(t1, rf) + 8
                self._rr(cv, cx, cy - 17, cx + 64, cy + 17, 11, CARD, outline=CARD_BORDER, width=1)
                cv.create_window(cx + 2, cy, window=self.probe_count_box, width=60, height=30, anchor="w")
                cx += 64 + 10
                cv.create_text(cx, cy, text=t2, anchor="w", font=rf, fill=TEXT)
                cx += self._measure(t2, rf) + 8
                self._rr(cv, cx, cy - 17, cx + 64, cy + 17, 11, CARD, outline=CARD_BORDER, width=1)
                cv.create_window(cx + 2, cy, window=self.probe_mbps_box, width=60, height=30, anchor="w")
                cx += 64 + 8
                cv.create_text(cx, cy, text=t3, anchor="w", font=rf, fill=TEXT)
            elif k == "tor_timeout":
                cv.create_text(x0 + 24, y + 21, text="Таймаут подключения Tor", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 40, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Сколько секунд ждать подключения к сети Tor (20–900, по умолчанию 150)")
                ex2 = x0 + cw - 24
                ex1 = ex2 - 92
                self._rr(cv, ex1, y + 29 - 17, ex2, y + 29 + 17, 11, CARD, outline=CARD_BORDER, width=1)
                cv.create_window(ex1 + 2, y + 29, window=self.tor_timeout_box, width=88, height=30, anchor="w")
            elif k == "verbose":
                cv.create_text(x0 + 24, y + 21, text="Подробный журнал", anchor="w", font=self._font(12.8, "semibold"), fill=TEXT)
                cv.create_text(x0 + 24, y + 40, anchor="w", font=self._font(10.2, "normal"), fill=TEXT2,
                               text="Уровень info для sing-box и Tor: больше деталей в «Журнале» и файлах data\\vpn, data\\tor")
                self._toggle(cv, x0 + cw - 24 - 48, y + 29, bool(self.verbose_var.get()), "t_verbose", self._toggle_verbose)
            y += bh
        return card_y2

    def _icon_badge(self, cv: tk.Canvas, cx: float, cy: float, kind: str, r: float = 19):
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=ACCENT_LIGHT, outline="")
        if kind == "bolt":
            pts = [(2.5, -10.5), (-6.5, 1.0), (-0.5, 1.0), (-2.5, 10.5), (6.5, -1.5), (0.5, -1.5)]
            flat = []
            for px, py in pts:
                flat.extend((cx + px, cy + py))
            cv.create_polygon(flat, fill=ACCENT_DARK, outline=ACCENT_DARK, width=1, joinstyle="round")
        elif kind == "win":
            for dx in (-8, 1):
                for dy in (-8, 1):
                    self._rr(cv, cx + dx, cy + dy, cx + dx + 7, cy + dy + 7, 2, ACCENT_DARK)
        else:  # port - «разъём»
            self._rr(cv, cx - 9, cy - 7, cx + 9, cy + 4, 4, ACCENT_LIGHT, outline=ACCENT_DARK, width=2.2)
            cv.create_line(cx - 4, cy - 2.5, cx + 4, cy - 2.5, fill=ACCENT_DARK, width=2.2, capstyle="round")
            cv.create_line(cx, cy + 4, cx, cy + 10, fill=ACCENT_DARK, width=2.2, capstyle="round")

    # ------------------------------------------------------------ страница «Журнал»
    def _draw_log(self):
        cv = self.page_log
        w, h = int(cv.winfo_width()), int(cv.winfo_height())
        if w < 200 or h < 200:
            return
        cv.delete("all")
        x0 = 34
        cw = w - 68
        cv.create_text(x0, 22, text="Журнал", anchor="nw", font=self._font(25, "semibold"), fill=TEXT)
        self._pill_button(cv, x0 + cw - 104, 41, "Очистить", "clear_log", self._clear_log,
                          style="secondary", h=34, font_size=10.8, pad_x=16, min_w=104)
        cy1, cy2 = 76, h - 26
        self._card(cv, x0, cy1, x0 + cw, cy2, 22)
        cv.create_window(x0 + 18, cy1 + 16, window=self.log_box, width=cw - 36, height=(cy2 - cy1) - 32, anchor="nw")

    # ------------------------------------------------------------ выбор режима
    def _select_mode(self, mode: str):
        if self.busy or mode not in ("tor", "cf", "link", "dpi") or mode == self.selected_mode:
            return
        self._cancel_probe(silent=True)
        if self.dpi_scanning:
            self._cancel_dpi_scan(silent=True)
            self._dpi_seq += 1          # результаты прерванной проверки больше не применяем
            self.dpi_scanning = False
        self.selected_mode = mode
        self.cfg["mode"] = mode
        save_config(self.cfg)
        self._append_log(f"Способ подключения: {MODE_TITLES[mode]}.")
        if self.active_mode is not None and self.active_mode != mode and not self.busy:
            # переключаемся на лету: останавливаем текущий режим и запускаем выбранный
            self._stop_active(then=mode)
        else:
            self._refresh_status(force=True)
        if mode == "dpi":
            self.root.after(150, self._maybe_dpi_autocheck)

    def _on_power_click(self):
        if self.busy:
            if self.busy_mode is not None:
                self._on_disable()
            return
        if self.probing and self.active_mode is None:
            messagebox.showinfo(APP_TITLE, "Идёт подбор сервера — подождите несколько секунд.", parent=self.root)
            return
        if self.dpi_scanning and self.active_mode is None:
            m = self._dpi_sel()
            r = self.dpi_results.get(m["args"]) if m else None
            if r is not None and r.get("ok") and not r.get("cancelled") and int(r.get("total", 0)) > 0:
                # уже есть проверенный способ — прерываем подбор и подключаемся с ним
                self._cancel_dpi_scan(silent=True)
                self._dpi_seq += 1
                self.dpi_scanning = False
            else:
                messagebox.showinfo(APP_TITLE, "Идёт подбор способа обхода DPI — подождите несколько секунд "
                                              "(кнопка «Остановить» прервёт подбор).", parent=self.root)
                return
        if self.active_mode is not None:
            self._on_disable()
        else:
            self._on_enable()

    def _toggle_auto(self):
        self.auto_var.set(not bool(self.auto_var.get()))
        self._refresh_status(force=True)

    def _toggle_autostart(self):
        self.autostart_var.set(not bool(self.autostart_var.get()))
        self._refresh_status(force=True)

    def _set_utls(self, value: str):
        if value not in UTLS_VALUES:
            return
        self.sel_utls = value
        self._refresh_status(force=True)

    def _set_fragment(self, value: str):
        if value not in FRAG_VALUES:
            return
        self.sel_fragment = value
        self._refresh_status(force=True)

    def _set_bridge_mode(self, value: str):
        if self.busy or value not in ("snowflake", "custom"):
            return
        self.sel_bridge_mode = value
        self._refresh_status(force=True)

    def _set_doh(self, value: str):
        if value not in DOH_VALUES:
            return
        self.sel_doh = value
        self._refresh_status(force=True)

    def _set_mtu(self, value: str):
        if value not in MTU_VALUES:
            return
        self.sel_mtu = value
        self._refresh_status(force=True)

    def _set_stack(self, value: str):
        if value not in STACK_VALUES:
            return
        self.sel_stack = value
        self._refresh_status(force=True)

    def _toggle_strict(self):
        self.strict_var.set(not bool(self.strict_var.get()))
        self._refresh_status(force=True)

    def _toggle_verify(self):
        self.verify_var.set(not bool(self.verify_var.get()))
        self._refresh_status(force=True)

    def _toggle_auto_probe(self):
        self.auto_probe_var.set(not bool(self.auto_probe_var.get()))
        self._refresh_status(force=True)

    def _toggle_verbose(self):
        self.verbose_var.set(not bool(self.verbose_var.get()))
        self._refresh_status(force=True)

    def _save_worker_url(self):
        self.cfg["worker_url"] = self.worker_var.get().strip()
        save_config(self.cfg)

    def _copy_worker_code(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.worker_code)
            self.root.update()
            self._append_log("Код Worker скопирован в буфер обмена (worker.generated.js).")
        except tk.TclError as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось скопировать: {exc}", parent=self.root)

    def _open_worker_file(self):
        try:
            os.startfile(WORKER_GENERATED)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"Не удалось открыть файл: {exc}", parent=self.root)

    def _open_app_folder(self):
        try:
            os.startfile(ROOT)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"Не удалось открыть папку: {exc}", parent=self.root)

    # ------------------------------------------------------------------ журнал
    def _append_log(self, text: str):
        line = f"[{time.strftime('%H:%M:%S')}] {text}"
        try:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            total = int(self.log_box.index("end-1c").split(".")[0])
            if total > 500:
                self.log_box.delete("1.0", f"{total - 500}.0")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        except tk.TclError:
            pass

    def _clear_log(self):
        try:
            self.log_box.configure(state="normal")
            self.log_box.delete("1.0", "end")
            self.log_box.configure(state="disabled")
        except tk.TclError:
            pass

    # ------------------------------------------------------- включение / отключение
    def _auto_connect(self):
        if not self.busy and self.active_mode is None and self.admin:
            self._start_mode(self.selected_mode)

    def _on_enable(self):
        if self.busy:
            return
        if not self.admin:
            messagebox.showwarning(APP_TITLE, "Запустите BypassKit.exe и подтвердите запрос администратора.", parent=self.root)
            return
        mode = self.selected_mode
        if self.active_mode == mode:
            return
        if self.active_mode is not None:
            self._stop_active(then=mode)
        else:
            self._start_mode(mode)

    def _on_disable(self):
        if self.busy:
            # отмена текущего подключения
            if self.busy_mode == "tor":
                self._cancel_event.set()
                self._append_log("Отмена подключения…")
                # если Tor уже запущен — сразу убиваем его, ожидание bootstrap проснётся;
                # sing-box остановит поток подключения, увидев отмену
                self.tor.stop()
            elif self.busy_mode in ("cf", "link", "dpi"):
                self._cancel_event.set()
                self._append_log("Отмена подключения…")
                self.singbox.stop()
                self.byedpi.stop()
            return
        if self.active_mode is None:
            return
        self._stop_active()

    def _start_mode(self, mode: str):
        if self.busy:
            return
        if mode == "cf":
            url = self.worker_var.get().strip()
            host = normalize_worker_host(url)
            if not host or "." not in host:
                messagebox.showwarning(APP_TITLE, "Вставьте адрес Worker вида https://имя.аккаунт.workers.dev", parent=self.root)
                self._switch_page("conn")
                self.worker_entry.focus_set()
                return
            self.cfg["worker_url"] = url
            save_config(self.cfg)
        elif mode == "link":
            if not self.link_items or not (0 <= self.link_selected < len(self.link_items)):
                messagebox.showwarning(
                    APP_TITLE,
                    "Вставьте ссылку-конфигурацию (vless://, hysteria2://, ss://…) или выберите сервер из подписки.\n"
                    "Кнопка «Публичные» загрузит бесплатные списки серверов для РФ.", parent=self.root)
                self._switch_page("conn")
                self.link_entry.focus_set()
                return
        elif mode == "dpi":
            if not self._dpi_sel():
                messagebox.showwarning(APP_TITLE, "Нет доступных способов обхода DPI — нажмите «Обновить».", parent=self.root)
                return
        self._cancel_probe(silent=True)
        self._cancel_event = threading.Event()
        cancel = self._cancel_event
        self.busy = True
        self.busy_mode = mode
        self.ip_text = "—"
        self.check_text = ""
        self._check_good = None
        self._append_log(f"Подключение: {MODE_TITLES[mode]}…")
        self._refresh_status(force=True)

        if mode == "tor":
            socks = int(self.cfg["tor_socks"])
            self.tor.socks_port = socks
            self.tor.bridge_mode = self.cfg.get("tor_bridge_mode", "snowflake")
            self.tor.custom_bridges = self.cfg.get("tor_bridges", "")
            self.tor.verbose = bool(self.cfg.get("verbose_log", False))
            self.tor.progress = 0
            adv = self._adv_options()
            tor_timeout = int(self.cfg.get("tor_timeout", 150))

            def work_tor():
                # 1) Сначала поднимаем TUN: транспорт Snowflake (lyrebird) стартует уже под TUN,
                #    поэтому его UDP-сессии целиком идут через direct-правило sing-box.
                #    Домены бутстрапа Snowflake резолвятся напрямую (dns-direct), иначе замкнутый круг.
                ok_s = self.singbox.start_tor(socks, adv=adv)
                if cancel.is_set():
                    self.singbox.stop()
                    self.tor.stop()
                    self.events.put(("started", "tor", False, "отменено"))
                    return
                if not ok_s:
                    detail = self.singbox.read_log(300).replace("\n", " | ")
                    self.singbox.stop()
                    self.events.put(("started", "tor", False, "VPN-ядро не запустилось" + (f": {detail}" if detail else "")))
                    return
                # 2) Затем Tor: как только SOCKS5-порт Tor поднят, весь трафик TUN идёт в него,
                #    а DNS — через DoH поверх того же туннеля Tor.
                ok_t = self.tor.start(timeout=tor_timeout, wait=True)
                if cancel.is_set():
                    self.tor.stop()
                    self.singbox.stop()
                    self.events.put(("started", "tor", False, "отменено"))
                    return
                if not ok_t:
                    status = self.tor.status
                    self.tor.stop()
                    self.singbox.stop()
                    self.events.put(("started", "tor", False, status))
                    return
                self.events.put(("started", "tor", True, ""))

            threading.Thread(target=work_tor, daemon=True, name="tor-start").start()
        elif mode == "cf":
            host = normalize_worker_host(self.worker_var.get())
            obf = self._obf_options()
            adv = self._adv_options()
            verify = bool(self.cfg.get("verify_after_connect", True))

            def work_cf():
                ok = self.singbox.start_cf(self.cfg["uuid"], self.cfg["ws_path"], host, obf=obf, adv=adv)
                if cancel.is_set():
                    self.singbox.stop()
                    self.events.put(("started", "cf", False, "отменено"))
                    return
                if not ok:
                    detail = self.singbox.read_log(300).replace("\n", " | ")
                    self.events.put(("started", "cf", False, self.singbox.status + (f": {detail}" if detail else "")))
                    return
                if verify:
                    code, _sec, out = curl_direct("https://api.ipify.org", timeout=12, code_only=False)
                    if cancel.is_set():
                        self.singbox.stop()
                        self.events.put(("started", "cf", False, "отменено"))
                        return
                    if code == "200" and out:
                        self.events.put(("started", "cf", True, out))
                    else:
                        self.singbox.stop()
                        self.events.put(("started", "cf", False,
                                         "Worker не отвечает — проверьте адрес и код Worker (или отключите «Проверять связь после включения»)"))
                    return
                self.events.put(("started", "cf", True, ""))

            threading.Thread(target=work_cf, daemon=True, name="cf-start").start()
        elif mode == "link":
            outbound = json.loads(json.dumps(self.link_items[self.link_selected]["outbound"]))
            obf = self._obf_options()
            adv = self._adv_options()
            verify = bool(self.cfg.get("verify_after_connect", True))
            dl_text = self._link_detail()

            def work_link():
                ok = self.singbox.start_link(outbound, obf=obf, adv=adv)
                if cancel.is_set():
                    self.singbox.stop()
                    self.events.put(("started", "link", False, "отменено"))
                    return
                if not ok:
                    detail = self.singbox.read_log(300).replace("\n", " | ")
                    self.events.put(("started", "link", False, self.singbox.status + (f": {detail}" if detail else "")))
                    return
                if not verify:
                    self.events.put(("started", "link", True, ""))
                    return
                # проверяем, что через выбранный сервер действительно есть интернет
                code, _sec, out = curl_direct("https://api.ipify.org", timeout=12, code_only=False)
                if cancel.is_set():
                    self.singbox.stop()
                    self.events.put(("started", "link", False, "отменено"))
                    return
                if code == "200" and out:
                    self.events.put(("started", "link", True, out))
                else:
                    self.singbox.stop()
                    self.events.put(("started", "link", False,
                                     f"сервер {dl_text} не отвечает — выберите другой или нажмите «Подобрать»"))

            threading.Thread(target=work_link, daemon=True, name="link-start").start()
        elif mode == "dpi":
            m = self._dpi_sel()
            if not m:
                self.busy = False
                self.busy_mode = None
                self._refresh_status(force=True)
                return
            dpi_args = m["args"]
            dpi_port = int(self.cfg.get("dpi_port", 1088))
            adv = self._adv_options()
            verify = bool(self.cfg.get("verify_after_connect", True))

            def work_dpi():
                # При включённой проверке связи: если YouTube через выбранный способ не открылся,
                # автоматически пробуем следующие лучшие способы из уже проверенных (до DPI_VERIFY_MAX_ATTEMPTS).
                cur = m
                tried = [dpi_args]
                attempts = 0
                while True:
                    attempts += 1
                    fail_msg = ""
                    # 1) физический IP вычисляем до поднятия TUN: ciadpi запускается с «-I <ip>»,
                    #    чтобы его пакеты с обманом DPI уходили в сеть напрямую, а не в TUN;
                    conn_ip = local_source_ip()
                    ok_b = self.byedpi.start(cur["args"], dpi_port, conn_ip=conn_ip)
                    if cancel.is_set():
                        self.byedpi.stop()
                        self.singbox.stop()
                        self.events.put(("started", "dpi", False, "отменено"))
                        return
                    if not ok_b:
                        fail_msg = self.byedpi.status
                    else:
                        # 2) TUN → SOCKS5 ciadpi (127.0.0.1:<порт>)
                        ok_s = self.singbox.start_dpi(self.byedpi.port, adv=adv)
                        if cancel.is_set():
                            self.byedpi.stop()
                            self.singbox.stop()
                            self.events.put(("started", "dpi", False, "отменено"))
                            return
                        if not ok_s:
                            detail = self.singbox.read_log(300).replace("\n", " | ")
                            self.byedpi.stop()
                            self.singbox.stop()
                            fail_msg = self.singbox.status + (f": {detail}" if detail else "")
                        elif not verify:
                            self.events.put(("started", "dpi", True, ""))
                            return
                        else:
                            # 3) проверяем, что YouTube действительно открывается через TUN с этим способом
                            code, _sec, err = curl_direct("https://www.youtube.com/", timeout=12)
                            if cancel.is_set():
                                self.byedpi.stop()
                                self.singbox.stop()
                                self.events.put(("started", "dpi", False, "отменено"))
                                return
                            if code in ("200", "301", "302"):
                                self.events.put(("started", "dpi", True, ""))
                                return
                            self.events.put(("log", "YouTube через VPN не открылся: HTTP " + (code or "—")
                                             + (f" ({str(err)[:80]})" if err else "")))
                            self.byedpi.stop()
                            self.singbox.stop()
                            fail_msg = "YouTube не открывается через выбранный способ — нажмите «Подобрать» или выберите другой способ"
                    # не прошло — берём следующий способ из проверенных
                    nxt = (next_dpi_candidate(self.dpi_methods, self.dpi_results, tried)
                           if (verify and attempts < DPI_VERIFY_MAX_ATTEMPTS) else None)
                    if nxt is None:
                        if verify and attempts > 1:
                            fail_msg = (f"YouTube не открывается ни через один из проверенных способов ({len(tried)} шт.) — "
                                        "нажмите «Подобрать» или используйте «Свой сервер»")
                        self.events.put(("started", "dpi", False, fail_msg))
                        return
                    nxt_idx, nxt_m = nxt
                    tried.append(nxt_m["args"])
                    self.events.put(("log", f"Способ «{cur['name']}» не прошёл проверку — пробую «{nxt_m['name']}» "
                                            f"(попытка {attempts + 1} из {DPI_VERIFY_MAX_ATTEMPTS})…"))
                    self.events.put(("dpi_fallback", nxt_idx, nxt_m["args"], nxt_m["name"]))
                    cur = nxt_m

            threading.Thread(target=work_dpi, daemon=True, name="dpi-start").start()

    def _stop_active(self, then: str | None = None):
        mode = self.active_mode
        if mode is None:
            if then:
                self._start_mode(then)
            return
        if self.busy:
            return
        self.busy = True
        self.busy_mode = None
        self._append_log("Отключение…")
        self._refresh_status(force=True)

        def work():
            try:
                self.singbox.stop()
                self.tor.stop()
                self.byedpi.stop()
                # сбрасываем DNS-кеш, чтобы после отключения не оставалось «залипших» маршрутов/имён
                try:
                    subprocess.run(["ipconfig", "/flushdns"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=CREATE_NO_WINDOW, timeout=8)
                except Exception:  # noqa: BLE001
                    pass
            finally:
                self.events.put(("stopped", mode, then))

        threading.Thread(target=work, daemon=True, name="stop").start()

    # ---------------------------------------------------------------- проверки
    def _check_sites(self):
        if self.checking or self.active_mode is None or self.busy:
            return
        self.checking = True
        self.check_text = "Проверка…"
        self._check_good = None
        self._append_log("Проверка доступа к сайтам через VPN…")
        self._refresh_status(force=True)

        def work():
            code, _sec, out = curl_direct("https://api.ipify.org", timeout=20, code_only=False)
            ip = out if out and code == "200" else "не определён"
            self.events.put(("ip", ip))
            self.events.put(("log", f"Внешний IP: {ip}"))
            ok_count = 0
            for label, url in CHECK_HOSTS:
                code, sec, err = curl_direct(url, timeout=15)
                good = code.isdigit() and code != "000" and (int(code) < 400 or code in ("401", "403", "429"))
                if good:
                    ok_count += 1
                mark = "OK " if good else "нет"
                extra = f" ({err})" if (err and not good) else ""
                self.events.put(("log", f"[{mark}] {label:<12} HTTP {code}  {sec:.1f} с{extra}"))
            self.events.put(("check_done", ok_count, len(CHECK_HOSTS)))

        threading.Thread(target=work, daemon=True, name="checks").start()

    # ------------------------------------------------------------- события/тик
    def _drain_events(self):
        if self._closing:
            return
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "log":
                    self._append_log(ev[1])
                elif kind == "started":
                    _, mode, ok, msg = ev
                    self.busy = False
                    self.busy_mode = None
                    if ok:
                        self.active_mode = mode
                        self._append_log(f"Подключено: {MODE_TITLES[mode]}. VPN-интерфейс {IFACE_NAME} активен.")
                        if mode == "link" and msg:
                            self.ip_text = msg
                            self._append_log(f"Внешний IP: {msg}")
                        else:
                            self._fetch_ip_async()
                    else:
                        self.active_mode = None
                        if msg == "отменено":
                            self._append_log("Подключение отменено.")
                        else:
                            self._append_log(f"Не удалось подключиться: {msg}")
                    self._refresh_status(force=True)
                elif kind == "sub":
                    _, seq, url, text, err = ev
                    self._on_sub_loaded(seq, url, text, err)
                elif kind == "probe_progress":
                    _, seq, done, total, ok = ev
                    if seq == self._probe_seq and self.probing and done != self.probe_done:
                        self.probe_done, self.probe_total, self.probe_ok = done, total, ok
                        self._refresh_status()
                elif kind == "probe_done":
                    _, seq, cands, results = ev
                    if seq != self._probe_seq:
                        continue
                    self.probing = False
                    self._finish_probe(cands, results)
                elif kind == "dpi_result":
                    _, seq, k, args, r = ev
                    self._on_dpi_result(seq, k, args, r)
                elif kind == "dpi_scan_done":
                    _, seq, single, total = ev
                    self._finish_dpi_scan(seq, single, total)
                elif kind == "dpi_fallback":
                    _, idx, args, name = ev
                    if 0 <= idx < len(self.dpi_methods):
                        self.dpi_selected = idx
                        self.cfg["dpi_method"] = args
                        self.cfg["dpi_method_name"] = name
                        save_config(self.cfg)
                    self._refresh_status(force=True)
                elif kind == "dpi_remote":
                    _, seq, items, err, auto = ev
                    self._on_dpi_remote(seq, items, err, auto)
                elif kind == "stopped":
                    _, mode, then = ev
                    if self.active_mode == mode:
                        self.active_mode = None
                    self.ip_text = "—"
                    self.busy = False
                    self.busy_mode = None
                    self._append_log("Отключено. VPN-интерфейс остановлен.")
                    self._refresh_status(force=True)
                    if then:
                        self._start_mode(then)
                elif kind == "check_done":
                    self.checking = False
                    self._append_log(f"Проверка завершена: доступно {ev[1]} из {ev[2]}.")
                    self.check_text = f"Доступно {ev[1]} из {ev[2]}"
                    self._check_good = ev[1] == ev[2]
                    self._refresh_status(force=True)
                elif kind == "ip":
                    if self.active_mode is not None:
                        self.ip_text = ev[1]
                        self._refresh_status(force=True)
        except queue.Empty:
            pass
        self.root.after(70, self._drain_events)

    def _fetch_ip_async(self):
        mode_now = self.active_mode

        def work():
            code, _sec, out = curl_direct("https://api.ipify.org", timeout=15, code_only=False)
            if self.active_mode == mode_now and self.active_mode is not None:
                self.events.put(("ip", out if (code == "200" and out) else "не определён"))

        threading.Thread(target=work, daemon=True, name="ip").start()

    def _tick(self):
        if self._closing:
            return
        try:
            # ядро упало во время ожидания Tor — отменяем подключение, не дожидаясь таймаута
            if self.busy and self.busy_mode == "tor" and self.tor.is_running() and not self.singbox.is_running():
                self._append_log("VPN-ядро неожиданно завершилось — отменяю подключение.")
                self._cancel_event.set()
                self.tor.stop()
            # ядро или Tor неожиданно завершились — аварийно выключаем
            if self.active_mode is not None and not self.busy:
                if not self.singbox.is_running():
                    self._append_log("VPN-ядро завершилось — отключаю.")
                    self._stop_active()
                elif self.active_mode == "tor" and not self.tor.is_running():
                    self._append_log("Tor завершился — отключаю.")
                    self._stop_active()
                elif self.active_mode == "dpi" and not self.byedpi.is_running():
                    self._append_log("ByeDPI завершился — отключаю.")
                    self._stop_active()
            self._refresh_status()
        finally:
            self.root.after(200, self._tick)

    # ------------------------------------------------------ отрисовка состояния
    def _refresh_status(self, force: bool = False):
        if self._closing:
            return
        if self.busy:
            dot = AMBER
        elif self.active_mode is not None:
            dot = GREEN
        else:
            dot = GRAY_DOT
        p = int(getattr(self.tor, "progress", 0) or 0) if (self.busy and self.busy_mode == "tor") else 0
        phase = int(time.time() * 5) % 12 if self.busy else 0
        state = (self.busy, self.busy_mode, self.active_mode, self.selected_mode, self.ip_text, self.checking,
                 self.check_text, self._check_good, self.admin, p, phase, self.saved_text,
                 bool(self.auto_var.get()), bool(self.autostart_var.get()), dot, self.cfg.get("tor_socks"),
                 self.link_source, self.link_selected, len(self.link_items), self.link_loading, self.link_error,
                 self.probing, self.probe_done, self.probe_ok, self.probe_total,
                 self.sel_utls, self.sel_fragment, self.sel_bridge_mode,
                 self.sel_doh, self.sel_mtu, self.sel_stack,
                 bool(self.strict_var.get()), bool(self.verify_var.get()),
                 bool(self.auto_probe_var.get()), bool(self.verbose_var.get()),
                 self._link_display_title(), self._link_detail(),
                 self.dpi_selected, len(self.dpi_methods), self.dpi_scanning, self.dpi_scan_single,
                 self.dpi_progress, self.dpi_total, self.dpi_checking_name,
                 (self._dpi_best[0] if self._dpi_best else None), self.dpi_remote_loading,
                 (self._dpi_sel() or {}).get("args", ""),
                 tuple(sorted((k, int(v.get("total", 0)), int(v.get("yt", 0)), int(v.get("dc", 0)), bool(v.get("ok")))
                              for k, v in self.dpi_results.items())),
                 self.theme)
        if not force and state == self._last_visual:
            return
        self._last_visual = state
        self._dot_color = dot
        try:
            want = "disabled" if self.busy else "normal"
            if str(self.worker_entry.cget("state")) != want:
                self.worker_entry.configure(state=want)
                self.worker_box.configure(bg=(ENTRY_DISABLED_BG if self.busy else CARD))
                self.worker_entry.configure(bg=(ENTRY_DISABLED_BG if self.busy else CARD))
            manual = self.link_source == "manual"
            lwant = "normal" if (manual and not self.busy and not self.probing) else "disabled"
            if str(self.link_entry.cget("state")) != lwant:
                self.link_entry.configure(state=lwant)
                lbg = CARD if lwant == "normal" else ENTRY_DISABLED_BG
                self.link_box.configure(bg=lbg)
                self.link_entry.configure(bg=lbg)
                sync_ph = getattr(self.link_box, "_placeholder_sync", None)
                if sync_ph is not None:
                    self.root.after_idle(sync_ph)
        except tk.TclError:
            pass
        self._draw_sidebar()
        if self._active_page == "conn":
            self._draw_conn()
        elif self._active_page == "settings":
            self._draw_settings()
        else:
            self._draw_log()

    # --------------------------------------------------------------- настройки
    def _save_settings(self):
        try:
            socks = int(self.socks_var.get().strip())
        except ValueError:
            messagebox.showerror("Настройки", "Порт должен быть целым числом.", parent=self.root)
            return
        if not (1024 <= socks <= 65535):
            messagebox.showerror("Настройки", "Порт должен быть в диапазоне 1024–65535.", parent=self.root)
            return
        try:
            stop_count = int(self.probe_count_var.get().strip())
            if not (0 <= stop_count <= 50):
                raise ValueError
        except ValueError:
            messagebox.showerror("Настройки", "Ранняя остановка подбора: целое число от 0 до 50 (0 — проверять все серверы).", parent=self.root)
            return
        try:
            stop_mbps = int(self.probe_mbps_var.get().strip())
            if not (0 <= stop_mbps <= 1000):
                raise ValueError
        except ValueError:
            messagebox.showerror("Настройки", "Порог скорости подбора: целое число от 0 до 1000 Мбит/с.", parent=self.root)
            return
        try:
            tor_timeout = int(self.tor_timeout_var.get().strip())
            if not (20 <= tor_timeout <= 900):
                raise ValueError
        except ValueError:
            messagebox.showerror("Настройки", "Таймаут Tor: целое число секунд от 20 до 900.", parent=self.root)
            return
        try:
            direct_text = self.direct_text.get("1.0", "end-1c").strip()
        except tk.TclError:
            direct_text = self.cfg.get("direct_bypass", "")
        _doms, _cidrs, bad_direct = split_direct_rules(direct_text)
        if bad_direct:
            messagebox.showerror("Настройки", "Не удалось разобрать «Напрямую мимо VPN»: " + ", ".join(bad_direct[:5]) +
                                 ".\nУкажите домены (example.ru) и IP/CIDR (10.0.0.0/8) через запятую или с новой строки.", parent=self.root)
            return
        want_auto_start = bool(self.autostart_var.get())
        if want_auto_start != autostart_enabled():
            try:
                set_autostart(want_auto_start)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Автозапуск", f"Не удалось изменить автозапуск:\n{exc}", parent=self.root)
                self.autostart_var.set(autostart_enabled())
                self._refresh_status(force=True)
                return
        changed_ports = int(self.cfg["tor_socks"]) != socks
        old_obf = (self.cfg.get("obf_utls"), self.cfg.get("obf_fragment"))
        old_bridge = (self.cfg.get("tor_bridge_mode"), self.cfg.get("tor_bridges"))
        old_adv = (self.cfg.get("doh"), self.cfg.get("tun_mtu"), self.cfg.get("tun_stack"), bool(self.cfg.get("strict_route", True)),
                   self.cfg.get("direct_bypass", ""), bool(self.cfg.get("verbose_log", False)))
        self.cfg["tor_socks"] = socks
        self.cfg["auto_connect"] = bool(self.auto_var.get())
        self.cfg["obf_utls"] = self.sel_utls
        self.cfg["obf_fragment"] = self.sel_fragment
        self.cfg["tor_bridge_mode"] = self.sel_bridge_mode
        try:
            self.cfg["tor_bridges"] = self.bridges_text.get("1.0", "end-1c").strip()
        except tk.TclError:
            pass
        self.cfg["doh"] = self.sel_doh
        self.cfg["tun_mtu"] = int(self.sel_mtu)
        self.cfg["tun_stack"] = self.sel_stack
        self.cfg["strict_route"] = bool(self.strict_var.get())
        self.cfg["direct_bypass"] = direct_text
        self.cfg["verify_after_connect"] = bool(self.verify_var.get())
        self.cfg["auto_probe"] = bool(self.auto_probe_var.get())
        self.cfg["probe_stop_count"] = stop_count
        self.cfg["probe_min_mbps"] = stop_mbps
        self.cfg["tor_timeout"] = tor_timeout
        self.cfg["verbose_log"] = bool(self.verbose_var.get())
        self.tor.bridge_mode = self.cfg["tor_bridge_mode"]
        self.tor.custom_bridges = self.cfg["tor_bridges"]
        save_config(self.cfg)
        self.saved_text = "Сохранено"
        self._refresh_status(force=True)
        self._sync_bridges_placeholder()
        self._sync_direct_placeholder()
        if self._saved_job is not None:
            try:
                self.root.after_cancel(self._saved_job)
            except Exception:  # noqa: BLE001
                pass
        self._saved_job = self.root.after(2600, self._clear_saved_text)
        notes = []
        if changed_ports and self.active_mode == "tor":
            notes.append("Новый порт Tor применится при следующем подключении.")
        if (self.cfg["obf_utls"], self.cfg["obf_fragment"]) != old_obf and self.active_mode in ("cf", "link"):
            notes.append("Новая маскировка применится при следующем подключении.")
        if (self.cfg["tor_bridge_mode"], self.cfg["tor_bridges"]) != old_bridge and self.active_mode == "tor":
            notes.append("Новый мост Tor применится при следующем подключении.")
        new_adv = (self.cfg.get("doh"), self.cfg.get("tun_mtu"), self.cfg.get("tun_stack"), bool(self.cfg.get("strict_route", True)),
                   self.cfg.get("direct_bypass", ""), bool(self.cfg.get("verbose_log", False)))
        if new_adv != old_adv and self.active_mode is not None:
            notes.append("Глубокие настройки (DNS/TUN/маршрутизация) применятся при следующем подключении.")
        self._append_log("Настройки сохранены." + (" " + " ".join(notes) if notes else ""))

    def _clear_saved_text(self):
        self._saved_job = None
        self.saved_text = ""
        self._refresh_status(force=True)

    # ------------------------------------------------------------------ закрытие
    def on_close(self):
        self._closing = True
        try:
            # корректно останавливаем всё, что запущено, даже если окно закрыли во время подключения
            self._cancel_event.set()
            self._probe_seq += 1
            self._probe_cancel.set()
            self._dpi_seq += 1
            self._dpi_remote_seq += 1
            self._dpi_cancel.set()
            self.singbox.stop()
            self.tor.stop()
            self.byedpi.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def enable_dpi_awareness():
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass


def main():
    enable_dpi_awareness()
    root = tk.Tk()
    BypassApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

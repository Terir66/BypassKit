"""Управление системным прокси Windows (Internet Settings текущего пользователя).

Не требует прав администратора: меняются только параметры HKCU.
"""
from __future__ import annotations

import ctypes
import winreg

INTERNET_SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37

DEFAULT_BYPASS = "localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;172.21.*;172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;172.28.*;172.29.*;172.30.*;172.31.*;192.168.*;<local>"


def _notify():
    try:
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
        wininet.InternetSetOptionW(0, INTERNET_OPTION_REFRESH, 0, 0)
    except Exception:  # noqa: BLE001
        pass


def _read_value(name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return value
    except FileNotFoundError:
        return None
    except OSError:
        return None


def _write_value(name: str, value, value_type: int):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, value_type, value)


def get_state() -> dict:
    """Текущее состояние системного прокси (для восстановления)."""
    return {
        "ProxyEnable": int(_read_value("ProxyEnable") or 0),
        "ProxyServer": _read_value("ProxyServer") or "",
        "ProxyOverride": _read_value("ProxyOverride") or "",
    }


def is_enabled() -> bool:
    return bool(int(_read_value("ProxyEnable") or 0))


def enable(host: str = "127.0.0.1", port: int = 8118, bypass: str | None = None) -> None:
    _write_value("ProxyEnable", 1, winreg.REG_DWORD)
    _write_value("ProxyServer", f"{host}:{int(port)}", winreg.REG_SZ)
    _write_value("ProxyOverride", bypass if bypass is not None else DEFAULT_BYPASS, winreg.REG_SZ)
    _notify()


def disable() -> None:
    _write_value("ProxyEnable", 0, winreg.REG_DWORD)
    _notify()


def restore(state: dict) -> None:
    """Вернуть сохранённые ранее настройки."""
    try:
        _write_value("ProxyEnable", int(state.get("ProxyEnable", 0)), winreg.REG_DWORD)
        server = state.get("ProxyServer")
        if server is not None:
            _write_value("ProxyServer", str(server), winreg.REG_SZ)
        override = state.get("ProxyOverride")
        if override is not None:
            _write_value("ProxyOverride", str(override), winreg.REG_SZ)
        _notify()
    except OSError:
        pass

"""Разбор ссылок-конфигураций и подписок в outbound-объекты sing-box.

Поддерживаются ссылки: vless://, vmess://, trojan://, ss://, hysteria2:// (hy2://),
tuic://, anytls://, а также подписки — обычный список ссылок (по строке) или
base64-строка со списком (формат v2rayN / Happ / v2rayNG).
"""
from __future__ import annotations

import base64
import json
import re
import urllib.parse
import urllib.request

UTLS_FINGERPRINTS = {
    "chrome", "firefox", "edge", "safari", "360", "qq", "ios", "android", "random", "randomized",
    "chrome_psk", "chrome_psk_shuffle", "chrome_padding_psk_shuffle", "chrome_pq", "chrome_pq_psk",
}
_TLS_FP_MAP = {
    "chrome": "chrome", "firefox": "firefox", "safari": "safari", "ios": "ios", "android": "android",
    "edge": "edge", "360": "360", "qq": "qq", "random": "random", "randomized": "randomized",
    "hellogolang": "chrome", "golang": "chrome", "none": "", "": "",
}
_GOOGLE_FP = {"chrome": "chrome", "firefox": "firefox", "safari": "safari", "ios": "ios", "android": "android",
              "edge": "edge", "360": "360", "qq": "qq", "random": "random", "randomized": "randomized"}


def _b64decode(s: str) -> str:
    s = s.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "replace")


def _norm_fp(fp: str, for_reality: bool = False) -> str:
    fp = (fp or "").strip().lower()
    if not fp:
        return "chrome"
    if fp in _GOOGLE_FP:
        return _GOOGLE_FP[fp]
    return "chrome" if for_reality else "chrome"


def _split_hostport(hostport: str, default_port: int = 443):
    hostport = hostport.strip().rstrip("/")
    if hostport.startswith("["):
        end = hostport.find("]")
        host = hostport[1:end]
        rest = hostport[end + 1:]
        port = int(rest[1:]) if rest.startswith(":") and rest[1:].isdigit() else default_port
        return host, port
    if ":" in hostport:
        host, _, p = hostport.rpartition(":")
        if p.isdigit():
            return host, int(p)
    return hostport, default_port


def _qs(query: str) -> dict:
    out = {}
    for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True):
        out.setdefault(k.lower(), v)
    return out


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _alpn(v: str):
    if not v:
        return None
    items = [x.strip() for x in v.split(",") if x.strip()]
    return items or None


def _tls(security: str, sni: str, host: str, fp: str, alpn: str, insecure: bool,
         pbk: str = "", sid: str = "", spx: str = "/", fp_override: str | None = None) -> dict | None:
    sec = (security or "").lower()
    if sec in ("", "none", "xtls"):
        if sec == "xtls":
            sec = "tls"
        else:
            return None
    tls: dict = {"enabled": True}
    name = sni or host
    if name:
        tls["server_name"] = name
    fingerprint = fp_override if fp_override is not None else _norm_fp(fp, sec == "reality")
    if fingerprint:
        tls["utls"] = {"enabled": True, "fingerprint": fingerprint}
    a = _alpn(alpn)
    if a:
        tls["alpn"] = a
    if insecure:
        tls["insecure"] = True
    if sec == "reality":
        tls["reality"] = {"enabled": True, "public_key": pbk, "short_id": sid or ""}
        if spx:
            tls["reality"]["short_id"] = sid or ""
    return tls


def _transport(net: str, path: str, host: str, service: str, header_type: str = "",
               ed: str = "", eh: str = "") -> dict | None:
    net = (net or "tcp").lower()
    if net == "ws":
        tr: dict = {"type": "ws", "path": path or "/"}
        if host:
            tr["headers"] = {"Host": host}
        if ed and str(ed).isdigit() and int(ed) > 0:
            tr["max_early_data"] = int(ed)
            tr["early_data_header_name"] = eh or "Sec-WebSocket-Protocol"
        return tr
    if net == "grpc":
        return {"type": "grpc", "service_name": service or path or ""}
    if net == "httpupgrade":
        tr = {"type": "httpupgrade", "path": path or "/"}
        if host:
            tr["host"] = host
        return tr
    if net in ("h2", "http"):
        tr = {"type": "http", "path": path or "/"}
        if host:
            tr["host"] = [h.strip() for h in host.split(",") if h.strip()]
        return tr
    return None


def _parse_vless(uri: str) -> dict | None:
    p = urllib.parse.urlsplit(uri)
    if not p.hostname or not p.port or not p.username:
        return None
    q = _qs(p.query)
    uuid = urllib.parse.unquote(p.username)
    security = q.get("security", "none")
    flow = q.get("flow", "")
    net = q.get("type", "tcp")
    host_hdr = q.get("host", "")
    tls = _tls(security, q.get("sni", "") or q.get("peer", ""), host_hdr,
               q.get("fp", ""), q.get("alpn", ""), _truthy(q.get("allowinsecure", q.get("insecure", "0"))),
               q.get("pbk", ""), q.get("sid", ""), q.get("spx", "/"))
    if security.lower() == "reality" and not q.get("pbk"):
        return None
    out: dict = {
        "type": "vless", "tag": "proxy", "server": p.hostname, "server_port": int(p.port), "uuid": uuid,
    }
    if flow in ("xtls-rprx-vision", "xtls-rprx-vision-udp443") and (net or "tcp").lower() == "tcp":
        out["flow"] = "xtls-rprx-vision"
    if tls:
        out["tls"] = tls
    tr = _transport(net, q.get("path", ""), host_hdr, q.get("servicename", ""), q.get("headertype", ""),
                    q.get("ed", ""), q.get("eh", ""))
    if tr:
        out["transport"] = tr
    elif (net or "").lower() in ("kcp", "quic", "xhttp", "splithttp"):
        return None
    return {"type": "vless", "title": urllib.parse.unquote(p.fragment) or p.hostname, "outbound": out}


def _parse_vmess(uri: str) -> dict | None:
    raw = uri[len("vmess://"):].split("#", 1)[0].strip()
    try:
        if raw.lower().startswith("vmess://"):
            raw = raw[len("vmess://"):]
        data = json.loads(_b64decode(raw) if not raw.startswith("{") else raw)
    except Exception:  # noqa: BLE001
        return None
    add = str(data.get("add", "")).strip()
    port = data.get("port")
    uid = str(data.get("id", "")).strip()
    if not add or not uid:
        return None
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None
    net = str(data.get("net", "tcp")).lower()
    out: dict = {
        "type": "vmess", "tag": "proxy", "server": add, "server_port": port, "uuid": uid,
        "security": str(data.get("scy") or data.get("security") or "auto"),
        "alter_id": int(data.get("aid") or 0),
    }
    tls_flag = str(data.get("tls", "")).lower()
    if tls_flag in ("tls", "reality", "1", "true"):
        tls = _tls("tls", str(data.get("sni", "") or ""), str(data.get("host", "") or ""),
                   str(data.get("fp", "") or ""), str(data.get("alpn", "") or ""),
                   bool(data.get("allowInsecure") or data.get("skip-cert-verify")))
        if tls:
            out["tls"] = tls
    tr = _transport(net, str(data.get("path", "") or ""), str(data.get("host", "") or ""),
                    str(data.get("path", "") or ""), str(data.get("type", "") or ""))
    if tr:
        out["transport"] = tr
    elif net not in ("tcp", ""):
        return None
    title = str(data.get("ps", "") or add)
    return {"type": "vmess", "title": title, "outbound": out}


def _parse_trojan(uri: str) -> dict | None:
    p = urllib.parse.urlsplit(uri)
    if not p.hostname or not p.port or not p.username:
        return None
    q = _qs(p.query)
    pw = urllib.parse.unquote(p.username)
    security = q.get("security", "tls")
    if security.lower() == "none":
        security = "tls"  # trojan всегда с TLS
    alpn = q.get("alpn", "") or ("h2,http/1.1" if q.get("type", "") == "grpc" else "")
    tls = _tls(security, q.get("sni", "") or q.get("peer", ""), q.get("host", ""), q.get("fp", ""),
               alpn, _truthy(q.get("allowinsecure", q.get("insecure", "0"))))
    if not tls:
        return None
    out: dict = {"type": "trojan", "tag": "proxy", "server": p.hostname, "server_port": int(p.port),
                 "password": pw, "tls": tls}
    tr = _transport(q.get("type", "tcp"), q.get("path", ""), q.get("host", ""), q.get("servicename", ""))
    if tr:
        out["transport"] = tr
    return {"type": "trojan", "title": urllib.parse.unquote(p.fragment) or p.hostname, "outbound": out}


def _parse_hysteria2(uri: str) -> dict | None:
    p = urllib.parse.urlsplit(uri)
    if not p.hostname:
        return None
    q = _qs(p.query)
    pw = urllib.parse.unquote(p.username or "") + ((":" + urllib.parse.unquote(p.password)) if p.password else "")
    if not pw:
        pw = urllib.parse.unquote(p.netloc.rsplit("@", 1)[0]) if "@" in p.netloc else ""
    if not pw:
        return None
    host = p.hostname
    port = p.port
    if not port:
        # hysteria2://pass@host:443 — порт обязателен; если нет — 443
        port = 443
    out: dict = {"type": "hysteria2", "tag": "proxy", "server": host, "server_port": int(port), "password": pw}
    mport = q.get("mport", "") or q.get("ports", "")
    if mport:
        ports = []
        for part in mport.split(","):
            part = part.strip()
            if re.fullmatch(r"\d+-\d+", part):
                a, b = part.split("-")
                ports.append(f"{a}:{b}")
            elif part.isdigit():
                ports.append(f"{part}:{part}")
        if ports:
            out.pop("server_port", None)
            out["server_ports"] = ports
            hop = q.get("hop_interval", "") or "30s"
            out["hop_interval"] = hop
    obfs = q.get("obfs", "").lower()
    if obfs in ("salamander", "gecko") and q.get("obfs-password"):
        out["obfs"] = {"type": obfs, "password": q["obfs-password"]}
    tls: dict = {"enabled": True}
    sni = q.get("sni", "") or q.get("peer", "")
    if sni:
        tls["server_name"] = sni
    if _truthy(q.get("insecure", q.get("allowinsecure", "0"))):
        tls["insecure"] = True
    a = _alpn(q.get("alpn", ""))
    if a:
        tls["alpn"] = a
    if q.get("pinsha256"):
        tls["certificate_public_key_sha256"] = [q["pinsha256"]]
    out["tls"] = tls
    return {"type": "hysteria2", "title": urllib.parse.unquote(p.fragment) or host, "outbound": out}


def _parse_tuic(uri: str) -> dict | None:
    p = urllib.parse.urlsplit(uri)
    if not p.hostname or not p.port or not p.username:
        return None
    q = _qs(p.query)
    tls: dict = {"enabled": True}
    if q.get("sni"):
        tls["server_name"] = q["sni"]
    alpn = _alpn(q.get("alpn", "")) or ["h3"]
    tls["alpn"] = alpn
    if _truthy(q.get("allow_insecure", q.get("insecure", "0"))):
        tls["insecure"] = True
    if q.get("fp"):
        tls["utls"] = {"enabled": True, "fingerprint": _norm_fp(q.get("fp", ""))}
    if _truthy(q.get("disable_sni", "0")):
        tls["disable_sni"] = True
    out: dict = {"type": "tuic", "tag": "proxy", "server": p.hostname, "server_port": int(p.port),
                 "uuid": urllib.parse.unquote(p.username), "password": urllib.parse.unquote(p.password or ""),
                 "congestion_control": q.get("congestion_control", "") or q.get("congestion", "") or "bbr",
                 "udp_relay_mode": q.get("udp_relay_mode", "") or "native", "tls": tls}
    return {"type": "tuic", "title": urllib.parse.unquote(p.fragment) or p.hostname, "outbound": out}


def _parse_anytls(uri: str) -> dict | None:
    p = urllib.parse.urlsplit(uri)
    if not p.hostname or not p.port or not p.username:
        return None
    q = _qs(p.query)
    tls = _tls("tls", q.get("sni", ""), "", q.get("fp", ""), q.get("alpn", ""),
               _truthy(q.get("insecure", q.get("allowinsecure", "0"))))
    out: dict = {"type": "anytls", "tag": "proxy", "server": p.hostname, "server_port": int(p.port),
                 "password": urllib.parse.unquote(p.username), "tls": tls or {"enabled": True}}
    return {"type": "anytls", "title": urllib.parse.unquote(p.fragment) or p.hostname, "outbound": out}


def _parse_ss(uri: str) -> dict | None:
    body = uri[len("ss://"):]
    frag = ""
    if "#" in body:
        body, frag = body.split("#", 1)
        frag = urllib.parse.unquote(frag)
    query = ""
    if "?" in body:
        body, query = body.split("?", 1)
    q = _qs(query)
    method = password = ""
    host = ""
    port = 0
    if "@" in body:
        userinfo, hostport = body.rsplit("@", 1)
        userinfo = urllib.parse.unquote(userinfo)
        if ":" in userinfo:
            method, password = userinfo.split(":", 1)
        else:
            try:
                dec = _b64decode(userinfo)
                if ":" in dec:
                    method, password = dec.split(":", 1)
                else:
                    return None
            except Exception:  # noqa: BLE001
                return None
        host, port = _split_hostport(hostport)
    else:
        try:
            dec = _b64decode(body)
        except Exception:  # noqa: BLE001
            return None
        if "@" not in dec:
            return None
        creds, hostport = dec.rsplit("@", 1)
        if ":" not in creds:
            return None
        method, password = creds.split(":", 1)
        host, port = _split_hostport(hostport)
    if not method or not host or not port:
        return None
    out: dict = {"type": "shadowsocks", "tag": "proxy", "server": host, "server_port": int(port),
                 "method": method, "password": password}
    plugin = q.get("plugin", "")
    if plugin:
        parts = [x for x in urllib.parse.unquote(plugin).split(";") if x]
        name = parts[0].lower()
        opts = ";".join(parts[1:])
        if name in ("obfs-local", "simple-obfs", "obfs"):
            out["plugin"] = "obfs-local"
            out["plugin_opts"] = opts
        elif name == "v2ray-plugin":
            out["plugin"] = "v2ray-plugin"
            out["plugin_opts"] = opts
        else:
            return None
    title = frag or host
    return {"type": "shadowsocks", "title": title, "outbound": out}


_PARSERS = (
    ("vless://", _parse_vless),
    ("vmess://", _parse_vmess),
    ("trojan://", _parse_trojan),
    ("hysteria2://", _parse_hysteria2),
    ("hy2://", _parse_hysteria2),
    ("tuic://", _parse_tuic),
    ("anytls://", _parse_anytls),
    ("ss://", _parse_ss),
)


def parse_share_link(uri: str) -> dict | None:
    """'vless://…' → {'type','title','outbound'} или None."""
    uri = (uri or "").strip()
    if not uri:
        return None
    low = uri.lower()
    for prefix, fn in _PARSERS:
        if low.startswith(prefix):
            try:
                return fn(uri)
            except Exception:  # noqa: BLE001
                return None
    return None


def looks_like_url(text: str) -> bool:
    return bool(re.match(r"^https?://", (text or "").strip(), re.I))


def decode_subscription(text: str) -> str:
    """Если подписка в base64 — декодирует; иначе возвращает как есть."""
    text = (text or "").strip()
    if not text:
        return ""
    if "://" in text[:2000]:
        return text
    compact = re.sub(r"\s+", "", text)
    if len(compact) >= 16 and re.fullmatch(r"[A-Za-z0-9+/=_\-]+", compact):
        try:
            dec = _b64decode(compact)
            if "://" in dec:
                return dec
        except Exception:  # noqa: BLE001
            pass
    return text


def parse_subscription_text(text: str) -> list[dict]:
    """Список ссылок (или base64) → список конфигураций."""
    text = decode_subscription(text)
    items: list[dict] = []
    seen = set()
    for line in re.split(r"[\r\n]+", text):
        line = line.strip()
        if not line or "://" not in line:
            continue
        item = parse_share_link(line)
        if not item:
            continue
        key = json.dumps(item["outbound"], sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        item["uri"] = line
        items.append(item)
    return items


def fetch_subscription(url: str, timeout: float = 15.0) -> str:
    """Скачивает текст подписки (http/https)."""
    url = (url or "").strip()
    if not looks_like_url(url):
        raise ValueError("нужен адрес http(s)://…")
    req = urllib.request.Request(url, headers={
        "User-Agent": "v2rayNG/1.9.16",
        "Accept": "*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(4 * 1024 * 1024)
    return raw.decode("utf-8", "replace")


def obfuscation_tls(tls: dict | None, fragment: bool = False, record_fragment: bool = False):
    """Добавляет к tls-объекту фрагментацию TLS (скрывает SNI от DPI)."""
    if not tls or not fragment:
        return
    tls["fragment"] = True
    tls["fragment_fallback_delay"] = "500ms"
    if record_fragment:
        tls["record_fragment"] = True

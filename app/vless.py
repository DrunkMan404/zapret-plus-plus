# -*- coding: utf-8 -*-
"""Разбор ссылок серверов в outbound для xray.

Имя модуля историческое: сначала понимали только vless://. Теперь ещё
trojan://, ss://, vmess:// и hysteria2:// - их продавцы кладут в подписку
вперемешку с vless, и серверов у человека оказывалось меньше, чем обещали.
"""

import base64
import json
from urllib.parse import urlparse, parse_qs, unquote

# Схемы, которые превращаем в outbound. Hysteria2 нужна версия ядра, где
# есть outbound "hysteria" (проверено на xray 26.3.27); на старом ядре
# `xray -test` отвергнет конфиг с таким сервером.
SCHEMES = ("vless://", "trojan://", "ss://", "vmess://", "hysteria2://", "hy2://")

# Поля, которые parse() кладёт в профиль. Замена ссылки (storage.relink)
# переписывает ровно их, а порт, группы и домены профиля не трогает.
FIELDS = ("link", "name", "protocol", "uuid", "password", "method", "host",
          "server_port", "security", "network", "flow", "sni", "fingerprint",
          "public_key", "short_id", "spider_x", "path", "ws_host",
          "service_name", "grpc_multi", "mode", "extra", "alpn",
          "obfs", "obfs_password", "pin_sha256")

# Секреты сервера. Их не отдаём в окно: оно живёт в обычной вкладке
# браузера, и что попало в неё, может попасть куда угодно.
SECRET_FIELDS = ("link", "uuid", "password", "public_key", "short_id", "spider_x",
                 "obfs_password")

# Названия транспорта в ссылках бывают старые: splithttp - прежнее имя
# xhttp, raw - новое имя tcp. Ядро понимает и так, но настройки ищет под
# своим именем, поэтому приводим к одному.
NETWORK_ALIASES = {"splithttp": "xhttp", "raw": "tcp"}


class BadLink(Exception):
    pass


def scheme_of(link):
    """vless, trojan, ss... или пустая строка, если это не ссылка."""
    head = link.strip().split("://", 1)
    if len(head) != 2 or not head[0] or not head[0].replace("-", "").isalnum():
        return ""
    return head[0].lower()


def _b64(text):
    t = "".join(text.split())
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)).decode("utf-8")


def _stream_fields(q):
    """Общие для vless и trojan параметры транспорта и шифрования."""
    def one(key, default=""):
        return q.get(key, [default])[0]

    network = one("type", "tcp").lower() or "tcp"
    network = NETWORK_ALIASES.get(network, network)
    return {
        "network": network,
        "sni": one("sni") or one("peer") or one("host"),
        "fingerprint": one("fp", "chrome"),
        "public_key": one("pbk"),
        "short_id": one("sid"),
        "spider_x": one("spx"),
        "path": unquote(one("path")),
        "ws_host": one("host"),
        "service_name": unquote(one("serviceName")),
        "grpc_multi": one("mode").lower() == "multi" and network == "grpc",
        # mode у xhttp: auto, packet-up, stream-up, stream-one
        "mode": one("mode") if network == "xhttp" else "",
        "extra": unquote(one("extra")) if network == "xhttp" else "",
        "alpn": unquote(one("alpn")),
    }


def _name(u):
    # имя после # обычно с эмодзи и процентным кодированием
    name = unquote(u.fragment) if u.fragment else ""
    return name or "%s:%s" % (u.hostname, _port(u))


def _port(u):
    try:
        return u.port or 443
    except ValueError:
        raise BadLink("В ссылке неверный порт")


def _parse_vless(link):
    u = urlparse(link)
    if not u.username:
        raise BadLink("В ссылке нет UUID")
    if not u.hostname:
        raise BadLink("В ссылке нет адреса сервера")
    q = parse_qs(u.query)
    p = {"link": link, "name": _name(u), "protocol": "vless",
         "uuid": unquote(u.username), "host": u.hostname,
         "server_port": _port(u),
         "security": q.get("security", ["none"])[0] or "none",
         "flow": q.get("flow", [""])[0]}
    p.update(_stream_fields(q))
    return p


def _parse_trojan(link):
    u = urlparse(link)
    if not u.username:
        raise BadLink("В ссылке нет пароля")
    if not u.hostname:
        raise BadLink("В ссылке нет адреса сервера")
    q = parse_qs(u.query)
    p = {"link": link, "name": _name(u), "protocol": "trojan",
         "password": unquote(u.username), "host": u.hostname,
         "server_port": _port(u),
         # trojan без шифрования не бывает: security не указан - значит tls
         "security": q.get("security", ["tls"])[0] or "tls", "flow": ""}
    p.update(_stream_fields(q))
    return p


def _parse_ss(link):
    """ss:// в двух видах.

    SIP002: ss://base64(метод:пароль)@host:port#имя (base64 бывает и без
    него, просто процентное кодирование). Старый: ss://base64(метод:пароль@
    host:port)#имя.
    """
    body = link.split("://", 1)[1]
    body, _, fragment = body.partition("#")
    body = body.split("?", 1)[0].rstrip("/")
    if "@" not in body:
        try:
            body = _b64(body)
        except Exception:
            raise BadLink("Ссылку ss:// не удалось раскодировать")
    userinfo, _, hostport = body.rpartition("@")
    userinfo = unquote(userinfo)
    if ":" not in userinfo:
        try:
            userinfo = _b64(userinfo)
        except Exception:
            raise BadLink("В ссылке ss:// не разобрать метод и пароль")
    method, _, password = userinfo.partition(":")
    u = urlparse("ss://x@" + hostport + ("#" + fragment if fragment else ""))
    if not method or not password:
        raise BadLink("В ссылке ss:// нет метода или пароля")
    if not u.hostname:
        raise BadLink("В ссылке нет адреса сервера")
    try:
        port = u.port
    except ValueError:
        port = None
    if not port:
        raise BadLink("В ссылке ss:// нет порта")
    return {"link": link, "name": _name(u), "protocol": "shadowsocks",
            "method": method.lower(), "password": password,
            "host": u.hostname, "server_port": port,
            "security": "none", "network": "tcp"}


def _parse_vmess(link):
    """vmess:// в двух видах: base64 с JSON (v2rayN) и ссылкой как у vless."""
    body = link.split("://", 1)[1]
    head = body.split("#", 1)[0].split("?", 1)[0]
    if "@" in head:
        u = urlparse(link)
        if not u.username or not u.hostname:
            raise BadLink("В ссылке vmess:// нет UUID или адреса")
        q = parse_qs(u.query)
        p = {"link": link, "name": _name(u), "protocol": "vmess",
             "uuid": unquote(u.username), "host": u.hostname,
             "server_port": _port(u), "method": "auto",
             "security": q.get("security", ["none"])[0] or "none", "flow": ""}
        p.update(_stream_fields(q))
        p["fingerprint"] = q.get("fp", [""])[0]
    else:
        try:
            j = json.loads(_b64(head))
        except Exception:
            raise BadLink("Ссылку vmess:// не удалось раскодировать")
        if not isinstance(j, dict) or not j.get("add") or not j.get("id"):
            raise BadLink("В ссылке vmess:// нет адреса или UUID")
        try:
            port = int(j.get("port") or 443)
        except (TypeError, ValueError):
            raise BadLink("В ссылке неверный порт")
        if not 0 < port < 65536:
            raise BadLink("В ссылке неверный порт")
        network = str(j.get("net") or "tcp").lower()
        network = NETWORK_ALIASES.get(network, network)
        security = "tls" if str(j.get("tls") or "").lower() == "tls" else "none"
        path = str(j.get("path") or "")
        p = {"link": link, "name": str(j.get("ps") or "") or "%s:%s" % (j["add"], port),
             "protocol": "vmess", "uuid": str(j["id"]), "host": str(j["add"]),
             "server_port": port, "method": str(j.get("scy") or "auto"),
             "security": security, "flow": "", "network": network,
             "sni": str(j.get("sni") or ""), "fingerprint": str(j.get("fp") or ""),
             "path": path if network != "grpc" else "",
             "ws_host": str(j.get("host") or ""),
             "service_name": path if network == "grpc" else "",
             "grpc_multi": network == "grpc" and str(j.get("type")) == "multi",
             "alpn": str(j.get("alpn") or "")}
        if network == "tcp" and str(j.get("type") or "none") not in ("none", ""):
            raise BadLink("vmess с маскировкой под HTTP ядро не поддерживает")
    if p["network"] not in ("tcp", "ws", "grpc", "httpupgrade", "xhttp"):
        raise BadLink("vmess с транспортом %s ядро не поддерживает" % p["network"])
    if p["security"] not in ("none", "tls"):
        raise BadLink("vmess с шифрованием %s не поддержано" % p["security"])
    return p


def _parse_hysteria2(link):
    u = urlparse(link)
    userinfo = u.netloc.rpartition("@")[0]
    if not userinfo:
        raise BadLink("В ссылке hysteria2:// нет пароля")
    if not u.hostname:
        raise BadLink("В ссылке нет адреса сервера")
    q = parse_qs(u.query)

    def one(k):
        return q.get(k, [""])[0]

    pin = one("pinSHA256").replace(":", "").lower()
    if pin and (len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin)):
        # Кривой отпечаток ядро отвергает вместе со всем конфигом
        raise BadLink("hysteria2: pinSHA256 должен быть sha256 (64 hex-символа)")
    if one("insecure") in ("1", "true") and not pin:
        # Ядро убрало allowInsecure: сервер с самоподписанным сертификатом
        # без отпечатка не заработает, и подсовывать его в пул незачем
        raise BadLink("hysteria2 без проверки сертификата (insecure) ядро не поддерживает")
    obfs = one("obfs").lower()
    if obfs and obfs != "salamander":
        raise BadLink("hysteria2 с obfs=%s не поддержан" % obfs[:20])
    return {"link": link, "name": _name(u), "protocol": "hysteria2",
            "password": unquote(userinfo), "host": u.hostname,
            "server_port": _port(u), "security": "tls", "network": "hysteria",
            "sni": one("sni") or u.hostname, "alpn": unquote(one("alpn")) or "h3",
            "obfs": obfs, "obfs_password": unquote(one("obfs-password")),
            "pin_sha256": pin}


def parse(link):
    """Ссылка сервера -> словарь с полями профиля.

    Возвращает то, что нужно и для генерации конфига, и для показа в окне.
    Ссылку храним целиком: если в ней окажется параметр, который мы пока
    не разбираем, его можно будет достать потом без перевбивания руками.
    """
    link = link.strip()
    scheme = scheme_of(link)
    if scheme == "vless":
        p = _parse_vless(link)
    elif scheme == "trojan":
        p = _parse_trojan(link)
    elif scheme == "ss":
        p = _parse_ss(link)
    elif scheme == "vmess":
        p = _parse_vmess(link)
    elif scheme in ("hysteria2", "hy2"):
        p = _parse_hysteria2(link)
    elif scheme:
        raise BadLink("Ссылки %s:// приложение пока не понимает - нужна "
                      "vless://, vmess://, trojan://, ss:// или hysteria2://" % scheme)
    else:
        raise BadLink("Ссылка должна начинаться с vless://, vmess://, trojan://, "
                      "ss:// или hysteria2://")
    for key in FIELDS:
        p.setdefault(key, "")
    return p


def public(p):
    """Профиль без секретов - для окна."""
    return {k: v for k, v in p.items() if k not in SECRET_FIELDS}


def _stream(p):
    stream = {"network": p.get("network") or "tcp"}

    security = p.get("security") or "none"
    if security == "reality":
        stream["security"] = "reality"
        stream["realitySettings"] = {
            "serverName": p.get("sni", ""),
            "fingerprint": p.get("fingerprint") or "chrome",
            "publicKey": p.get("public_key", ""),
            "shortId": p.get("short_id", ""),
            "spiderX": p.get("spider_x", ""),
        }
    elif security == "tls":
        stream["security"] = "tls"
        tls = {"serverName": p.get("sni", "")}
        if p.get("fingerprint"):
            tls["fingerprint"] = p["fingerprint"]
        if p.get("alpn"):
            tls["alpn"] = p["alpn"].split(",")
        stream["tlsSettings"] = tls

    network = stream["network"]
    if network == "ws":
        ws = {}
        if p.get("path"):
            ws["path"] = p["path"]
        if p.get("ws_host"):
            ws["headers"] = {"Host": p["ws_host"]}
        stream["wsSettings"] = ws
    elif network == "grpc":
        grpc = {"serviceName": p.get("service_name", "")}
        if p.get("grpc_multi"):
            grpc["multiMode"] = True
        stream["grpcSettings"] = grpc
    elif network == "httpupgrade":
        hu = {}
        if p.get("path"):
            hu["path"] = p["path"]
        if p.get("ws_host"):
            hu["host"] = p["ws_host"]
        stream["httpupgradeSettings"] = hu
    elif network == "xhttp":
        # Без path сервер xhttp ответит 404 на каждый запрос, и сервер в
        # окне значился бы «Не отвечает» при живом туннеле
        xh = {"path": p.get("path") or "/"}
        if p.get("ws_host"):
            xh["host"] = p["ws_host"]
        if p.get("mode"):
            xh["mode"] = p["mode"]
        if p.get("extra"):
            # extra - JSON с тонкой настройкой (xmux, заголовки...). Битый
            # просто пропускаем: без него работает, с ним - не запустится
            try:
                extra = json.loads(p["extra"])
                if isinstance(extra, dict):
                    xh["extra"] = extra
            except ValueError:
                pass
        stream["xhttpSettings"] = xh
    return stream


def to_outbound(p, tag):
    """Профиль -> outbound xray."""
    protocol = p.get("protocol") or "vless"

    if protocol == "hysteria2":
        tls = {"serverName": p.get("sni") or p["host"],
               "alpn": (p.get("alpn") or "h3").split(",")}
        if p.get("pin_sha256"):
            tls["pinnedPeerCertSha256"] = p["pin_sha256"]
        stream = {"network": "hysteria", "security": "tls", "tlsSettings": tls,
                  "hysteriaSettings": {"version": 2, "auth": p.get("password", "")}}
        if p.get("obfs") == "salamander":
            stream["finalmask"] = {"udp": [{"type": "salamander", "settings": {
                "password": p.get("obfs_password", "")}}]}
        return {"tag": tag, "protocol": "hysteria",
                "settings": {"version": 2, "address": p["host"],
                             "port": int(p["server_port"])},
                "streamSettings": stream}

    if protocol == "vmess":
        stream = _stream(p)
        if stream.get("security") == "tls" and not stream["tlsSettings"]["serverName"]:
            stream["tlsSettings"]["serverName"] = p.get("ws_host") or p["host"]
        return {"tag": tag, "protocol": "vmess",
                "settings": {"address": p["host"], "port": int(p["server_port"]),
                             "id": p["uuid"], "security": p.get("method") or "auto"},
                "streamSettings": stream}

    if protocol == "shadowsocks":
        return {
            "tag": tag,
            "protocol": "shadowsocks",
            "settings": {
                "address": p["host"],
                "port": int(p["server_port"]),
                "method": p.get("method", ""),
                "password": p.get("password", ""),
            },
        }

    if protocol == "trojan":
        return {
            "tag": tag,
            "protocol": "trojan",
            "settings": {
                "address": p["host"],
                "port": int(p["server_port"]),
                "password": p.get("password", ""),
            },
            "streamSettings": _stream(p),
        }

    settings = {
        "address": p["host"],
        "port": int(p["server_port"]),
        "id": p["uuid"],
        "encryption": "none",
    }
    # flow есть только у vision; пустое поле xray не любит
    if p.get("flow"):
        settings["flow"] = p["flow"]
    return {
        "tag": tag,
        "protocol": "vless",
        "settings": settings,
        "streamSettings": _stream(p),
    }

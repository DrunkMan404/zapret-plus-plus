# -*- coding: utf-8 -*-
"""Серверы и подписки: закрепление, замеры, запасные ссылки, импорт.

В server.py подключено одним ветвлением: `/api/servers/*` уходит в handle().
Опрос окна (state) сюда заходит только за чтением готового кэша: сами замеры
идут по кнопке и ничего не запускают на частых опросах (см. «Опрос окна не
должен запускать процессы» в docs/decisions.md). Исключение одно - замер
скорости, он по кнопке поднимает временное ядро.
"""

import concurrent.futures
import json
import os
import socket
import ssl
import subprocess
import threading
import time

import storage
import subs
import vless
import xrayconf

MAX_CHECK = 300                 # серверов за один замер
CHECK_TIMEOUT = 3.0
SPEED_URL = "https://speed.cloudflare.com/__down?bytes=30000000"
SPEED_SECONDS = 8.0
SPEED_MAX_BYTES = 30 * 1000 * 1000
MAX_BACKUPS = 5

_lock = threading.Lock()
_checks = {}                    # ключ (подписка или профиль) -> {"at", "rows"}
_speed_lock = threading.Lock()


def _log(text):
    """В журнал - только счёт и причины, никогда ссылки, ключи и адреса."""
    try:
        import server
        server.log(text)
    except Exception:
        pass


# ---------- закрепление группы за сервером ----------

def set_pin(data, body):
    """Закрепить группу (или снять закрепление). Меняет data на месте.

    Храним имя и отпечаток host:port. Двое одноимённых серверов различаются
    по адресу: имя без адреса в таком случае не годится, и просим указать
    адрес (fp)."""
    p = storage.find(data, body.get("id"))
    if not p:
        return 404, {"error": "Профиль не найден"}
    group = storage.find_group(p, body.get("group"))
    if not group:
        return 404, {"error": "Группа не найдена"}
    name = (body.get("server") or "").strip()
    if not name:
        if group.get("pin") and body.get("confirm_unpin") is not True:
            return 409, {"error": "Подтвердите снятие закрепления и переход на автовыбор"}
        group["pin"] = ""
        group["pin_fp"] = ""
        group.pop("pin_needs_selection", None)
        return 200, {"ok": True, "message":
                     "«%s» снова переключается автоматически" % group["name"]}
    pool = subs.servers_for(data, p)
    fp = (body.get("fp") or "").strip().lower()
    hits = [s for s in pool if s.get("name") == name
            and (not fp or subs.fingerprint(s) == fp)]
    if not hits:
        return 400, {"error": "Такого сервера в наборе нет"}
    if len(set(subs.fingerprint(s) for s in hits)) > 1:
        return 400, {"error": "Серверов с именем «%s» несколько - выберите по "
                              "адресу, а не по имени" % name}
    group["pin"] = name
    group["pin_fp"] = subs.fingerprint(hits[0])
    group.pop("pin_needs_selection", None)
    storage.assign_pin_port(data, group)
    return 200, {"ok": True, "message":
                 "«%s» закреплена за сервером %s" % (group["name"], name)}


def pool_view(data, profile):
    """Серверы пула без секретов: имя и отпечаток (для списка закрепления)."""
    return [{"name": s.get("name", ""), "fp": subs.fingerprint(s),
             "protocol": s.get("protocol") or "vless"}
            for s in subs.servers_for(data, profile)]


def state_extra(data):
    """Добавка к /api/state: пулы, нарушенные закрепления, последние замеры.

    Только чтение готового, без сети и процессов."""
    with _lock:
        cached = {k: dict(v) for k, v in _checks.items()}
    return {
        "pools": {p["id"]: pool_view(data, p) for p in data.get("profiles", [])},
        "pin_broken": subs.pin_report(data),
        "checks": cached,
        "extra_subs": {p["id"]: list(p.get("extra_sub_ids") or [])
                       for p in data.get("profiles", []) if p.get("extra_sub_ids")},
    }


def pin_problems(data=None):
    """Для уведомлений: [(ключ, текст)] по нарушенным закреплениям."""
    data = data or storage.load()
    out = []
    for pid, groups in subs.pin_report(data).items():
        p = storage.find(data, pid) or {}
        for gid, r in groups.items():
            g = storage.find_group(p, gid) or {}
            out.append(("%s:%s:%s:%s" % (pid, gid, r["state"], g.get("pin_fp", "")),
                        "Группа «%s»: %s" % (r["group"], r["text"])))
    return out


# ---------- задержка всех серверов ----------

def tcp_delay(host, port, timeout=CHECK_TIMEOUT):
    """Время установки TCP-соединения, мс. Не вышло - None. Без процессов."""
    started = time.time()
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
    except (OSError, ValueError):
        return None
    s.close()
    return max(1, int((time.time() - started) * 1000))


def check_pool(servers, connect=tcp_delay, workers=16):
    """Строки {name, fp, protocol, ok, ms, note}: быстрые первыми, недоступные
    последними. Hysteria2 ходит по UDP - TCP-замер про неё ничего не говорит,
    и честно пишем «не проверялся», а не «недоступен»."""
    servers = list(servers)[:MAX_CHECK]

    def one(srv):
        proto = srv.get("protocol") or "vless"
        row = {"name": srv.get("name", ""), "fp": subs.fingerprint(srv),
               "protocol": proto, "ok": None, "ms": None, "note": ""}
        if proto == "hysteria2":
            row["note"] = "UDP: задержку по TCP не измерить"
            return row
        ms = connect(srv.get("host", ""), srv.get("server_port", 0))
        row["ok"] = ms is not None
        row["ms"] = ms
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(one, servers))
    rows.sort(key=lambda r: (0 if r["ok"] else 1 if r["ok"] is None else 2,
                             r["ms"] if r["ms"] is not None else 0, r["name"]))
    return rows


def run_check(data, body, connect=tcp_delay):
    if body.get("sub"):
        sub = subs.find(data, body["sub"])
        if not sub:
            return 404, {"error": "Подписка не найдена"}
        key, servers = "sub:" + sub["id"], sub.get("servers") or []
    else:
        p = storage.find(data, body.get("profile"))
        if not p:
            return 404, {"error": "Профиль не найден"}
        key, servers = "profile:" + p["id"], subs.servers_for(data, p)
    if not servers:
        return 400, {"error": "Серверов для проверки нет"}
    rows = check_pool(servers, connect)
    result = {"at": time.strftime("%H:%M:%S"), "rows": rows}
    with _lock:
        _checks[key] = result
    dead = sum(1 for r in rows if r["ok"] is False)
    _log("замер серверов: %d, недоступных %d" % (len(rows), dead))
    return 200, {"ok": True, "key": key, "check": result, "message":
                 "Проверено серверов: %d, недоступных: %d" % (len(rows), dead)}


# ---------- скорость выбранного сервера ----------

def socks5_connect(port, host, dest_port, timeout=10.0):
    """Сокет, соединённый с host:dest_port через SOCKS5 на 127.0.0.1:port."""
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(b"\x05\x01\x00")
        if s.recv(2) != b"\x05\x00":
            raise OSError("SOCKS5: отказ в рукопожатии")
        name = host.encode("idna")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name
                  + dest_port.to_bytes(2, "big"))
        head = s.recv(4)
        if len(head) < 4 or head[1] != 0:
            raise OSError("SOCKS5: сервер не принял соединение")
        skip = {1: 4, 4: 16}.get(head[3])
        if skip is None:
            skip = s.recv(1)[0]
        left = skip + 2
        while left > 0:
            chunk = s.recv(left)
            if not chunk:
                raise OSError("SOCKS5: обрыв")
            left -= len(chunk)
        return s
    except Exception:
        s.close()
        raise


def download_speed(port, url=SPEED_URL, seconds=SPEED_SECONDS,
                   max_bytes=SPEED_MAX_BYTES, clock=time.time):
    """Скачивает url через SOCKS5-порт и считает скорость. -> словарь.

    Меряем время после первого байта, чтобы рукопожатие и задержка сервера
    не занижали скорость; задержку до первого байта отдаём отдельно."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    https = u.scheme == "https"
    host = u.hostname
    dest = u.port or (443 if https else 80)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    started = clock()
    sock = socks5_connect(port, host, dest)
    try:
        if https:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        sock.settimeout(10.0)
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n"
                      "User-Agent: ZapretPlusPlus\r\n\r\n" % (path, host)).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                raise OSError("сервер закрыл соединение без ответа")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].split()
        if len(status) < 2 or not status[1].startswith(b"2"):
            raise OSError("тестовый сервер ответил %s" % (status[1:2] or [b"?"])[0].decode("ascii", "replace"))
        first = clock()
        got = len(rest)
        while got < max_bytes and clock() - first < seconds:
            chunk = sock.recv(262144)
            if not chunk:
                break
            got += len(chunk)
        took = max(clock() - first, 0.001)
    finally:
        sock.close()
    return {"mbps": round(got * 8 / took / 1e6, 1), "bytes": got,
            "seconds": round(took, 1), "ttfb_ms": int((first - started) * 1000)}


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def speed_config(server, port):
    """Конфиг временного ядра: один сервер, один вход SOCKS на port."""
    return {
        "log": {"loglevel": "warning", "access": "none"},
        "dns": {"servers": ["https://1.1.1.1/dns-query", "localhost"],
                "queryStrategy": "UseIPv4"},
        "inbounds": [{"tag": "in", "listen": "127.0.0.1", "port": port,
                      "protocol": "socks", "settings": {"udp": False, "auth": "noauth"}}],
        "outbounds": [vless.to_outbound(server, "srv")],
        "routing": {"domainStrategy": "AsIs", "rules": [
            {"type": "field", "inboundTag": ["in"], "outboundTag": "srv"}]},
    }


def _spawn(cfg_path):
    env = dict(os.environ)
    env["XRAY_LOCATION_ASSET"] = storage.XRAY_DIR
    return subprocess.Popen(
        [xrayconf.XRAY_EXE, "run", "-config", cfg_path], env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _wait_port(port, seconds=6.0):
    end = time.time() + seconds
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            return True
        except OSError:
            time.sleep(0.15)
    return False


def measure_server(server, spawn=_spawn, download=download_speed):
    """Поднимает временное ядро на одном сервере, качает, гасит. -> (ок, ответ)."""
    port = _free_port()
    cfg_path = os.path.join(storage.XRAY_DIR, "speed-test.json")
    proc = None
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(speed_config(server, port), f)
        proc = spawn(cfg_path)
        if not _wait_port(port):
            return False, "Временное ядро не поднялось - проверьте, что ядро установлено"
        return True, download(port)
    except OSError as e:
        return False, "Замер не удался: %s" % str(e)[:120]
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            os.remove(cfg_path)
        except OSError:
            pass


def run_speed(data, body, **kw):
    p = storage.find(data, body.get("profile"))
    if not p:
        return 404, {"error": "Профиль не найден"}
    name = (body.get("server") or "").strip()
    fp = (body.get("fp") or "").strip().lower()
    hits = [s for s in subs.servers_for(data, p)
            if s.get("name") == name and (not fp or subs.fingerprint(s) == fp)]
    if not hits:
        return 404, {"error": "Сервер не найден"}
    if not _speed_lock.acquire(False):
        return 409, {"error": "Другой замер скорости ещё идёт"}
    try:
        ok, out = measure_server(hits[0], **kw)
    finally:
        _speed_lock.release()
    if not ok:
        return 400, {"error": out}
    key = "profile:" + p["id"]
    with _lock:
        rec = _checks.setdefault(key, {"at": time.strftime("%H:%M:%S"), "rows": []})
        rec.setdefault("speed", {})[subs.fingerprint(hits[0])] = out
    _log("замер скорости: %.1f Мбит/с" % out["mbps"])
    return 200, {"ok": True, "speed": out, "fp": subs.fingerprint(hits[0]), "message":
                 "%s: %.1f Мбит/с (за %.1f с, отклик %d мс)"
                 % (name, out["mbps"], out["seconds"], out["ttfb_ms"])}


# ---------- несколько подписок и резервные ссылки ----------

def set_backups(data, body):
    sub = subs.find(data, body.get("id"))
    if not sub:
        return 404, {"error": "Подписка не найдена"}
    urls = body.get("urls")
    if urls is None and "url" in body:
        urls = [body.get("url")]
    clean = []
    for u in urls or []:
        u = str(u or "").strip()
        if not u:
            continue
        if not u.lower().startswith(("http://", "https://")):
            return 400, {"error": "Резервная ссылка должна быть вида https://…"}
        if u != sub.get("url") and u not in clean:
            clean.append(u)
    if len(clean) > MAX_BACKUPS:
        return 400, {"error": "Резервных ссылок не больше %d" % MAX_BACKUPS}
    sub["backup_urls"] = clean
    return 200, {"ok": True, "message": ("Резервных ссылок: %d" % len(clean)) if clean
                 else "Резервные ссылки убраны"}


def set_extra_sub(data, body):
    """Подключить (on=true) или отключить дополнительную подписку профиля."""
    p = storage.find(data, body.get("profile"))
    if not p:
        return 404, {"error": "Профиль не найден"}
    sub_id = (body.get("id") or "").strip()
    if not subs.find(data, sub_id):
        return 404, {"error": "Подписка не найдена"}
    if not p.get("sub_id"):
        return 400, {"error": "Сначала привяжите профилю основную подписку"}
    if sub_id == p.get("sub_id"):
        return 400, {"error": "Это уже основная подписка профиля"}
    extra = [x for x in (p.get("extra_sub_ids") or []) if x != sub_id]
    if body.get("on", True):
        extra.append(sub_id)
    p["extra_sub_ids"] = extra
    n = len(subs.servers_for(data, p))
    return 200, {"ok": True, "message": "Серверов в наборе профиля «%s»: %d"
                 % (p.get("name") or p["id"], n)}


def forget_sub(data, sub_id):
    """Подписку убрали: снять её у профилей, где она была дополнительной."""
    for p in data.get("profiles", []):
        if sub_id in (p.get("extra_sub_ids") or []):
            p["extra_sub_ids"] = [x for x in p["extra_sub_ids"] if x != sub_id]


# ---------- вход для server.py ----------

class _Refuse(Exception):
    def __init__(self, code, out):
        Exception.__init__(self)
        self.code, self.out = code, out


def _edit(fn, body):
    """Правка под замком; ответ не 200 - ничего не записываем."""
    try:
        with storage.edit() as data:
            code, out = fn(data, body)
            if code != 200:
                raise _Refuse(code, out)
        return code, out
    except _Refuse as r:
        return r.code, r.out


def handle(method, path, body):
    """(код, ответ) для /api/servers/*, либо None, если путь не наш."""
    if method != "POST":
        return None
    if path == "/api/servers/pin":
        return _edit(set_pin, body)
    if path == "/api/servers/backups":
        return _edit(set_backups, body)
    if path == "/api/servers/extra-sub":
        return _edit(set_extra_sub, body)
    if path == "/api/servers/check":
        return run_check(storage.load(), body, connect=tcp_delay)
    if path == "/api/servers/speed":
        return run_speed(storage.load(), body)
    if path in ("/api/servers/import-preview", "/api/servers/import"):
        import servers_import
        return servers_import.handle(path, body)
    return None

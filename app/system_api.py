# -*- coding: utf-8 -*-
"""Шапка окна, значок в трее, уведомления, мастер первого запуска.

Всё, что относится к вкладке «Система» и шапке, живёт здесь; в server.py
оставлено только подключение маршрутов (GET_PATHS/POST_PATHS) и запуск.

Правило то же, что у остальных опросов окна: ничего не запускает
дочерних процессов (проверяет tests/test_nospawn.py). Сеть - голые сокеты:
SOCKS5 до порта профиля и свой HTTP-запрос поверх.
"""

import io
import json
import os
import socket
import ssl
import threading
import time
import webbrowser

import catalog
import checks
import install
import keeper
import storage
import subs
import tray
import updater
import vless
import xrayconf

GET_PATHS = ("/api/system/status", "/api/wizard")
POST_PATHS = ("/api/wizard/run", "/api/system/quit", "/api/system/notify-test",
              "/api/system/shortcut")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Zapret++"
WATCH_EVERY = 15          # секунд между проверками уведомлений
SAMPLE_EVERY = 45         # секунд между замерами задержки
EXPIRE_WARN_DAYS = 3


def log(text):
    try:
        import server
        server.log(text)
    except Exception:
        pass


# ---------- честный статус ядра ----------

_lat = {"ms": None, "ok": None, "ip": "", "at": 0.0}
_lat_lock = threading.Lock()
_ours_seen = [0.0]            # когда в последний раз видели «наше ядро держит порт»
OURS_GRACE = 15               # столько секунд короткий сбой чтения не считаем падением


def core_state():
    """Что с ядром на самом деле. Без дочерних процессов.

    Раньше «Xray работает» значило «в списке есть xray.exe» - и засчитывалось
    ядро Happ или v2rayN. Теперь смотрим, кто слушает наш порт.
    """
    data = storage.load()
    port = data["http_port"]
    if data.get("disabled"):
        return {"state": "off", "ok": False, "holds_port": False,
                "label": "приложение отключено", "port": port}
    holds = bool(install.core_holds_port())
    now = time.time()
    if not holds and now - _ours_seen[0] < OURS_GRACE:
        # Мигание: владельца порта или его путь на миг не прочитали, а порт отвечает.
        # Чужой процесс (путь известен) и настоящее падение (порт молчит) сюда не попадают.
        pid, path = install.port_owner()
        if (not pid or not path) and checks.port_open(port, 0.5):
            holds = True
    if holds:
        _ours_seen[0] = now
        return {"state": "ours", "ok": True, "holds_port": True,
                "label": "наше ядро держит порт", "port": port}
    pid, path = install.port_owner()
    if pid:
        name = os.path.basename(path) if path else "неизвестный процесс"
        return {"state": "foreign", "ok": False, "holds_port": False,
                "label": "порт %d занят чужим процессом (%s)" % (port, name),
                "port": port}
    if checks.xray_running():
        return {"state": "down", "ok": False, "holds_port": False,
                "label": "ядро запущено, но порт не слушает", "port": port}
    return {"state": "down", "ok": False, "holds_port": False,
            "label": "ядро не запущено", "port": port}


def header():
    """Ядро + задержка одним словарём: уходит в /api/state и в подсказку трея."""
    info = core_state()
    with _lat_lock:
        lat = dict(_lat)
    # Задержку показываем только пока ядро наше и замер свежий
    fresh = lat["at"] and time.time() - lat["at"] < SAMPLE_EVERY * 3
    if info["state"] == "ours" and fresh:
        info["latency_ms"] = lat["ms"] if lat["ok"] else None
        info["tunnel_ok"] = lat["ok"]
    else:
        info["latency_ms"] = None
        info["tunnel_ok"] = None
    return info


def status_line(info=None):
    """Одна строка статуса: для меню и подсказки значка."""
    info = info or header()
    text = info["label"][:1].upper() + info["label"][1:]
    if info.get("latency_ms"):
        text += " · %d мс" % info["latency_ms"]
    elif info.get("tunnel_ok") is False:
        text += " · туннель не отвечает"
    return text


# ---------- SOCKS5 и HTTP голыми сокетами ----------

def _recv_n(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("соединение закрыто")
        buf += chunk
    return buf


def socks_connect(port, host, dport, timeout=10.0):
    """Соединение с host:dport через локальный SOCKS5 (без проверки имени)."""
    sock = socket.create_connection(("127.0.0.1", port), timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(b"\x05\x01\x00")
        if _recv_n(sock, 2) != b"\x05\x00":
            raise OSError("SOCKS5 не принял рукопожатие")
        name = host.encode("idna")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name +
                     dport.to_bytes(2, "big"))
        head = _recv_n(sock, 4)
        if head[1] != 0:
            raise OSError("SOCKS5 отказал (код %d)" % head[1])
        atyp = head[3]
        if atyp == 1:
            _recv_n(sock, 4 + 2)
        elif atyp == 4:
            _recv_n(sock, 16 + 2)
        else:
            _recv_n(sock, _recv_n(sock, 1)[0] + 2)
        return sock
    except Exception:
        sock.close()
        raise


def http_get(port, url, timeout=10.0):
    """GET через SOCKS5 порта профиля -> (код, тело до 4 КБ, миллисекунды)."""
    started = time.time()
    scheme, rest = url.split("://", 1)
    host, _, path = rest.partition("/")
    path = "/" + path
    dport = 443 if scheme == "https" else 80
    sock = socks_connect(port, host, dport, timeout)
    try:
        if scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: %s\r\n"
                      "Accept: */*\r\nConnection: close\r\n\r\n"
                      % (path, host, UA)).encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw and len(raw) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw += chunk
        head, _, body = raw.partition(b"\r\n\r\n")
        try:
            status = int(head.split(b" ", 2)[1])
        except (IndexError, ValueError):
            raise OSError("ответ не похож на HTTP")
        return status, body[:4096], int((time.time() - started) * 1000)
    finally:
        sock.close()


def tunnel_port(data=None):
    """Порт первого включённого профиля, у которого есть домены."""
    data = data or storage.load()
    for p in data.get("profiles", []):
        if p.get("enabled", True) and storage.profile_domains(p):
            return p["port"]
    return 0


SAMPLE_URLS = ("http://api.ipify.org/", "http://icanhazip.com/")


def sample_once(get=http_get):
    """Один замер: задержка туннеля и адрес, под которым мы выходим."""
    port = tunnel_port()
    ok, ms, ip = False, None, ""
    if port and checks.port_open(port, 0.6):
        for url in SAMPLE_URLS:
            try:
                status, body, took = get(port, url, 8.0)
            except (OSError, ValueError):
                continue
            found = checks._looks_like_ip(body.decode("ascii", "replace").strip())
            if status == 200 and found:
                ok, ms, ip = True, took, found
                break
    with _lat_lock:
        _lat.update({"ok": ok if port else None, "ms": ms, "ip": ip,
                     "at": time.time()})
    return ok, ms, ip


def exit_ip():
    with _lat_lock:
        return _lat["ip"]


# ---------- уведомления ----------

class FileStore:
    """Что уже показывали: чтобы не повторять после перезапуска панели."""

    def __init__(self, path=None):
        self.path = path or os.path.join(storage.DATA_DIR, "notify-seen.json")

    def load(self):
        try:
            with io.open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, data):
        tmp = self.path + ".tmp"
        try:
            with io.open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass


class Notifier:
    """Решает, о чём сказать. Ничего не знает ни о трее, ни о системе:
    всё нужное даёт env, показывает deliver(kind, title, text)."""

    def __init__(self, env, store, deliver, confirm=2, stuck=6):
        self.env, self.store, self.deliver = env, store, deliver
        self.confirm, self.stuck = confirm, stuck
        self.down = 0
        self.ever_ok = False
        self.reported = False

    def say(self, out, kind, title, text):
        out.append((kind, title, text))
        self.deliver(kind, title, text)

    def poll(self):
        out = []
        try:
            self._core(out)
            self._subs(out)
            self._pins(out)
            self._update(out)
        except Exception as e:
            log("уведомления: сбой проверки: %s" % e)
        return out

    def _core(self, out):
        if self.env.disabled() or self.env.held():
            # Отключили сами или перезапускаем ядро - это не поломка
            self.down, self.ever_ok, self.reported = 0, False, False
            return
        if self.env.core_ok():
            if self.reported:
                self.say(out, "core-up", "Zapret++", "Ядро снова работает")
            self.down, self.ever_ok, self.reported = 0, True, False
            return
        self.down += 1
        if self.ever_ok and self.down == self.confirm:
            self.reported = True
            self.say(out, "core-down", "Ядро остановилось",
                     "Сторож пробует поднять его заново. Интернет может "
                     "пропасть на минуту.")
        if self.down == self.stuck:
            self.reported = True
            self.say(out, "core-stuck", "Ядро не поднялось",
                     "Туннель не работает. Откройте окно Zapret++ и нажмите "
                     "«Применить», а если не поможет - «Отключить».")

    def _subs(self, out):
        seen = self.store.load()
        marks = seen.setdefault("subs", {})
        changed = False
        for s in self.env.subscriptions():
            days = s.get("days_left")
            if days is None or days > EXPIRE_WARN_DAYS:
                continue
            key = "%s:%s" % (s.get("id"), s.get("expire"))
            if key in marks:
                continue
            marks[key] = 1
            changed = True
            name = s.get("title") or "подписка"
            if days < 0:
                text = "Подписка «%s» закончилась" % name
            elif days == 0:
                text = "Подписка «%s» кончается сегодня" % name
            else:
                text = "Подписка «%s» кончается через %d дн." % (name, days)
            self.say(out, "sub-expiry", "Подписка", text)
        if changed:
            self.store.save(seen)

    def _pins(self, out):
        """Закрепление группы нарушено (сервер пропал или сменил адрес).

        Говорим один раз на каждое нарушение; починили - отметка снимается,
        и новая поломка снова будет сказана. О смене сервера балансировщиком
        как таковой не уведомляем - это другое (см. decisions.md)."""
        probe = getattr(self.env, "pin_problems", None)
        if probe is None:
            return
        problems = dict(probe())
        seen = self.store.load()
        marks = seen.setdefault("pins", {})
        changed = False
        for key in [k for k in marks if k not in problems]:
            del marks[key]
            changed = True
        for key, text in problems.items():
            if key in marks:
                continue
            marks[key] = 1
            changed = True
            self.say(out, "pin-broken", "Закрепление нарушено", text)
        if changed:
            self.store.save(seen)

    def _update(self, out):
        info = self.env.update() or {}
        latest = info.get("latest") or ""
        if not (info.get("available") and latest):
            return
        seen = self.store.load()
        if seen.get("version") == latest:
            return
        seen["version"] = latest
        self.store.save(seen)
        self.say(out, "update", "Вышла новая версия",
                 "Zapret++ %s. Откройте окно и нажмите «Обновить»." % latest)


class SystemEnv:
    """Настоящие данные для Notifier."""

    def disabled(self):
        return install.is_disabled()

    def held(self):
        return keeper.held()

    def core_ok(self):
        return bool(install.core_holds_port())

    def subscriptions(self):
        return [{"id": s.get("id"), "title": s.get("title", ""),
                 "days_left": (s.get("userinfo") or {}).get("days_left"),
                 "expire": (s.get("userinfo") or {}).get("expire")}
                for s in storage.load().get("subscriptions", [])]

    def update(self):
        return updater.cached()

    def pin_problems(self):
        import servers_api
        return servers_api.pin_problems()

    def servers(self):
        """Серверы профилей со своей ссылкой: имя и адрес. Подписочные
        профили сюда не входят - у них сервер выбирает балансировщик."""
        out = {}
        for p in storage.load().get("profiles", []):
            if p.get("link") and not p.get("sub_id"):
                out[p["id"]] = (p.get("name") or str(p["id"]),
                                p.get("host"), p.get("server_port"))
        return out

    def exit_ip(self):
        return exit_ip()


# ---------- значок в трее ----------

_tray = [None]
_recent = []              # последние уведомления для вкладки «Система»
_quit = [None]


def tray_on():
    t = _tray[0]
    return bool(t and t.alive)


def deliver(kind, title, text):
    _recent.append({"kind": kind, "title": title, "text": text,
                    "time": time.strftime("%H:%M")})
    del _recent[:-20]
    log("уведомление [%s]: %s" % (kind, text))
    t = _tray[0]
    if t and t.alive:
        try:
            t.balloon(title, text, warning=kind in ("core-down", "core-stuck"))
        except Exception:
            pass


def tray_info():
    info = header()
    return {"disabled": info["state"] == "off", "text": status_line(info),
            "kind": {"ours": "ok", "off": "off", "foreign": "warn"}.get(
                info["state"], "bad")}


def on_command(cmd, url):
    if cmd == tray.CMD_OPEN:
        webbrowser.open(url)
    elif cmd == tray.CMD_TOGGLE:
        try:
            ok, msg = install.enable() if install.is_disabled() else install.disable()
        except Exception as e:
            ok, msg = False, str(e)
        deliver("power", "Zapret++", msg if msg else ("Готово" if ok else "Не вышло"))
    elif cmd == tray.CMD_QUIT:
        if _quit[0]:
            _quit[0]()
    else:
        import tray_api
        tray_api.on_command(cmd)


def start_tray(url, shutdown):
    """Поднимает значок. False - значка нет, и панель живёт по-старому
    (закрывается через 25 с после закрытия вкладки)."""
    _quit[0] = shutdown
    if os.environ.get("ZAPRETPP_NO_TRAY") or os.name != "nt":
        return False
    def menu_info():
        import tray_api
        return tray_api.menu_info(tray_info())

    t = tray.Tray(tray_info, lambda cmd: on_command(cmd, url), menu_info)
    if not t.start():
        log("значок в трее не поднялся: %s" % t.error)
        return False
    _tray[0] = t
    refresh_tray()
    log("значок в трее поднят")
    return True


def stop_tray():
    t = _tray[0]
    if t:
        t.stop()
        time.sleep(0.2)
    _tray[0] = None


def refresh_tray():
    t = _tray[0]
    if t and t.alive:
        info = tray_info()
        t.update(info["kind"], tray.tooltip(info))


def start_background():
    """Два потока: замер задержки и проверка уведомлений."""
    notifier = Notifier(SystemEnv(), FileStore(), deliver)

    def sampler():
        while True:
            try:
                sample_once()
            except Exception as e:
                log("замер задержки не удался: %s" % e)
            time.sleep(SAMPLE_EVERY)

    def watcher():
        while True:
            time.sleep(WATCH_EVERY)
            try:
                refresh_tray()
                notifier.poll()
            except Exception as e:
                log("наблюдатель: %s" % e)

    threading.Thread(target=sampler, name="sampler", daemon=True).start()
    threading.Thread(target=watcher, name="watcher", daemon=True).start()
    return notifier


# ---------- мастер первого запуска ----------

def wizard_needed():
    data = storage.load()
    return not data.get("profiles") and not data.get("subscriptions")


def split_input(text):
    """Ссылки подписок, ссылки серверов и число непонятных строк."""
    urls, links, other = [], [], 0
    for line in (text or "").replace(",", "\n").splitlines():
        line = line.strip()
        low = line.lower()
        if not line:
            continue
        if low.startswith(("http://", "https://")):
            urls.append(line)
        elif low.startswith(vless.SCHEMES):
            links.append(line)
        else:
            other += 1
    return urls, links, other


def new_profile(data, name, **fields):
    """Профиль со всем каталогом сервисов: без доменов в конфиг не попадёт
    ничего, и человек решит, что приложение не работает."""
    p = {"id": storage.next_id(data), "name": name,
         "port": storage.free_port(data), "link": "", "enabled": True,
         "groups": [{"id": "g%d" % (n + 1), "name": svc["name"],
                     "color": svc["color"], "domains": list(svc["domains"])}
                    for n, svc in enumerate(catalog.SERVICES)]}
    p.update(fields)
    data["profiles"].append(p)
    return p


class WizardEnv:
    """Настоящие руки мастера; в тестах подменяются."""

    def refresh_sub(self, sub):
        return subs.refresh(sub)

    def apply(self):
        data = storage.load()
        ok, msg = xrayconf.apply(data)
        if not ok:
            return False, msg
        if data.get("disabled"):
            return False, "приложение отключено - включите его и повторите"
        return checks.restart_xray()

    def core_up(self, seconds=10.0):
        end = time.time() + seconds
        while time.time() < end:
            if install.core_holds_port():
                return True
            time.sleep(0.5)
        return bool(install.core_holds_port())

    def youtube(self, port):
        """(открылся ли, миллисекунды, пояснение). Через туннель профиля."""
        last = "нет ответа"
        for attempt in range(3):
            try:
                status, _, ms = http_get(port, "https://www.youtube.com/", 12.0)
                if status < 400:
                    return True, ms, "ответ %d" % status
                last = "ответ %d" % status
            except (OSError, ValueError) as e:
                last = str(e) or e.__class__.__name__
            time.sleep(2)
        return False, 0, last


_wizard_lock = threading.Lock()


def wizard_run(text, env=None):
    """Добавляет ссылку или подписку и проверяет, что YouTube открывается.

    Возвращает {"ok", "message", "steps": [{"title","ok","text"}]}. Сами
    ссылки в ответ и в журнал не попадают.
    """
    env = env or WizardEnv()
    steps = []

    def step(title, ok, note):
        steps.append({"title": title, "ok": bool(ok), "text": note})
        return ok

    def done(ok, message):
        return {"ok": ok, "message": message, "steps": steps}

    urls, links, other = split_input(text)
    if not urls and not links:
        return done(False, "Вставьте ссылку подписки (https://…) или ссылку "
                           "сервера (vless://…, trojan://, ss://)")
    if not _wizard_lock.acquire(False):
        return done(False, "Настройка уже идёт, подождите")
    try:
        port, added = 0, 0
        for line in links:
            try:
                parsed = vless.parse(line)
            except vless.BadLink as e:
                step("Ссылка сервера", False, str(e))
                continue
            with storage.edit() as data:
                p = new_profile(data, parsed["name"])
                keep = {k: v for k, v in parsed.items()
                        if k not in ("id", "port", "groups", "enabled")}
                p.update(keep)
                port = port or p["port"]
            added += 1
            step("Сервер", True, "добавлен: %s" % parsed["name"])
        for url in urls:
            sub = {"id": "", "url": url, "servers": []}
            ok, msg = env.refresh_sub(sub)
            if not ok:
                step("Подписка", False, msg)
                continue
            with storage.edit() as data:
                if any(s.get("url") == url for s in data.get("subscriptions", [])):
                    step("Подписка", False, "такая подписка уже добавлена")
                    continue
                sub["id"] = subs.next_id(data)
                data.setdefault("subscriptions", []).append(sub)
                p = new_profile(data, sub.get("title") or "Подписка",
                                sub_id=sub["id"])
                port = port or p["port"]
            added += 1
            step("Подписка", True, "%s: %s" % (sub.get("title") or "подписка", msg))
        if other:
            step("Ввод", False, "строк, которые не похожи на ссылки: %d" % other)
        if not added:
            return done(False, "Ничего не добавилось - проверьте ссылку")

        ok, msg = env.apply()
        step("Запуск ядра", ok, msg)
        if not ok:
            return done(False, "Ссылка принята, но ядро не запустилось: " + msg)
        up = env.core_up()
        step("Порт", up, "ядро держит порт" if up else "ядро не заняло порт")
        if not up:
            return done(False, "Ядро не заняло порт - откройте вкладку «Система»")

        ok, ms, note = env.youtube(port)
        step("YouTube через туннель", ok,
             ("открылся за %d мс" % ms) if ok else note)
        if ok:
            return done(True, "Готово, YouTube открывается")
        return done(False, "Сервер добавлен, но YouTube через него не открылся (%s). "
                           "Проверьте, что подписка действует." % note)
    finally:
        _wizard_lock.release()


# ---------- ярлык в меню «Пуск» ----------

def _same_path(a, b):
    return os.path.normcase(os.path.abspath(a or "")) == os.path.normcase(os.path.abspath(b or ""))


def shortcut_api(body):
    """Состояние и создание ярлыка. Только по кнопке: запускает PowerShell."""
    action = (body or {}).get("do", "status")
    if action == "create":
        if not getattr(__import__("sys"), "frozen", False):
            return 400, {"error": "Из исходников ярлык не нужен: запускайте app\run-app.cmd"}
        msg = install.make_shortcut()
        if "не создан" in msg:
            return 400, {"error": msg}
        return 200, {"ok": True, "message": msg}
    if action != "status":
        return 400, {"error": "Неизвестное действие"}
    target = install.shortcut_target_now()
    return 200, {"exists": bool(target), "target": target,
                 "same": bool(target) and _same_path(target, install.shortcut_target())}


# ---------- маршруты ----------

def get(path):
    """-> (код, тело)"""
    if path == "/api/system/status":
        info = header()
        return 200, {"core": info, "line": status_line(info), "tray": tray_on(),
                     "notifications": list(_recent[-10:])}
    if path == "/api/wizard":
        return 200, {"needed": wizard_needed()}
    return 404, {"error": "Нет такой страницы"}


def post(path, body):
    if path == "/api/wizard/run":
        result = wizard_run(body.get("text", ""))
        return (200 if result["ok"] else 400), result
    if path == "/api/system/notify-test":
        deliver("test", "Zapret++", "Проверка уведомлений: если вы это видите, всё работает")
        return 200, {"ok": True, "tray": tray_on()}
    if path == "/api/system/shortcut":
        return shortcut_api(body)
    if path == "/api/system/quit":
        if not _quit[0]:
            return 400, {"error": "Выход не подключён"}
        threading.Timer(0.5, _quit[0]).start()
        return 200, {"ok": True, "message": "Панель закрывается. Туннель продолжит "
                                            "работать: его держит сторож."}
    return 404, {"error": "Нет такого метода"}

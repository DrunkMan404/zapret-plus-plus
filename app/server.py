# -*- coding: utf-8 -*-
"""Локальный сервер приложения. Запускать через run-app.cmd.

Слушает только 127.0.0.1 - наружу ничего не смотрит.
"""

import hmac
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import calls
import catalog
import checks
import dpi_api
import install
import keeper
import mtu
import progress
import routes_api
import servers_api
import safety_api
import ui_api
import storage
import subs
import system_api
import tray_api
import updater
import vless
import xrayconf
import zapret

# Порт можно переопределить переменной, если 8765 занят чем-то ещё
PORT = int(os.environ.get("XRAY_APP_PORT") or 8765)
# Сколько секунд ждать сигнала от вкладки, прежде чем закрыться.
# Вкладка стучится раз в 5 секунд; запас нужен на паузы браузера,
# когда окно свёрнуто или машина уснула.
IDLE_LIMIT = 25
START_GRACE = 60          # столько ждём самую первую вкладку

last_seen = [0.0]
started_at = [0.0]
bye_at = [0.0]

STATIC = os.path.join(storage.RES_DIR, "static")

# Ключ этой вкладки. Сервер вписывает его в страницу, страница шлёт его с
# каждым запросом, который что-то меняет. Чужая страница его не знает:
# прочитать нашу она не может (браузер не пускает), а без ключа сервер
# отвечает отказом. Новый на каждый запуск панели.
TOKEN = secrets.token_urlsafe(32)
TOKEN_PLACEHOLDER = "__PANEL_TOKEN__"


def allowed_hosts():
    return ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT)


def request_problem(method, headers, query_token=""):
    """Почему запрос не пускаем, или пустая строка.

    Сервер слушает только 127.0.0.1, но до него достаёт любая страница,
    открытая в браузере на этой же машине. Без проверок сайт из интернета
    мог тихо отправить POST с text/plain - добавить свою ссылку vless://
    (и трафик из списков пошёл бы через чужой сервер), удалить профили,
    запустить удаление приложения. А через DNS rebinding - ещё и читать
    ответы.

      Host   - при DNS rebinding браузер шлёт имя чужого сайта; пускаем
               только 127.0.0.1 и localhost на нашем порту;
      Origin - запрос с чужой страницы его всегда несёт;
      тип    - только application/json: такой запрос браузер не отправит
               чужому сайту без спроса (preflight), а text/plain отправит;
      ключ   - из нашей же страницы, см. TOKEN.
    """
    host = (headers.get("Host") or "").strip().lower()
    if host not in allowed_hosts():
        return "host"
    if method != "POST":
        return ""
    origin = (headers.get("Origin") or "").strip().lower()
    if origin and origin not in ["http://" + h for h in allowed_hosts()]:
        return "origin"
    ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        return "type"
    token = headers.get("X-Panel-Token") or query_token or ""
    if not hmac.compare_digest(token.encode("utf-8"), TOKEN.encode("utf-8")):
        return "token"
    return ""


def log(text):
    """Пишем и в консоль, и в файл.

    Под pythonw.exe консоли нет вовсе, и обычный print там может
    свалиться - поэтому он обёрнут, а настоящий журнал в файле.
    """
    try:
        if sys.stdout is not None:
            print(text)
    except Exception:
        pass
    try:
        with io.open(os.path.join(storage.APP_DIR, "panel.log"), "a",
                     encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")
    except Exception:
        pass


def heal_proxy(reason=""):
    """Возвращает системный прокси на туннель.

    Windows время от времени восстанавливает старые настройки из блоба,
    и браузер уходит напрямую. Прав администратора не нужно, поэтому
    чиним молча - и при запуске, и раз в минуту, пока панель открыта.
    """
    try:
        now = install.status()
        # Отключённое приложение прокси не ставит: человек его выключил сам
        if now["disabled"]:
            return False
        if now["ports_ok"] and not now["proxy_ok"]:
            install.apply_local_parts(storage.load()["http_port"], shortcut=False)
            # Проверяем результат, а не верим на слово: однажды починка
            # молча падала на политике запуска скриптов, а в журнале
            # честно писалось «поправил».
            after = install.status()
            if after["proxy_ok"]:
                log("системный прокси был сбит, поправил" + reason)
                return True
            log("починить прокси не удалось" + reason)
            return False
    except Exception as e:
        log("проверить прокси не вышло: %s" % e)
    return False


def watchdog(server):
    """Закрывает сервер, когда вкладку закрыли.

    Иначе фоновый процесс остался бы висеть навсегда, а человек об этом
    даже не узнал бы - окна-то нет. Это запасной путь: пока работает значок
    в трее (system_api.tray_on), процесс остаётся и без вкладки.
    """
    ticks = 0
    while True:
        time.sleep(5)
        ticks += 1
        if ticks % 12 == 0:          # раз в минуту
            heal_proxy(" (проверка на ходу)")
        now = time.time()
        if system_api.tray_on():
            # Есть значок в трее: панель живёт без вкладки, выходит только
            # по пункту «Выйти». Вкладку закрыли - это не повод останавливаться.
            bye_at[0] = 0.0
            continue
        if bye_at[0] and now - bye_at[0] > 8:
            log("вкладка не вернулась после прощания, выхожу")
            break
        if not last_seen[0]:
            if now - started_at[0] > tray_api.start_grace(START_GRACE):
                log("вкладка так и не открылась, выхожу")
                break
            continue
        # Пока идёт долгая операция, вкладку можно закрыть: подбор
        # стратегии длится минуты, обрывать его нельзя - служба
        # осталась бы снятой.
        try:
            if progress.snapshot()["active"]:
                continue
        except Exception:
            pass
        if now - last_seen[0] > IDLE_LIMIT:
            log("вкладка закрыта, выхожу")
            break
    threading.Thread(target=server.shutdown, daemon=True).start()


net_down_since = [0.0]


def net_status():
    """Интернет пропал у провайдера или сломалось приложение.

    Сначала проверяем сеть в обход всего, что ставит приложение (голые
    сокеты на внешние IP). Нет ответа - виноват не туннель, он тут не
    участвует. Есть ответ, а системный прокси смотрит на закрытый порт -
    браузер без интернета из-за нас.
    """
    up = checks.internet_up()
    now = time.time()
    if up:
        net_down_since[0] = 0.0
    elif not net_down_since[0]:
        net_down_since[0] = now
    data = storage.load()
    info = {"internet": up, "state": "ok", "text": "", "down_sec": 0}
    if not up:
        info["down_sec"] = int(now - net_down_since[0])
        info["state"] = "provider"
        info["text"] = ("Интернета нет: до внешних адресов не достучаться даже "
                        "напрямую, в обход приложения. Это обрыв у провайдера "
                        "или в сети, приложение ни при чём - отключать его не "
                        "нужно, подождите.")
        return info
    if data.get("disabled"):
        return info
    proxy = checks.system_proxy()
    want = "127.0.0.1:%d" % data["http_port"]
    if (int(proxy.get("enabled", 0) or 0) == 1 and str(proxy.get("server", "")) == want
            and not checks.port_open(data["http_port"], 0.6)):
        info["state"] = "app"
        info["text"] = ("Интернет есть, но системный прокси смотрит на порт %d, "
                        "а ядро его не слушает: браузер и программы с прокси "
                        "остались без сети из-за приложения. Нажмите «Применить». "
                        "Если вы не можете решить проблему - Отключите утилиту с помощью кнопки Отключить."
                        % data["http_port"])
    return info


def state():

    data = storage.load()
    # Подсказки из старого config.json показываем всегда, но прячем те,
    # что уже куда-то привязаны: иначе список никогда не расчистится.
    # Раньше здесь стояло "если профилей нет" - и блок не появлялся вовсе,
    # потому что привязывать было не к чему.
    used = set()
    for prof in data["profiles"]:
        used.update(storage.profile_domains(prof))
    suggested = [d for d in storage.import_existing_config() if d not in used]
    return {
        "version": storage.APP_VERSION,
        "panel_exe": storage.EXE_PATH,
        "disabled": bool(data.get("disabled")),
        "legacy": install.legacy_status(),
        "socks_port": data["socks_port"],
        "http_port": data["http_port"],
        # Ссылки, UUID, пароли и ключи Reality в окно не отдаём: для
        # показа хватает адреса, имени и транспорта
        "profiles": [vless.public(p) for p in data["profiles"]],
        "xray_running": checks.xray_running(),
        # Честный статус ядра: держит ли порт именно наше (см. system_api)
        "core": system_api.header(),
        "socks_open": checks.port_open(data["socks_port"]),
        "http_open": checks.port_open(data["http_port"]),
        "proxy": checks.system_proxy(),
        "suggested": suggested,
        # Серверы наружу не отдаём целиком - в каждой ссылке UUID и ключ
        # Reality, а окно живёт в обычной вкладке браузера. Хватит счёта
        # и служебных полей.
        "servers_ext": servers_api.state_extra(data),
        "subscriptions": [{
            "id": s.get("id"),
            "url": s.get("url", ""),
            "backups": len(s.get("backup_urls") or []),
            "source": s.get("source", ""),
            "title": s.get("title", ""),
            "updated": s.get("updated", ""),
            "interval_days": s.get("interval_days", 0),
            "userinfo": s.get("userinfo", {}),
            "count": len(s.get("servers") or []),
            "fingerprints": [subs.fingerprint(x) for x in (s.get("servers") or [])],
            "names": [x.get("name", "") for x in (s.get("servers") or [])],
        } for s in data.get("subscriptions", [])],
    }


def clean_domain(raw):
    """Строка от человека -> голый домен.

    Понимает ссылку целиком, ведущие звёздочки и категории geosite:/geoip:.
    Шаблон regexp: пропускаем как есть: в нём есть и точки, и слэши, и знак
    вопроса, а обычная чистка всё это порежет и сломает выражение.
    """
    d = raw.strip().lower()
    if not d:
        return ""
    if d.startswith("geosite:") or d.startswith("geoip:") or d.startswith("regexp:"):
        return d
    if "//" in d:
        d = d.split("//", 1)[1]
    d = d.split("/")[0].split("?")[0]
    while d.startswith("*.") or d.startswith("."):
        d = d.lstrip("*").lstrip(".")
    return d


def add_profiles(links_text):
    with storage.edit() as data:
        return _add_profiles(data, links_text)


def _add_profiles(data, links_text):
    added, errors = [], []
    for line in links_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            p = vless.parse(line)
        except vless.BadLink as e:
            errors.append(line[:40] + " - " + str(e))
            continue
        p["id"] = storage.next_id(data)
        p["port"] = storage.free_port(data)
        p["groups"] = []
        p["enabled"] = True
        data["profiles"].append(p)
        added.append(p["name"])
    return {"added": added, "errors": errors}


def run_checks():
    data = storage.load()
    direct = checks.direct_ip()
    result = {"direct": direct, "profiles": {}}
    threads = []

    def one(profile):
        result["profiles"][profile["id"]] = checks.check_profile(profile, direct)

    for p in data["profiles"]:
        t = threading.Thread(target=one, args=(p,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=30)
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # не засоряем консоль каждым запросом

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            return {}

    def _file(self, name, ctype):
        full = os.path.join(STATIC, name)
        if not os.path.exists(full):
            return self._send(404, {"error": "Нет файла " + name})
        with io.open(full, "rb") as f:
            body = f.read()
        if name == "index.html":
            body = body.replace(TOKEN_PLACEHOLDER.encode("ascii"),
                                TOKEN.encode("ascii"))
        self._send(200, body, ctype)

    def _refuse(self, method):
        """Отказ чужому запросу. True - запрос отклонён и ответ уже ушёл."""
        query = self.path.split("?", 1)[1] if "?" in self.path else ""
        qtoken = ""
        for part in query.split("&"):
            if part.startswith("t="):
                qtoken = part[2:]
        why = request_problem(method, self.headers, qtoken)
        if not why:
            return False
        if why == "token":
            # Обычно это вкладка от прошлого запуска панели: ключ сменился.
            # Окно перезагрузится само и получит новый.
            self._send(403, {"error": "Панель перезапущена - обновите вкладку",
                             "reload": True})
        else:
            log("отклонён запрос %s %s: %s" % (method, self.path.split("?")[0], why))
            self._send(403, {"error": "Запрос не из окна приложения отклонён"})
        return True

    def do_GET(self):
        if self._refuse("GET"):
            return
        path = self.path.split("?")[0]
        if path == "/":
            return self._file("index.html", "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = os.path.basename(path)
            if name.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            else:
                ctype = "application/javascript; charset=utf-8"
            return self._file(name, ctype)
        if path.startswith("/api/routes/"):
            res = routes_api.handle("GET", path, {})
            if res:
                return self._send(*res)
        if path in dpi_api.GET_PATHS:
            return self._send(*dpi_api.get(path))
        if path in ui_api.GET_PATHS:
            res = ui_api.handle("GET", path, {})
            if res:
                return self._send(*res)
        if path in system_api.GET_PATHS:
            return self._send(*system_api.get(path))
        if path in safety_api.GET_PATHS:
            return self._send(*safety_api.get(path))
        if path in tray_api.GET_PATHS:
            return self._send(*tray_api.get(path))
        if path == "/api/ping":
            last_seen[0] = time.time()
            bye_at[0] = 0.0          # вкладка на месте, прощание отменяется
            return self._send(200, {"ok": True})
        if path == "/api/state":

            return self._send(200, state())
        if path == "/api/net":
            return self._send(200, net_status())
        if path == "/api/progress":
            return self._send(200, progress.snapshot())
        if path == "/api/versions":
            return self._send(200, install.versions())
        if path == "/api/update":
            # Окно спрашивает раз в несколько минут; в сеть check сходит
            # сам, только когда прошлой проверке больше шести часов.
            updater.start_check()
            return self._send(200, updater.cached())
        if path == "/api/install":
            return self._send(200, install.status())
        if path == "/api/calls":
            return self._send(200, calls.status())
        if path == "/api/zapret":
            return self._send(200, zapret.status())
        if path == "/api/services":
            return self._send(200, [{"key": s["key"], "name": s["name"],
                                     "color": s["color"], "count": len(s["domains"]), "domains": s["domains"]}
                                    for s in catalog.SERVICES])
        self._send(404, {"error": "Нет такой страницы"})

    BUSY_PATHS = ("/api/setup", "/api/uninstall", "/api/core/update",
                  "/api/core/bundle", "/api/zapret/install", "/api/zapret/update",
                  "/api/zapret/bundle", "/api/zapret/autotest", "/api/apply",
                  "/api/power", "/api/update/apply", "/api/calls",
                  "/api/defender/exclude")

    # Правки profiles.json. Каждая - под общим замком: прочитать, поменять
    # и записать так, чтобы параллельный запрос не влез посередине и не
    # затёр правку своей старой копией.
    EDIT_PATHS = ("/api/profiles/delete", "/api/profiles/relink",
                  "/api/profiles/update", "/api/domains/add",
                  "/api/domains/delete", "/api/groups/delete", "/api/groups/pin",
                  "/api/groups/move", "/api/services/add-all",
                  "/api/services/add", "/api/domains/move",
                  "/api/sub/remove", "/api/sub/attach")

    def do_POST(self):
        if self._refuse("POST"):
            return
        path = self.path.split("?")[0]
        body = self._body()
        if not isinstance(body, dict):
            return self._send(400, {"error": "Ожидался объект JSON"})
        try:
            if path in self.EDIT_PATHS:
                with storage.LOCK:
                    return self._post(path, body)
            return self._post(path, body)
        finally:
            # Любое действие могло поменять систему; кэш состояния устарел
            install.invalidate()

    def _post(self, path, body):

        if path.startswith("/api/routes/"):
            res = routes_api.handle("POST", path, body)
            if res:
                return self._send(*res)
        if path.startswith("/api/servers/"):
            res = servers_api.handle("POST", path, body)
            if res:
                return self._send(*res)
        if path in dpi_api.POST_PATHS:
            code, answer = dpi_api.post(path, body)
            return self._send(code, answer)
        if path in ui_api.POST_PATHS:
            res = ui_api.handle("POST", path, body)
            if res:
                return self._send(*res)
        if path in system_api.POST_PATHS:
            code, answer = system_api.post(path, body)
            return self._send(code, answer)
        if path in safety_api.POST_PATHS:
            return self._send(*safety_api.post(path, body))
        if path in tray_api.POST_PATHS:
            code, answer = tray_api.post(path, body)
            return self._send(code, answer)

        # Пока идёт загрузка или установка, второй такой же запрос не пускаем:
        # два обновления разом дерутся за одни и те же файлы.
        if path in self.BUSY_PATHS:
            try:
                if progress.snapshot()["active"]:
                    return self._send(409, {"error": "Дождись окончания текущей "
                                                     "операции, потом повтори"})
            except Exception:
                pass

        if path == "/api/profiles/add":
            return self._send(200, add_profiles(body.get("links", "")))

        if path == "/api/profiles/delete":
            data = storage.load()
            data["profiles"] = [p for p in data["profiles"] if p["id"] != body.get("id")]
            storage.save(data)
            return self._send(200, {"ok": True})

        if path == "/api/profiles/relink":
            data = storage.load()
            p = storage.find(data, body.get("id"))
            if not p:
                return self._send(404, {"error": "Профиль не найден"})
            try:
                storage.relink(p, body.get("link", ""))
            except vless.BadLink as e:
                return self._send(400, {"error": str(e)})
            storage.save(data)
            return self._send(200, {"ok": True, "name": p["name"],
                                    "host": p["host"], "port": p["server_port"]})

        if path == "/api/profiles/update":

            return self._update_profile(body)

        if path == "/api/domains/add":
            return self._add_domains(body)

        if path in ("/api/domains/remove", "/api/domains/undo", "/api/domains/transfer"):
            return self._send(*ui_api.domain_action(path.rsplit("/", 1)[1], body))

        if path == "/api/domains/delete":
            data = storage.load()
            p = storage.find(data, body.get("id"))
            domain = body.get("domain")
            if p:
                for g in list(p.get("groups", [])):
                    if domain not in g["domains"]:
                        continue
                    g["domains"].remove(domain)
                    # группа без доменов уходит сама, чтобы не копить пустышки
                    if not g["domains"]:
                        p["groups"].remove(g)
                storage.save(data)
            return self._send(200, {"ok": True})

        if path == "/api/groups/delete":
            data = storage.load()
            p = storage.find(data, body.get("id"))
            if p:
                p["groups"] = [g for g in p.get("groups", [])
                               if g["id"] != body.get("group")]
                storage.save(data)
            return self._send(200, {"ok": True})

        if path == "/api/groups/pin":
            # имя + отпечаток host:port, см. servers_api.set_pin
            data = storage.load()
            code, answer = servers_api.set_pin(data, body)
            if code == 200:
                storage.save(data)
            return self._send(code, answer)

        if path == "/api/groups/move":
            data = storage.load()
            src = storage.find(data, body.get("from"))
            dst = storage.find(data, body.get("to"))
            if not src or not dst:
                return self._send(404, {"error": "Профиль не найден"})
            group = storage.find_group(src, body.get("group"))
            if not group:
                return self._send(404, {"error": "Группа не найдена"})
            src["groups"].remove(group)
            for d in group["domains"]:
                storage.add_domain(dst, d, group["name"])
            storage.save(data)
            return self._send(200, {"ok": True})

        if path == "/api/services/add-all":
            data = storage.load()
            p = storage.find(data, body.get("id"))
            if not p:
                return self._send(404, {"error": "Профиль не найден"})
            added = 0
            for service in catalog.SERVICES:
                for d in service["domains"]:
                    group, ok = storage.add_domain(p, d, service["name"],
                                                   service["color"])
                    if ok:
                        added += 1
            storage.save(data)
            return self._send(200, {"added": added,
                                    "groups": len(p.get("groups", []))})

        if path == "/api/services/add":
            data = storage.load()
            p = storage.find(data, body.get("id"))
            service = catalog.by_key(body.get("key"))
            if not p or not service:
                return self._send(404, {"error": "Профиль или сервис не найден"})
            added = []
            for d in service["domains"]:
                group, ok = storage.add_domain(p, d, service["name"], service["color"])
                if ok:
                    added.append(d)
            storage.save(data)
            return self._send(200, {"added": added, "name": service["name"]})

        if path == "/api/domains/move":
            data = storage.load()
            src = storage.find(data, body.get("from"))
            dst = storage.find(data, body.get("to"))
            domain = body.get("domain")
            if not src or not dst:
                return self._send(404, {"error": "Профиль не найден"})
            name = None
            for g in list(src.get("groups", [])):
                if domain in g["domains"]:
                    name = g["name"]
                    g["domains"].remove(domain)
                    if not g["domains"]:
                        src["groups"].remove(g)
            storage.add_domain(dst, domain, name)
            storage.save(data)
            return self._send(200, {"ok": True})

        if path == "/api/legacy/takeover":
            ok, msg = install.takeover()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/mtu/check":
            return self._send(200, mtu.status())

        if path == "/api/mtu/apply":
            # По номеру адаптера, а не по имени: кириллическое имя до netsh
            # доходило искажённым (см. mtu.apply)
            index = body.get("index") or mtu.egress().get("index", 0)
            ok, msg = mtu.apply(index, body.get("value"))
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path.startswith("/api/sub/"):
            return self._subs(path.rsplit("/", 1)[-1], body)

        if path == "/api/apply":
            data = storage.load()
            ok, msg = xrayconf.apply(data)
            if not ok:
                return self._send(400, {"error": msg})
            if data.get("disabled"):
                # Запускать ядро у выключенного приложения нельзя - это
                # включило бы его наполовину, без zapret и автозапуска
                return self._send(200, {"ok": True, "message": msg +
                                        ". Приложение отключено - настройки "
                                        "заработают, когда нажмёшь «Включить»"})
            ok2, msg2 = checks.restart_xray()
            if not ok2:
                # Конфиг записан, но работает не он - это ошибка, а не успех
                return self._send(400, {"error": msg + ", но " + msg2})
            return self._send(200, {"ok": True, "message": msg + ", " + msg2})

        if path == "/api/proxy/fix":
            data = storage.load()
            msgs = install.apply_local_parts(data["http_port"], shortcut=False)
            return self._send(200, {"ok": True, "message": "; ".join(msgs)})

        if path == "/api/core/bundle":
            ok, msg = install.core_from_bundle()
            progress.finish()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/core/update":
            ok, msg = install.download_core()
            progress.finish()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/setup":
            ok, msg = install.setup(bool(body.get("shortcut", True)))
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/defender/exclude":
            ok, msg = install.defender_exclude()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/uninstall":
            ok, msg = install.uninstall(bool(body.get("zapret")),
                                        bool(body.get("files")))
            if not ok:
                return self._send(400, {"error": msg})
            # если сносим файлы, панель должна уйти следом: она живёт внутри
            if body.get("files"):
                threading.Timer(2.0, lambda: self.server.shutdown()).start()
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/power":
            if body.get("on"):
                ok, msg = install.enable()
            else:
                ok, msg = install.disable()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/calls":
            if body.get("on"):
                ok, msg = calls.enable()
            else:
                ok, msg = calls.disable()
            log("звонки через туннель: " + msg)
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if path == "/api/update/check":
            return self._send(200, updater.check(force=True))

        if path == "/api/update/apply":
            ok, msg = updater.apply()
            if not ok:
                return self._send(400, {"error": msg})
            log("обновление: " + msg)
            # Новая панель погасит эту через taskkill, и значок остался бы
            # призраком до наведения мыши
            system_api.stop_tray()
            return self._send(200, {"ok": True, "message": msg,
                                    "latest": updater.cached().get("latest", "")})

        if path.startswith("/api/zapret/"):

            return self._zapret(path.rsplit("/", 1)[-1], body)

        if path == "/api/bye":
            # Обновление страницы шлёт то же событие, что и закрытие вкладки.
            # Поэтому не выходим сразу, а даём несколько секунд: если это была
            # перезагрузка, вкладка вернётся и пришлёт ping - тогда остаёмся.
            bye_at[0] = time.time()
            log("вкладка прощается, жду возврата")
            return self._send(200, {"ok": True})

        if path == "/api/diagnose":
            data = storage.load()
            port = 0
            for prof in data.get("profiles", []):
                if prof.get("enabled", True) and storage.profile_domains(prof):
                    port = prof["port"]
                    break
            return self._send(200, checks.diagnose(body.get("url", ""), port))

        if path == "/api/check":

            return self._send(200, run_checks())

        self._send(404, {"error": "Нет такого метода"})

    def _subs(self, action, body):
        if action == "add":
            return self._sub_add(body)

        if action == "update":
            known = [s.get("id") for s in storage.load().get("subscriptions", [])]
            ids = [body["id"]] if body.get("id") else None
            if not known or (ids and ids[0] not in known):
                return self._send(404, {"error": "Подписка не найдена"})
            done, failed = [], []
            for ok, title, msg in subs.refresh_stored(ids):
                (done if ok else failed).append("%s: %s" % (title, msg))
            if not done:
                return self._send(400, {"error": "; ".join(failed)})
            return self._send(200, {"ok": True,
                                    "message": "; ".join(done + failed)})

        data = storage.load()

        if action == "remove":
            sub_id = body.get("id")
            data["subscriptions"] = [s for s in data.get("subscriptions", [])
                                     if s.get("id") != sub_id]
            servers_api.forget_sub(data, sub_id)
            # Профили, которые на ней сидели, отпускаем: без этого они
            # остались бы без серверов и молча выпали из конфига.
            for p in data["profiles"]:
                if p.get("sub_id") == sub_id:
                    p["sub_id"] = ""
            storage.save(data)
            return self._send(200, {"ok": True, "message": "Подписка убрана"})

        if action == "attach":
            p = storage.find(data, body.get("profile"))
            if not p:
                return self._send(404, {"error": "Профиль не найден"})
            sub_id = (body.get("id") or "").strip()
            if sub_id and not subs.find(data, sub_id):
                return self._send(404, {"error": "Подписка не найдена"})
            p["sub_id"] = sub_id
            storage.save(data)
            if sub_id:
                sub = subs.find(data, sub_id)
                return self._send(200, {"ok": True, "message":
                                        "Профиль «%s» переключается между %d серверами"
                                        % (p.get("name") or p["id"],
                                           len(sub.get("servers") or []))})
            return self._send(200, {"ok": True, "message":
                                    "Профиль отвязан от подписки"})

        return self._send(404, {"error": "Нет такого действия"})

    def _sub_add(self, body):
        url = (body.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return self._send(400, {"error": "Нужна ссылка вида https://…"})
        data = storage.load()
        for s in data.get("subscriptions", []):
            if s.get("url") == url:
                return self._send(400, {"error": "Такая подписка уже добавлена"})
        # Качаем без замка - это до двух минут. Записываем потом в свежие
        # данные: человек за это время мог что-то поменять в окне.
        sub = {"id": "", "url": url, "servers": []}
        ok, msg = subs.refresh(sub)
        if not ok:
            return self._send(400, {"error": msg})
        with storage.edit() as data:
            if any(s.get("url") == url for s in data.get("subscriptions", [])):
                return self._send(400, {"error": "Такая подписка уже добавлена"})
            sub["id"] = subs.next_id(data)
            data.setdefault("subscriptions", []).append(sub)
            text ="%s: %s" % (sub.get("title") or "подписка", msg)

            if not data["profiles"]:
                # Чистая машина: одной подписки мало, профиль с доменами
                # всё равно нужен - без него в конфиг не попадёт ничего и
                # человек решит, что приложение не работает. Заводим его
                # сами и наполняем встроенным каталогом: это ровно то, на
                # что жалуются чаще всего, и каждый домен там проверен.
                p = {
                    "id": storage.next_id(data),
                    "name": sub.get("title") or "Подписка",
                    "port": storage.free_port(data),
                    "sub_id": sub["id"],
                    "link": "",
                    "enabled": True,
                    "groups": [{
                        "id": "g%d" % (n + 1),
                        "name": svc["name"],
                        "color": svc["color"],
                        "domains": list(svc["domains"]),
                    } for n, svc in enumerate(catalog.SERVICES)],
                }
                data["profiles"].append(p)
                text += ", заведён профиль «%s» с %d группами доменов" % (
                    p["name"], len(p["groups"]))
            else:
                # Есть профили - цепляем к первому, у которого ещё нет
                # своего сервера. Чужие ссылки молча не подменяем.
                for p in data["profiles"]:
                    if not p.get("sub_id") and not p.get("link"):
                        p["sub_id"] = sub["id"]
                        text += ", привязана к профилю «%s»" % (p.get("name") or p["id"])
                        break
                else:
                    text += ". Выбери профиль в списке ниже и нажми «Привязать»"
        return self._send(200, {"ok": True, "message": text})

    def _zapret(self, action, body):
        folder = body.get("folder") or zapret.installed_dir()

        if action == "latest":
            tag, url, name = zapret.latest()
            if not tag:
                return self._send(400, {"error": url})
            return self._send(200, {"tag": tag, "url": url, "name": name,
                                    "installed": zapret.version_of(folder)})

        if action == "bundle":
            ok, msg = zapret.install_from_bundle()
            progress.finish()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "update":
            ok, msg = zapret.update_managed()
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "install":
            tag, url, name = zapret.latest()
            if not tag:
                return self._send(400, {"error": url})
            ok, msg = zapret.download_and_unpack(url)
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": "Версия %s. %s" % (tag, msg)})

        if action == "gamefilter":
            ok, msg = zapret.set_game_filter(folder, body.get("mode", "off"))
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "service":
            if body.get("do") == "remove":
                ok, msg = zapret.remove_service(folder)
            else:
                ok, msg = zapret.install_service(folder, body.get("strategy", ""))
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "autopick":
            ok, msg = zapret.autopick(folder)
            report = zapret.autopick_report()
            if not ok:
                return self._send(400, {"error": msg, "report": report})
            return self._send(200, {"ok": True, "message": msg, "report": report})

        if action == "autotest":
            ok, msg = zapret.start_full_test(folder, bool(body.get("apply", True)))
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "tests":
            ok, msg = zapret.run_tests(folder)
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        if action == "manager":
            ok, msg = zapret.open_manager(folder)
            if not ok:
                return self._send(400, {"error": msg})
            return self._send(200, {"ok": True, "message": msg})

        return self._send(404, {"error": "Нет такого действия"})

    def _update_profile(self, body):

        data = storage.load()
        p = storage.find(data, body.get("id"))
        if not p:
            return self._send(404, {"error": "Профиль не найден"})
        if "name" in body:
            p["name"] = body["name"].strip() or p["name"]
        if "enabled" in body:
            p["enabled"] = bool(body["enabled"])
        if "port" in body:
            try:
                port = int(body["port"])
            except (TypeError, ValueError):
                return self._send(400, {"error": "Порт должен быть числом"})
            if port in (10808, 10809):
                return self._send(400, {"error": "Порты 10808 и 10809 оставлены под Happ"})
            if port in (data["socks_port"], data["http_port"]):
                return self._send(400, {"error": "Это порт главного входа"})
            busy = storage.busy_ports(data) - {p.get("port")}
            if port in busy:
                return self._send(400, {"error": "Порт уже занят другим профилем"})
            p["port"] = port
        storage.save(data)
        return self._send(200, {"ok": True})

    def _add_domains(self, body):
        data = storage.load()
        p = storage.find(data, body.get("id"))
        if not p:
            return self._send(404, {"error": "Профиль не найден"})
        group_name = (body.get("group") or "").strip() or None
        if "group_id" in body:
            group = storage.find_group(p, body["group_id"])
            if not group:
                return self._send(404, {"error": "Группа не найдена"})
            group_name = group["name"]
        existing = None
        added = []
        raw_text = str(body.get("domains", "")).replace(",", "\n")
        for raw in raw_text.splitlines():
            d = clean_domain(raw)
            if not d:
                continue
            group, ok = storage.add_domain(p, d, group_name)
            if ok:
                added.append(d)
            elif group:
                existing = group["name"]
        storage.save(data)
        return self._send(200, {"added": added, "existing": existing})


def already_running():
    """Кто сидит на нашем порту: "ours", "foreign" или "".

    Windows разрешает двум процессам сесть на один порт (SO_REUSEADDR),
    и тогда запросы уходят то одному, то другому - мы на это уже
    напарывались, когда панель отвечала старым кодом. Поэтому проверяем
    сами, до попытки занять порт.

    Версию спрашиваем не из любопытства. Если там панель прежней сборки,
    новый exe раньше просто открывал её вкладку и выходил: человек видел
    старое окно и решал, что обновление не сработало.
    """
    try:
        with socket.create_connection(("127.0.0.1", PORT), 1.0):
            pass
    except OSError:
        return ""
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % PORT,
                                    timeout=4) as r:
            data = json.loads(r.read().decode("utf-8"))
            there_ver = data.get("version", "")
            there_exe = data.get("panel_exe", "")
    except Exception:
        there_ver, there_exe = "", ""
    same_exe = (bool(there_exe)
                and os.path.normcase(os.path.abspath(there_exe))
                == os.path.normcase(os.path.abspath(storage.EXE_PATH)))
    return "ours" if there_ver == storage.APP_VERSION and same_exe else "foreign"


def stop_foreign_panel():
    """Гасит панель прежней сборки на нашем порту.

    Прав не нужно: это процесс той же учётки. Чужие программы не трогаем -
    убиваем только себя же прежнего: panel.exe, python или релизный exe.

    Релизные exe называются ZapretPlusPlus-1.2.3-full.exe, и под прежний
    фильтр «panel или python» они не попадали: новая версия не могла
    погасить старую и писала «закрой её окно вручную» - а окна у панели
    нет. На этом держится и кнопка обновления.
    """
    ps = (
        "Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue |"
        " ForEach-Object { Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue } |"
        " Where-Object { $_.ProcessName -match '^(panel|python|pythonw)$|^ZapretPlusPlus' } |"
        " ForEach-Object { $_.Id }" % PORT
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        pids = [x.strip() for x in (r.stdout or "").split() if x.strip().isdigit()]
    except Exception:
        return False
    mine = str(os.getpid())
    killed = 0
    for pid in pids:
        if pid == mine:
            continue
        try:
            subprocess.run(["taskkill", "/f", "/pid", pid], capture_output=True,
                           timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            killed += 1
        except Exception:
            pass
    if killed:
        try:
            keeper.stop()
        except Exception:
            pass
        time.sleep(1.5)
    return bool(killed)


def main():
    # Режим сторожа ядра: без окна, без сервера и вкладки (см. keeper.py)
    if keeper.DAEMON_FLAG in sys.argv[1:]:
        sys.exit(keeper.main())
    # Страж обновления: проверяет новую версию и при неудаче откатывает (updater.py)
    if updater.GUARD_FLAG in sys.argv[1:]:
        sys.exit(updater.guard_main(sys.argv[sys.argv.index(updater.GUARD_FLAG) + 1:]))
    # Режим «только значок» (Run при входе): нечего показывать - выходим молча
    why = tray_api.skip_reason()
    if why:
        log("режим значка не нужен: " + why)
        return
    # Запущены кнопкой «Обновить»: старая вкладка сама перезагрузится,
    # когда увидит новую версию, - вторую открывать незачем.
    after_update = bool(os.environ.get("ZAPRETPP_AFTER_UPDATE"))
    no_browser = (bool(os.environ.get("XRAY_APP_NO_BROWSER")) or after_update
                  or tray_api.tray_mode())
    url = "http://127.0.0.1:%d/" % PORT
    who = already_running()
    if who == "ours":
        log("панель уже запущена, открываю вкладку")
        if not no_browser:
            webbrowser.open(url)
        return
    if who == "foreign":
        log("на порту панель прежней сборки, заменяю её собой")
        if not stop_foreign_panel():
            log("прежнюю панель погасить не вышло, закрой её окно вручную")
            if not no_browser:
                webbrowser.open(url)
            return
    # Windows отдаёт занятый порт второму процессу - выключаем это,
    # чтобы вместо тихого раздвоения получить честную ошибку.
    ThreadingHTTPServer.allow_reuse_address = 0
    # Погашенная панель отпускает порт не мгновенно - даём ей пару секунд
    server = None
    for attempt in range(10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            break
        except OSError:
            if attempt == 9:
                raise
            time.sleep(0.5)

    started_at[0] = time.time()
    log("панель поднялась на " + url)
    # Уборка после обновления: прежний exe и недокачанные файлы
    updater.after_start(log)

    # Готовим всё, что не требует прав: вспомогательные файлы, ядро из
    # сборки, профили, конфиг, автозапуск, прокси. На чистой машине это
    # и есть вся установка - человек просто запустил exe. Идемпотентно,
    # поэтому гоняем при каждом запуске.
    ok, msg = install.autosetup()
    log(("автонастройка: " if ok else "автонастройка не прошла: ") + msg)

    # Системный прокси иногда сбрасывается сам: Windows восстанавливает
    # старые настройки из блоба, и браузер уходит напрямую. Чиним молча
    # при каждом запуске - прав администратора для этого не нужно.
    heal_proxy(" при запуске")

    # Версии считаем в фоне: сеть может отвечать долго,
    # а окно должно открыться сразу.
    install.start_version_check()
    updater.start_check()
    # Значок в трее: с ним панель живёт без вкладки (см. watchdog). Не
    # поднялся - работаем по-старому и закрываемся вместе с вкладкой.
    system_api.start_tray(url, lambda: threading.Thread(
        target=server.shutdown, daemon=True).start())
    system_api.start_background()
    dpi_api.start_background()
    tray_api.on_start(url)
    tray_api.start_background()
    threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    # переменная нужна для проверок: сервер поднимается, а вкладка не лезет
    if not no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("остановлена с клавиатуры")
    finally:
        system_api.stop_tray()


if __name__ == "__main__":
    main()

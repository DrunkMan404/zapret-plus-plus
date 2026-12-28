# -*- coding: utf-8 -*-
"""Группа 1: жизнь без окна. Значок при входе, быстрые действия, «Что не так?»,
отчёт без секретов, ротация журналов и копий.

В server.py подключены только маршруты (GET_PATHS/POST_PATHS) и три вызова
(tray_mode, on_start, start_background). Опросы окна сюда не попадают:
`/api/tray/status` читает реестр и profiles.json, процессов не запускает
(tests/test_tray_nospawn.py). Диагностика и отчёт - по кнопке, там можно.
"""

import io
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time

import checks
import install
import keeper
import procinfo
import regtools
import storage
import system_api
import vless

RUN_NAME = "ZapretPlusPlus-tray"       # запись в Run: панель «только значок»
TRAY_FLAG = "--tray"
TRAY_GRACE = 180                       # столько ждём значок на старте входа

GET_PATHS = ("/api/tray/status",)
POST_PATHS = ("/api/tray/login", "/api/tray/diagnose", "/api/tray/report")

# Ротация: сколько хранить
PANEL_LOG_LIMIT = 1000000
XRAY_LOG_LIMIT = 2000000
KEEP_BACKUPS = 30                      # config-*.json в backups/
KEEP_BROKEN = 5                        # profiles.json.broken-*
KEEP_REPORTS = 10
JANITOR_EVERY = 1800


def log(text):
    system_api.log(text)


# ---------- значок при входе в Windows ----------

def tray_mode():
    """Панель запущена как «только значок»: без вкладки (Run при входе)."""
    return TRAY_FLAG in sys.argv[1:] or bool(os.environ.get("ZAPRETPP_TRAY_ONLY"))


def login_enabled(data=None):
    return bool((data or storage.load()).get("tray_login", True))


def login_command():
    """Чем запускать при входе: тот же exe, что у сторожа, но с --tray."""
    cmd = list(keeper.command())
    cmd[-1] = TRAY_FLAG
    return cmd


def login_value():
    return " ".join('"%s"' % a for a in login_command())


def want_login(data=None):
    data = data or storage.load()
    return login_enabled(data) and not data.get("disabled")


def sync_login():
    """Приводит запись в Run в согласие с настройкой. Прав не нужно.

    Вызывается при каждом запуске панели: после «Обновить» путь к exe мог
    смениться (имя релиза с версией), и старая запись повела бы в никуда.
    Отключённое приложение записи не держит: «Отключить» обещает убрать
    автозапуск. -> что сделано: "set" / "del" / "".
    """
    cur = regtools.run_value(RUN_NAME)
    if want_login():
        want = login_value()
        if cur != want:
            regtools.set_run_value(RUN_NAME, want)
            return "set"
        return ""
    if cur:
        regtools.del_run_value(RUN_NAME)
        return "del"
    return ""


def skip_reason():
    """Почему панель в режиме --tray должна сразу выйти, или пустая строка."""
    if not tray_mode():
        return ""
    data = storage.load()
    if data.get("disabled"):
        return "приложение отключено"
    if not login_enabled(data):
        return "значок при входе выключен в настройках"
    return ""


def start_grace(default):
    """Сколько ждать первую вкладку. В режиме «только значок» вкладки не
    будет вовсе: ждём значок, пока Проводник поднимется после входа."""
    return TRAY_GRACE if tray_mode() else default


def on_start(url):
    """После server.start_tray: синхронизирует запись и догоняет значок."""
    try:
        done = sync_login()
        if done:
            log("значок при входе: запись в автозапуске %s" % (
                "обновлена" if done == "set" else "убрана"))
    except Exception as e:
        log("значок при входе: %s" % e)
    if tray_mode() and not system_api.tray_on():
        threading.Thread(target=_retry_tray, args=(url,), name="tray-retry",
                         daemon=True).start()


def _retry_tray(url, every=5, total=TRAY_GRACE - 30):
    """При входе Проводник часто ещё не готов: пробуем, пока не примет."""
    end = time.time() + total
    while time.time() < end and not system_api.tray_on():
        time.sleep(every)
        try:
            if system_api.start_tray(url, system_api._quit[0] or (lambda: None)):
                return
        except Exception as e:
            log("значок: повторная попытка: %s" % e)
    if not system_api.tray_on():
        log("значок так и не поднялся, панель закроется")


def set_login(on):
    with storage.edit() as data:
        data["tray_login"] = bool(on)
    sync_login()
    return login_status()


def login_status():
    data = storage.load()
    return {"login": login_enabled(data),
            "registered": regtools.run_value(RUN_NAME) == login_value(),
            "disabled": bool(data.get("disabled")),
            "tray": system_api.tray_on(),
            "tray_mode": tray_mode()}


# ---------- быстрые действия из меню значка ----------

def zapret_installed():
    """Есть ли служба zapret: по реестру, процессов не запускаем."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\zapret"):
            return True
    except Exception:
        return False


def menu_info(base):
    """Данные для меню: вызывается, когда меню открывают, а не по таймеру.
    Состояние службы zapret узнаётся здесь (sc), в опросах его нет."""
    info = dict(base)
    quick = {"calls": bool(storage.load().get("calls_tunnel")),
             "zapret": None}
    if zapret_installed():
        try:
            import zapret
            quick["zapret"] = zapret.service_state()
        except Exception:
            quick["zapret"] = "неизвестно"
    info["quick"] = quick
    return info


_action = threading.Lock()


def _say(text):
    system_api.deliver("quick", "Zapret++", text)


def toggle_calls():
    import calls
    on = bool(storage.load().get("calls_tunnel"))
    try:
        ok, msg = calls.disable() if on else calls.enable()
    except Exception as e:
        ok, msg = False, str(e)
    return ok, msg


def toggle_zapret():
    import zapret
    state = zapret.service_state()
    if state == "нет":
        return False, "zapret не установлен: сначала поставьте его на вкладке «Обход DPI»"
    lines = install.ZAPRET_OFF if state == "работает" else install.ZAPRET_ON
    ok, done = install._run_admin(lines, "zpp-zapret-quick", empty="служба zapret не найдена")
    return ok, done if ok else "Не вышло: " + done


def check_now():
    result = run_diagnosis()
    return result["ok"], result["summary"]


def on_command(cmd):
    """Пункты меню, которых не знает system_api. Один за раз."""
    import tray
    work = {tray.CMD_CALLS: toggle_calls, tray.CMD_ZAPRET: toggle_zapret,
            tray.CMD_CHECK: check_now}.get(cmd)
    if not work:
        return
    if not _action.acquire(False):
        _say("Предыдущее действие ещё выполняется")
        return
    try:
        ok, msg = work()
        _say(msg or ("Готово" if ok else "Не вышло"))
    except Exception as e:
        _say("Не вышло: %s" % e)
    finally:
        _action.release()


# ---------- «Что не так?» ----------

PRIORITY = ("dns", "conflict", "proxy", "tunnel", "zapret", "mtu")
HAPPS = ("happ.exe", "v2rayn.exe", "nekoray.exe")


def _resolve(names=("www.google.com", "yandex.ru"), timeout=4.0):
    """Находится ли хоть одно имя системным резолвером (в потоке: он не
    умеет таймаут)."""
    ok = threading.Event()

    def one(name):
        try:
            socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)
            ok.set()
        except OSError:
            pass

    for n in names:
        threading.Thread(target=one, args=(n,), daemon=True).start()
    ok.wait(timeout)
    return ok.is_set()


class DiagEnv:
    """Настоящие замеры; в тестах подменяются целиком."""

    def internet(self):
        return checks.internet_up()

    def resolves(self):
        return _resolve()

    def core(self):
        return system_api.core_state()

    def tunnel(self):
        ok, ms, _ip = system_api.sample_once()
        return ok, ms

    def keeper_running(self):
        return keeper.running()

    def zapret(self):
        """None - не установлен, иначе "работает"/"остановлена"/…"""
        if not zapret_installed():
            return None
        import zapret
        return zapret.service_state()

    def mtu(self):
        import mtu
        return mtu.status()

    def proxy(self):
        return install.status()

    def processes(self, name):
        return procinfo.processes(name)

    def port_owner(self):
        return install.port_owner()


def _step(sid, title, state, text):
    return {"id": sid, "title": title, "state": state, "text": text}


def _s_dns(env):
    if not env.internet():
        return _step("dns", "DNS и сеть", "bad",
                     "Нет интернета у провайдера: прямые адреса не отвечают. "
                     "Дело не в Zapret++ - проверьте кабель, Wi-Fi и роутер.")
    if not env.resolves():
        return _step("dns", "DNS и сеть", "bad",
                     "Интернет есть, но имена сайтов не находятся: не работает DNS. "
                     "Смените DNS в настройках сетевого адаптера (например, 1.1.1.1).")
    return _step("dns", "DNS и сеть", "ok", "Интернет и DNS отвечают")


def _s_tunnel(env):
    core = env.core()
    st = core.get("state")
    if st == "off":
        return _step("tunnel", "Туннель", "skip", "Приложение отключено")
    if st == "foreign":
        return _step("tunnel", "Туннель", "bad", core.get("label", "порт занят чужим процессом"))
    if st != "ours":
        extra = "" if env.keeper_running() else " Сторож ядра тоже не работает."
        return _step("tunnel", "Туннель", "bad",
                     "Наше ядро не держит порт (%s).%s Откройте окно и нажмите «Применить»."
                     % (core.get("label", "не запущено"), extra))
    ok, ms = env.tunnel()
    if ok:
        return _step("tunnel", "Туннель", "ok", "Ядро работает, сервер отвечает за %d мс" % ms)
    return _step("tunnel", "Туннель", "bad",
                 "Ядро работает, но через сервер ничего не проходит: сервер не отвечает "
                 "или кончилась подписка.")


def _s_zapret(env):
    state = env.zapret()
    if state is None:
        return _step("zapret", "zapret", "skip", "Не установлен")
    if state == "работает":
        return _step("zapret", "zapret", "ok", "Служба работает")
    return _step("zapret", "zapret", "warn",
                 "Служба zapret %s: обход блокировок без туннеля не действует." % state)


def _s_mtu(env):
    try:
        m = env.mtu()
    except Exception as e:
        return _step("mtu", "MTU", "skip", "Измерить не вышло: %s" % e)
    if m.get("need_fix"):
        return _step("mtu", "MTU", "warn",
                     "MTU сетевой карты завышен (%s, а проходит %s): крупные пакеты теряются. "
                     "Исправляется на вкладке «Система»."
                     % (m.get("adapter_mtu"), m.get("path_mtu")))
    if not m.get("path_mtu"):
        return _step("mtu", "MTU", "skip", m.get("text", "Не измерен"))
    return _step("mtu", "MTU", "ok", m.get("text", "В порядке"))


def _s_proxy(env):
    st = env.proxy()
    if st.get("disabled"):
        return _step("proxy", "Системный прокси", "skip", "Приложение отключено")
    if not st.get("ports_ok"):
        return _step("proxy", "Системный прокси", "bad",
                     "Порты ядра закрыты: прокси некуда вести. Нажмите «Применить».")
    if not st.get("proxy_ok"):
        return _step("proxy", "Системный прокси", "warn",
                     "Системный прокси сбит или чужой (сейчас: %s). Панель вернёт его сама "
                     "в течение минуты, либо нажмите «Применить»." % (st.get("proxy_now") or "пусто"))
    return _step("proxy", "Системный прокси", "ok", "Смотрит на наше ядро")


def _s_conflict(env):
    found = [n for n in HAPPS if env.processes(n)]
    pid, path = env.port_owner()
    core = env.core()
    if found:
        names = ", ".join(n[:-4] for n in found)
        return _step("conflict", "Конфликт с другими программами", "warn",
                     "Запущено: %s. Эти программы тоже ставят системный прокси и могут "
                     "перебивать наш. Закройте их или отключите у них системный прокси." % names)
    if core.get("state") == "foreign":
        name = os.path.basename(path) if path else "неизвестный процесс"
        return _step("conflict", "Конфликт с другими программами", "bad",
                     "Порт нашего ядра занят процессом %s." % name)
    return _step("conflict", "Конфликт с другими программами", "ok", "Не найдено")


STEPS = (_s_dns, _s_tunnel, _s_zapret, _s_mtu, _s_proxy, _s_conflict)


def verdict(steps):
    """Один понятный итог: первая беда по важности, затем первое замечание."""
    by_id = {s["id"]: s for s in steps}
    for level, head in (("bad", ""), ("warn", "Есть замечание. ")):
        for sid in PRIORITY:
            s = by_id.get(sid)
            if s and s["state"] == level:
                return False if level == "bad" else True, head + s["text"]
    return True, "Всё в порядке: сеть, туннель, прокси и конфликты проверены, проблем не найдено."


_diag_lock = threading.Lock()


def run_diagnosis(env=None):
    env = env or DiagEnv()
    steps = []
    for fn in STEPS:
        try:
            steps.append(fn(env))
        except Exception as e:
            sid = fn.__name__[3:]
            steps.append(_step(sid, sid, "skip", "Проверка не удалась: %s" % e))
    ok, summary = verdict(steps)
    bad = any(s["state"] == "bad" for s in steps)
    return {"ok": not bad, "summary": summary, "steps": steps}


# ---------- отчёт без секретов ----------

SAFE_URL = re.compile(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?\S*", re.I)
_RULES = [
    (re.compile(r"\b(?:vless|trojan|ss|vmess|hysteria2|hy2|tuic|wireguard)://\S+", re.I),
     "<ссылка скрыта>"),
    (re.compile(r"https?://\S+", re.I), "<адрес скрыт>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b(?:github_pat_|ghp_|gho_)[A-Za-z0-9_]+"), "<токен>"),
    (re.compile(r"\b(?!127\.|0\.0\.0\.0)(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
    (re.compile(r"(?<![0-9A-Za-z:])(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}(?![0-9A-Za-z:])"), "<ip6>"),
    (re.compile(r"(?<![0-9A-Za-z:])(?:[0-9a-fA-F]{1,4}:){1,6}:(?:[0-9a-fA-F]{1,4})?(?![0-9A-Za-z:])"), "<ip6>"),
    (re.compile(r"[A-Za-z0-9_\-]{32,}"), "<секрет>"),
]
SERVER_KEYS = tuple(vless.SECRET_FIELDS) + ("host", "sni", "ws_host", "link", "url",
                                            "service_name", "path")


def secret_values():
    """Всё, что в профилях и подписках выдаёт сервер: ищем дословно и в любом
    регистре - в журнале это может быть не в виде ссылки."""
    out = set()
    try:
        data = storage.load()
    except Exception:
        return out
    items = list(data.get("profiles", []))
    for s in data.get("subscriptions", []):
        items.append(s)
        items.extend(x for x in s.get("servers", []) if isinstance(x, dict))
    for it in items:
        for k in SERVER_KEYS:
            v = it.get(k)
            if isinstance(v, str) and len(v) >= 4 and v != "/":
                out.add(v)
    return out


def scrub(text, extra=()):
    """Убирает из текста ключи, UUID, ссылки, адреса, имя пользователя."""
    literal = set(extra) | secret_values()
    home = os.path.expanduser("~")
    if home and home != "~":
        literal.add(home)
    for v in sorted(literal, key=len, reverse=True):
        text = re.sub(re.escape(v), "<скрыто>", text, flags=re.I)
    user = os.environ.get("USERNAME") or ""
    if len(user) >= 3:
        text = re.sub(re.escape(user), "<user>", text, flags=re.I)
    keep = {}

    def hold(m):
        keep["k%d" % len(keep)] = m.group(0)
        return "\x00%d\x00" % (len(keep) - 1)

    text = SAFE_URL.sub(hold, text)
    for rule, repl in _RULES:
        text = rule.sub(repl, text)
    text = re.sub("\x00(\\d+)\x00", lambda m: keep["k%s" % m.group(1)], text)
    return text


def tail(path, lines=200, limit=60000):
    try:
        with io.open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            raw = f.read()
    except OSError:
        return "(файла нет)"
    return "\n".join(raw.decode("utf-8", "replace").splitlines()[-lines:])


def build_report(diagnosis=None):
    """Текст отчёта: состояние, итог проверки, хвосты журналов. Секретов нет."""
    d = diagnosis or run_diagnosis()
    data = storage.load()
    core = system_api.core_state()
    parts = ["Отчёт Zapret++", "=" * 14,
             "Версия: %s" % storage.APP_VERSION,
             "Время: %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
             "Система: %s" % platform.platform(),
             "", "Состояние",
             "  ядро: %s" % core.get("label"),
             "  приложение отключено: %s" % bool(data.get("disabled")),
             "  профилей: %d, подписок: %d" % (len(data.get("profiles", [])),
                                               len(data.get("subscriptions", []))),
             "  значок при входе: %s" % ("да" if login_enabled(data) else "нет"),
             "  звонки через туннель: %s" % ("да" if data.get("calls_tunnel") else "нет"),
             "  сторож ядра: %s" % ("работает" if keeper.running() else "не работает"),
             "", "Проверка («Что не так?»): " + d["summary"]]
    for s in d["steps"]:
        parts.append("  [%s] %s: %s" % (s["state"], s["title"], s["text"]))
    for title, name in (("panel.log", "panel.log"), ("keeper.log", "keeper.log"),
                        ("xray.log", "xray.log")):
        parts += ["", "---- %s (последние строки) ----" % title,
                  tail(os.path.join(storage.APP_DIR, name))]
    return scrub("\n".join(parts) + "\n")


def reports_dir():
    return os.path.join(storage.DATA_DIR, "reports")


def save_report(reveal=False, diagnosis=None):
    text = build_report(diagnosis)
    os.makedirs(reports_dir(), exist_ok=True)
    path = os.path.join(reports_dir(), "report-%s-%03d.txt" % (
        time.strftime("%Y%m%d-%H%M%S"), int(time.time() * 1000) % 1000))
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)
    prune(reports_dir(), "report-*.txt", KEEP_REPORTS)
    if reveal:
        _reveal(path)
    return path, len(text)


def _reveal(path):
    try:
        subprocess.Popen(["explorer", "/select,", path],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


# ---------- ротация журналов и копий ----------

def prune(folder, pattern, keep):
    """Оставляет `keep` самых новых файлов по шаблону. -> сколько удалено."""
    import fnmatch
    try:
        names = [n for n in os.listdir(folder) if fnmatch.fnmatch(n, pattern)]
    except OSError:
        return 0
    paths = sorted((os.path.join(folder, n) for n in names),
                   key=lambda p: (os.path.getmtime(p), p), reverse=True)
    removed = 0
    for p in paths[keep:]:
        try:
            os.remove(p)
            removed += 1
        except OSError:
            pass
    return removed


def rotate_file(path, limit):
    """Файл больше предела уходит в `.1` (прошлый `.1` затирается).

    Журнал ядра держит открытым сам xray: переименовать его может не
    получиться - тогда копируем хвост в `.1` и обрезаем на месте.
    """
    try:
        if os.path.getsize(path) <= limit:
            return False
    except OSError:
        return False
    old = path + ".1"
    try:
        os.replace(path, old)
        return True
    except OSError:
        pass
    try:
        with io.open(path, "rb") as f:
            f.seek(-min(limit // 2, os.path.getsize(path)), os.SEEK_END)
            keep = f.read()
        with io.open(old, "wb") as f:
            f.write(keep)
        with io.open(path, "r+b") as f:
            f.truncate(0)
        return True
    except OSError:
        return False


def rotate_all():
    """Один проход уборки. keeper.log ограничивает сам (keeper.LOG_LIMIT)."""
    done = {}
    done["panel.log"] = rotate_file(os.path.join(storage.APP_DIR, "panel.log"), PANEL_LOG_LIMIT)
    done["xray.log"] = rotate_file(os.path.join(storage.XRAY_DIR, "xray.log"), XRAY_LOG_LIMIT)
    done["backups"] = prune(os.path.join(storage.XRAY_DIR, "backups"), "config-*.json", KEEP_BACKUPS)
    done["broken"] = prune(storage.DATA_DIR, "profiles.json.broken-*", KEEP_BROKEN)
    return done


def start_background():
    def janitor():
        while True:
            try:
                done = rotate_all()
                if any(done.values()):
                    log("уборка журналов: %s" % ", ".join(
                        "%s=%s" % kv for kv in done.items() if kv[1]))
            except Exception as e:
                log("уборка журналов: %s" % e)
            time.sleep(JANITOR_EVERY)

    threading.Thread(target=janitor, name="janitor", daemon=True).start()


# ---------- маршруты ----------

def get(path):
    if path == "/api/tray/status":
        return 200, login_status()
    return 404, {"error": "Нет такой страницы"}


def post(path, body):
    if path == "/api/tray/login":
        return 200, set_login(body.get("on", True))
    if path in ("/api/tray/diagnose", "/api/tray/report"):
        if not _diag_lock.acquire(False):
            return 409, {"error": "Проверка уже идёт, подождите"}
        try:
            d = run_diagnosis()
            if path == "/api/tray/diagnose":
                return 200, d
            p, size = save_report(reveal=bool(body.get("reveal")), diagnosis=d)
            return 200, {"ok": True, "path": p, "size": size, "summary": d["summary"]}
        finally:
            _diag_lock.release()
    return 404, {"error": "Нет такого метода"}

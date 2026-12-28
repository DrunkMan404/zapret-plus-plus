# -*- coding: utf-8 -*-
"""Фоновый сторож ядра: живёт без окна и вкладки.

Зачем. Раньше ядро xray стартовало один раз при входе в систему, а следить за
ним было некому: сторож прокси жил в панели и уходил через 25 секунд после
закрытия вкладки. Упало ядро - системный прокси продолжал смотреть на мёртвый
порт, браузер не открывал ничего, и человек видел «приложение сломало интернет».
Подписки обновлялись только при открытии окна: продавец сменил серверы, а
туннель молча умер.

Что делает сторож (`panel.exe --daemon`, его запускает задача планировщика
от пользователя с перезапуском при сбое, прав администратора это не требует):

  * ядро не слушает порт - поднимает его заново, с паузами 5, 10, 20, 40, 60 с;
  * после двух неудачных запусков снимает системный прокси только при отсутствии
    закреплённых маршрутов и возвращает его, когда ядро оживает;
  * раз в полчаса обновляет протухшие подписки и, если серверы сменились,
    пересобирает конфиг и перезапускает ядро.

Сторож один на пользователя (именованный mutex). Панель не мешает ему: пока она
сама перезапускает ядро, она кладёт отметку `core.hold`, и сторож ждёт.
"""

import ctypes
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time

import storage

MUTEX = "Local\\ZapretPlusPlus-keeper"
STATE = os.path.join(storage.APP_DIR, "keeper.json")
HOLD = os.path.join(storage.APP_DIR, "core.hold")
LOG = os.path.join(storage.APP_DIR, "keeper.log")
LOG_LIMIT = 200000

POLL = 4.0                    # как часто смотрим на ядро
DEAD_POLLS = 2                # столько проверок подряд ядро должно молчать
FAILS_BEFORE_PROXY_OFF = 2    # столько неудачных запусков - и прокси снимаем
BACKOFF = (5, 10, 20, 40, 60)
SUBS_EVERY = 1800             # как часто проверять подписки, секунд
DAEMON_FLAG = "--daemon"

_ERROR_ALREADY_EXISTS = 183
_SYNCHRONIZE = 0x00100000

if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateMutexW.restype = ctypes.c_void_p
    _k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _k32.OpenMutexW.restype = ctypes.c_void_p
    _k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]


# ---------- один сторож на пользователя ----------

def running():
    """Работает ли сторож. Без дочерних процессов: смотрим, существует ли mutex."""
    if os.name != "nt":
        return False
    handle = _k32.OpenMutexW(_SYNCHRONIZE, 0, MUTEX)
    if handle:
        _k32.CloseHandle(handle)
        return True
    return False


def _acquire():
    """Занимает mutex. None - сторож уже есть."""
    handle = _k32.CreateMutexW(None, 0, MUTEX)
    if not handle:
        return None
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        _k32.CloseHandle(handle)
        return None
    return handle


# ---------- отметка «панель сама перезапускает ядро» ----------

def hold(seconds):
    """Просит сторожа не вмешиваться `seconds` секунд; 0 - снять просьбу."""
    try:
        if seconds <= 0:
            if os.path.isfile(HOLD):
                os.remove(HOLD)
            return
        with io.open(HOLD, "w", encoding="utf-8") as f:
            f.write(str(time.time() + seconds))
    except OSError:
        pass


def held(now=None):
    try:
        with io.open(HOLD, encoding="utf-8") as f:
            return float(f.read().strip() or 0) > (now or time.time())
    except (OSError, ValueError):
        return False


# ---------- состояние на диске ----------

def read_state():
    try:
        with io.open(STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(**changes):
    data = read_state()
    data.update(changes)
    try:
        tmp = STATE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, STATE)
    except OSError:
        pass


def log(text):
    """Журнал сторожа. Под pythonw консоли нет, поэтому только файл."""
    try:
        if os.path.isfile(LOG) and os.path.getsize(LOG) > LOG_LIMIT:
            with io.open(LOG, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-LOG_LIMIT // 2:]
            with io.open(LOG, "w", encoding="utf-8") as f:
                f.write(tail)
        with io.open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


# ---------- запуск и остановка ----------

def command():
    """Чем запускать сторожа: [программа, аргументы...]."""
    if getattr(sys, "frozen", False):
        return [storage.EXE_PATH, DAEMON_FLAG]
    py = sys.executable
    pyw = py[:-4] + "w.exe" if py.lower().endswith("python.exe") else py
    if not os.path.isfile(pyw):
        pyw = py
    script = os.path.join(os.path.dirname(storage.EXE_PATH), "server.py")
    return [pyw, script, DAEMON_FLAG]


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a or "")) == os.path.normcase(os.path.abspath(b or ""))


def current():
    """Тот ли сторож работает, что нужен этой панели: версия и файл те же."""
    info = read_state()
    return (info.get("version") == storage.APP_VERSION
            and _same_file(info.get("exe"), command()[0]))


def stop(wait=6.0):
    """Гасит работающего сторожа. Прав не нужно: процесс той же учётки."""
    pid = read_state().get("pid")
    if running() and isinstance(pid, int) and pid != os.getpid():
        try:
            subprocess.run(["taskkill", "/f", "/pid", str(pid)],
                           capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
    end = time.time() + wait
    while running() and time.time() < end:
        time.sleep(0.2)
    return not running()


def spawn():
    """Запускает сторожа отдельным процессом, переживающим панель."""
    import updater
    env = updater._clean_env()          # exe из PyInstaller не должен лезть в нашу папку
    env.pop("ZAPRETPP_AFTER_UPDATE", None)
    env["PYTHONUTF8"] = "1"
    try:
        subprocess.Popen(command(), cwd=storage.APP_DIR, env=env, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED | NEW_GROUP
    except OSError as e:
        return False, "сторож не запустился: %s" % e
    return True, "сторож запущен"


def spawn_tray():
    """Сразу поднимает значок: запись Run Windows выдерживает ещё секунд десять.

    Вторая копия (потом всё равно стартует Run) тихо выходит: панель уже есть.
    """
    import tray_api
    if not tray_api.want_login():
        return
    import updater
    env = updater._clean_env()
    env.pop("ZAPRETPP_AFTER_UPDATE", None)
    env["PYTHONUTF8"] = "1"
    subprocess.Popen(tray_api.login_command(), cwd=storage.APP_DIR, env=env,
                     close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x00000008 | 0x00000200)


def ensure_running():
    """Поднимает сторожа, если его нет или он от другой версии. -> текст для журнала."""
    if running():
        if current():
            return ""
        stop()
        ok, msg = spawn()
        return "сторож прежней версии заменён: " + msg
    ok, msg = spawn()
    return msg


# ---------- что сторож делает ----------

class Keeper:
    """Решения сторожа. Всё, что трогает систему, - через env: так логику
    проверяют тестами, не поднимая ядро и не трогая настоящий прокси."""

    def __init__(self, env, now=time.time, proxy_removed=False):
        self.env = env
        self.now = now
        self.dead_polls = 0
        self.seen_alive = False
        self.fails = 0
        self.next_try = 0.0
        self.proxy_removed = proxy_removed
        self.next_subs = now() + 60.0

    def step(self):
        """Один круг проверки. Возвращает короткую метку того, что случилось."""
        env = self.env
        now = self.now()
        if env.disabled():
            return "disabled"
        if env.held():
            self.dead_polls = 0
            self.seen_alive = True        # ядро перезапускает панель: оно было
            return "held"

        if env.core_alive():
            self.seen_alive = True
            self.dead_polls = 0
            self.fails = 0
            self.next_try = 0.0
            if self.proxy_removed:
                env.proxy_on()
                self.proxy_removed = False
                env.log("ядро снова отвечает, системный прокси возвращён")
                return "proxy-on"
            if now >= self.next_subs:
                self.next_subs = now + SUBS_EVERY
                env.background(env.refresh_subscriptions)
                return "subs"
            return "alive"

        self.dead_polls += 1
        # Ядра ещё ни разу не видели (вход в Windows): ждать подтверждения незачем
        if self.dead_polls < (DEAD_POLLS if self.seen_alive else 1):
            return "waiting"
        if now < self.next_try:
            return "backoff"

        ok, msg = env.start_core()
        if ok:
            self.fails = 0
            self.dead_polls = 0
            env.log("ядро не отвечало, поднял заново: " + msg)
            return "started"

        self.fails += 1
        self.next_try = now + BACKOFF[min(self.fails - 1, len(BACKOFF) - 1)]
        env.log("ядро не поднялось (попытка %d): %s" % (self.fails, msg))
        if (self.fails >= FAILS_BEFORE_PROXY_OFF and not self.proxy_removed
                and env.proxy_ours() and not env.has_pins()):
            env.proxy_off()
            self.proxy_removed = True
            env.log("ядро не поднимается - снял системный прокси, "
                    "интернет идёт напрямую")
            return "proxy-off"
        return "failed"


class SystemEnv:
    """Настоящие руки сторожа."""

    def disabled(self):
        import install
        return install.is_disabled()

    def held(self):
        return held()

    def core_alive(self):
        import checks
        return checks.port_open(storage.load()["http_port"], 0.6)

    def start_core(self):
        import install
        return install._start_own()

    def proxy_ours(self):
        import checks
        proxy = checks.system_proxy()
        want = "127.0.0.1:%d" % storage.load()["http_port"]
        return int(proxy.get("enabled", 0) or 0) == 1 and str(proxy.get("server", "")) == want

    def has_pins(self):
        return any(g.get("pin") and g.get("domains") for p in storage.load()["profiles"]
                   for g in p.get("groups", []))

    def proxy_off(self):
        import install
        install.proxy_off()
        write_state(proxy_off=True)

    def proxy_on(self):
        import install
        install.apply_local_parts(storage.load()["http_port"], shortcut=False)
        write_state(proxy_off=False)

    def log(self, text):
        log(text)

    def background(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def refresh_subscriptions(self):
        """Обновляет протухшие подписки; сменились серверы - перезапускает ядро."""
        try:
            import install
            import subs
            import xrayconf

            def signature():
                servers = [s.get("servers") for s in storage.load().get("subscriptions", [])]
                return hashlib.sha1(json.dumps(servers, sort_keys=True).encode("utf-8")).hexdigest()

            before = signature()
            results = subs.refresh_stored(only_stale=True)
            if not any(ok for ok, _, _ in results):
                return
            if signature() == before:
                log("подписки обновлены, список серверов тот же")
                return
            ok, msg = xrayconf.apply(storage.load())
            if not ok:
                log("подписки обновлены, но конфиг не собрался: " + msg)
                return
            ok, msg = install.restart(allow_admin=False)
            log("подписки обновлены, серверы сменились; ядро: " + msg)
        except Exception as e:
            log("обновление подписок споткнулось: %s" % e)


def main():
    """Точка входа `panel.exe --daemon`."""
    mutex = _acquire()
    if mutex is None:
        return 0                          # сторож уже работает
    state = read_state()
    write_state(pid=os.getpid(), version=storage.APP_VERSION,
                exe=command()[0], started=time.strftime("%Y-%m-%d %H:%M:%S"))
    log("сторож запущен, версия %s" % storage.APP_VERSION)
    try:
        spawn_tray()
    except Exception as e:
        log("значок не запустился: %s" % e)
    keeper =Keeper(SystemEnv(), proxy_removed=bool(state.get("proxy_off")))
    while True:
        try:
            event = keeper.step()
        except Exception as e:
            log("сбой в круге проверки: %s" % e)
            event = ""
        if event == "disabled":
            log("приложение отключено, сторож уходит")
            return 0
        time.sleep(POLL)

# -*- coding: utf-8 -*-
"""Вкладка «Обход DPI»: слежение за доступностью сайтов, автоподбор стратегии,
списки zapret, игровой фильтр, суточная проверка обновления, история подборов.

Правила:
  * опрос окна (`GET /api/dpi/state`) не запускает дочерних процессов:
    всё читается из файлов, реестра и списка процессов (см. test_nospawn);
  * UAC без действия человека не вызывается никогда. Автоматический подбор
    идёт только если панель и так запущена с правами администратора, иначе
    это предложение: уведомление и кнопка в окне;
  * всё, что решает «что делать», вынесено в чистые функции (assess, decide,
    clean_list, parse_pick_message, needs_reinstall ...) - их и проверяют
    тесты, потому что настоящие админские действия автоматически не проверить.
"""

import io
import ipaddress
import json
import os
import re
import threading
import time

import storage
import zapret

HOUR = 3600
DAY = 24 * HOUR

HEALTH_EVERY = 2 * HOUR        # обычный интервал проверки сайтов
RECHECK_AFTER = 15 * 60        # повторная проверка, если что-то не так
BAD_RATIO = 0.7                # открылось меньше доли - подозрение
BAD_STREAK = 2                 # столько плохих проверок подряд - «стратегия сдохла»
ATTEMPT_COOLDOWN = DAY         # автоподбор не чаще раза в сутки, и после неудачи тоже
UPDATE_EVERY = DAY
HISTORY_MAX = 200
TARGETS_LIMIT = 30

STATE_FILE = "dpi-state.json"
HISTORY_FILE = "dpi-history.jsonl"

_io_lock = threading.RLock()
_busy = threading.Lock()


def _path(name):
    return os.path.join(storage.DATA_DIR, name)


# ---------- файл состояния ----------

DEFAULT_SETTINGS = {"auto_pick": False}


def load_state():
    try:
        with io.open(_path(STATE_FILE), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_state(data):
    with _io_lock:
        path = _path(STATE_FILE)
        tmp = path + ".tmp"
        try:
            os.makedirs(storage.DATA_DIR, exist_ok=True)
            with io.open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass


class FileStore:
    def load(self):
        return load_state()

    def save(self, data):
        save_state(data)


def settings_of(state):
    s = dict(DEFAULT_SETTINGS)
    s.update(state.get("settings") or {})
    s["auto_pick"] = bool(s["auto_pick"])
    return s


# ---------- история подборов ----------

def history_add(entry):
    """Дописывает строку и держит файл в пределах HISTORY_MAX строк."""
    with _io_lock:
        path = _path(HISTORY_FILE)
        try:
            os.makedirs(storage.DATA_DIR, exist_ok=True)
            with io.open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            rows = _history_lines(path)
            if len(rows) > HISTORY_MAX:
                tmp = path + ".tmp"
                with io.open(tmp, "w", encoding="utf-8") as f:
                    f.write("\n".join(rows[-HISTORY_MAX:]) + "\n")
                os.replace(tmp, path)
        except OSError:
            pass


def _history_lines(path):
    with io.open(path, encoding="utf-8", errors="replace") as f:
        return [l.rstrip("\n") for l in f if l.strip()]


def history_read(limit=30):
    """Последние записи, свежие первыми. Битые строки пропускаем."""
    try:
        rows = _history_lines(_path(HISTORY_FILE))
    except OSError:
        return []
    out = []
    for row in rows:
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return list(reversed(out))[:limit]


_PICK_OK = re.compile(r"OK: выбрана (.+?) \((\d+) из (\d+) проверок")


def parse_pick_message(msg):
    """Итоговая строка autopick.ps1 -> {ok, name, score, total}.

    «OK: выбрана X (30 из 36 проверок, загрузка ...)» - успех; «ОШИБКА...» или
    что угодно иное - неудача, прежняя стратегия возвращена скриптом.
    """
    m = _PICK_OK.search(msg or "")
    if m:
        return {"ok": True, "name": m.group(1), "score": int(m.group(2)),
                "total": int(m.group(3))}
    return {"ok": False, "name": "", "score": None, "total": None}


def make_entry(now, previous, result, msg, source):
    """Запись истории. На неудаче стоит прежняя стратегия: её и пишем."""
    stands = result["name"] if result["ok"] else previous
    return {"t": int(now), "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
            "strategy": stands or "", "previous": previous or "", "ok": result["ok"],
            "score": result["score"], "total": result["total"], "source": source,
            "message": (msg or "")[:200]}


def record_pick(previous, ok, msg, source="manual", now=None):
    """Зовёт zapret.autopick по окончании. Пишет историю, снимает «предложение»
    при успехе и ставит паузу автоподбору."""
    now = now or time.time()
    result = parse_pick_message(msg) if ok else {"ok": False, "name": "",
                                                  "score": None, "total": None}
    history_add(make_entry(now, previous, result, msg, source))
    with _io_lock:
        st = load_state()
        st["last_attempt"] = int(now)
        if result["ok"]:
            st.pop("pending", None)
            health = st.setdefault("health", {})
            health["streak"] = 0
            health["next_at"] = int(now) + RECHECK_AFTER
        save_state(st)


def record_install(previous, strategy, ok, msg, now=None):
    """Ручная установка службы (кнопка «Установить службу»)."""
    if not ok or not strategy:
        return
    now = now or time.time()
    name = strategy[:-4] if strategy.lower().endswith(".bat") else strategy
    result = {"ok": True, "name": name, "score": None, "total": None}
    history_add(make_entry(now, previous, result, msg, "install"))


# ---------- решения (чистые функции) ----------

def assess(streak, ok, total):
    """(статус, серия плохих проверок).

    good - открывается достаточно; suspect - плохо, но это первый раз;
    degraded - плохо BAD_STREAK проверок подряд; offline - не открылось ничего:
    скорее всего нет интернета, не вина стратегии, серию не трогаем;
    skip - проверять нечего.
    """
    if total <= 0:
        return "skip", streak
    if ok <= 0:
        return "offline", streak
    if ok / float(total) >= BAD_RATIO:
        return "good", 0
    streak += 1
    return ("degraded" if streak >= BAD_STREAK else "suspect"), streak


def next_delay(status):
    return RECHECK_AFTER if status == "suspect" else HEALTH_EVERY


def decide(status, auto_pick, is_admin, last_attempt, now):
    """none / suggest / auto.

    Автоподбор - только если включён переключатель, процесс уже с правами
    администратора (иначе пришлось бы вызвать UAC без человека) и с прошлой
    попытки прошло ATTEMPT_COOLDOWN. Иначе остаётся предложение.
    """
    if status != "degraded":
        return "none"
    if auto_pick and is_admin and now - (last_attempt or 0) >= ATTEMPT_COOLDOWN:
        return "auto"
    return "suggest"


def suggestion_text(auto_pick, is_admin):
    base = "Сайты из списка проверки перестали открываться - похоже, провайдер поменял блокировку."
    if auto_pick and not is_admin:
        return base + (" Автоподбор включён, но панель запущена без прав администратора,"
                       " поэтому нужна ваша кнопка «Подобрать стратегию».")
    return base + " Нажмите «Подобрать стратегию»: понадобится подтверждение администратора."


def needs_reinstall(mode, applied):
    """Метка игрового фильтра и живая служба разошлись."""
    return (mode != "off") != bool(applied)


def update_due(checked_at, now):
    return now - (checked_at or 0) >= UPDATE_EVERY


def version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", text or ""))


def is_outdated(installed, latest):
    if not installed or not latest:
        return False
    return version_tuple(latest) > version_tuple(installed)


# ---------- проверка доступности ----------

def probe(folder, opener=None, targets=None):
    """(открылось, всего) по адресам из utils/targets.txt, напрямую, без прокси.

    Любой HTTP-ответ, даже 403, - сайт достижим: DPI режет само соединение
    (обрыв, таймаут). Голые сокеты вместо curl: фоновая проверка не должна
    рождать процессы.
    """
    import concurrent.futures
    import urllib.error
    import urllib.request
    if targets is None:
        targets = zapret.probe_targets(folder)[:TARGETS_LIMIT]
    if opener is None:
        # Ответ 3xx уже подтверждает доступность. Не делаем прямой запрос
        # к новому адресу: редирект может вести в закреплённую группу.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def one(item):
        req = urllib.request.Request(item[1], method="HEAD",
                                     headers={"User-Agent": "Mozilla/5.0"})
        try:
            opener.open(req, timeout=5).close()
            return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            return False

    if not targets:
        return 0, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(one, targets))
    return sum(1 for r in results if r), len(results)


# ---------- один шаг фонового наблюдения ----------

def tick(env, store, now):
    """Раз в несколько минут: суточная проверка обновления и проверка сайтов.

    env: folder(), service_running(), probe(folder), is_admin(), pick(folder),
    latest(), installed(folder), notify(kind, title, text).
    Возвращает список событий (для тестов).
    """
    events = []
    st = store.load()

    upd = st.setdefault("update", {})
    if update_due(upd.get("checked_at"), now):
        upd["checked_at"] = int(now)
        folder = env.folder()
        try:
            latest = env.latest() if folder else ""
        except Exception:
            latest = ""
        upd["latest"] = latest or upd.get("latest", "")
        upd["installed"] = env.installed(folder) if folder else ""
        upd["outdated"] = is_outdated(upd["installed"], upd["latest"])
        if upd["outdated"] and upd.get("notified") != upd["latest"]:
            upd["notified"] = upd["latest"]
            env.notify("dpi-update", "Обновление zapret",
                       "Вышел zapret %s (стоит %s). Откройте вкладку «Обход DPI»."
                       % (upd["latest"], upd["installed"] or "?"))
            events.append("update")
        store.save(st)

    health = st.setdefault("health", {})
    if now < health.get("next_at", 0):
        return events
    folder = env.folder()
    if not folder or not env.service_running():
        health.update({"status": "no-service", "checked_at": int(now), "ok": 0,
                       "total": 0, "streak": 0, "next_at": int(now) + HEALTH_EVERY})
        st.pop("pending", None)
        store.save(st)
        return events

    ok, total = env.probe(folder)
    status, streak = assess(health.get("streak", 0), ok, total)
    health.update({"status": status, "checked_at": int(now), "ok": ok, "total": total,
                   "streak": streak, "next_at": int(now) + next_delay(status)})
    settings = settings_of(st)
    admin = env.is_admin()
    action = decide(status, settings["auto_pick"], admin, st.get("last_attempt"), now)

    if status == "good":
        st.pop("pending", None)
    if action in ("suggest", "auto"):
        pending = st.setdefault("pending", {"since": int(now)})
        pending["text"] = suggestion_text(settings["auto_pick"], admin)
        if action == "suggest" and not pending.get("notified"):
            pending["notified"] = True
            env.notify("dpi-degraded", "Обход DPI",
                       "Сайты перестали открываться. Откройте вкладку «Обход DPI» "
                       "и нажмите «Подобрать стратегию».")
            events.append("suggest")
    if action == "auto":
        st["last_attempt"] = int(now)          # пауза ставится до подбора
        store.save(st)
        events.append("auto")
        env.notify("dpi-auto", "Обход DPI", "Подбираю другую стратегию (автоматически).")
        env.pick(folder)                       # итог и откат запишет record_pick
        return events
    store.save(st)
    return events


class Env:
    """Настоящее окружение для tick. Дочерних процессов не запускает,
    кроме суточного zapret.latest() (curl) и самого подбора."""

    def folder(self):
        return folder_nospawn()

    def service_running(self):
        import procinfo
        return bool(procinfo.processes("winws.exe") or procinfo.processes("winws2.exe"))

    def probe(self, folder):
        return probe(folder)

    def is_admin(self):
        return is_admin()

    def pick(self, folder):
        return zapret.autopick(folder, source="auto")

    def latest(self):
        tag, _, _ = zapret.latest()
        return tag or ""

    def installed(self, folder):
        return zapret.version_of(folder)

    def notify(self, kind, title, text):
        try:
            import system_api
            system_api.deliver(kind, title, text)
        except Exception:
            pass


TICK_EVERY = 5 * 60


def start_background():
    store = FileStore()
    env = Env()

    def loop():
        time.sleep(90)             # дать панели подняться
        while True:
            try:
                with _busy:
                    tick(env, store, time.time())
            except Exception:
                pass
            time.sleep(TICK_EVERY)

    threading.Thread(target=loop, name="dpi-watch", daemon=True).start()


# ---------- без дочерних процессов ----------

def folder_nospawn():
    """Папка zapret: как installed_dir, но без запроса к PowerShell."""
    for folder in (zapret.MANAGED_DIR, zapret.LEGACY_DIR):
        if os.path.isfile(os.path.join(folder, "service.bat")):
            return folder
    return ""


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _service_values():
    """(ImagePath, имя стратегии) из реестра службы; пусто, если службы нет."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\zapret") as key:
            try:
                image = winreg.QueryValueEx(key, "ImagePath")[0]
            except OSError:
                image = ""
            try:
                name = winreg.QueryValueEx(key, "zapret-discord-youtube")[0]
            except OSError:
                name = ""
            return str(image), str(name)
    except Exception:
        return "", ""


# ---------- пользовательские списки ----------

LISTS = {
    "general": {"file": "list-general-user.txt", "title": "Свои домены",
                "hint": "Сайты, которые zapret должен обрабатывать дополнительно. По одному в строке.",
                "placeholder": "# Never leave this file empty\r\ndomain.example.abc\r\n",
                "kind": "domain"},
    "exclude": {"file": "list-exclude-user.txt", "title": "Исключения: домены",
                "hint": "Сайты, которые zapret трогать не должен.",
                "placeholder": "domain.example.abc\r\n", "kind": "domain"},
    "ipset-exclude": {"file": "ipset-exclude-user.txt", "title": "Исключения: IP-адреса",
                      "hint": "Адреса и сети (203.0.113.0/24), которые zapret не трогает.",
                      "placeholder": "203.0.113.113/32\r\n", "kind": "ip"},
}

_PLACEHOLDER_LINES = {"domain.example.abc", "203.0.113.113/32"}
_DOMAIN = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


def _norm_domain(line):
    line = line.strip().lower()
    line = re.sub(r"^[a-z]+://", "", line)
    line = line.split("/", 1)[0].split("?", 1)[0]
    return line


def clean_list(kind, text):
    """Текст из окна -> (текст для файла, ошибки, подставлена ли заглушка).

    Комментарии (#) и пустые строки допустимы; повторы убираются; адреса сайтов
    приводятся к имени узла. Пустой список не записывается: на пустом файле
    winws падает, поэтому вместо него ставится та же заглушка, что у
    ensure_user_lists.
    """
    spec = LISTS[kind]
    lines, errors, seen = [], [], set()
    for number, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            lines.append(line)
            continue
        if spec["kind"] == "ip":
            try:
                item = str(ipaddress.ip_network(line, strict=False))
            except ValueError:
                errors.append("строка %d: «%s» - не адрес и не сеть" % (number, line[:60]))
                continue
        else:
            item = _norm_domain(line)
            if not _DOMAIN.match(item):
                errors.append("строка %d: «%s» - не похоже на имя сайта" % (number, line[:60]))
                continue
        if item in seen:
            continue
        seen.add(item)
        lines.append(item)
    real = [l for l in lines if not l.startswith("#")]
    if errors:
        return "", errors, False
    if not real:
        return spec["placeholder"], [], True
    return "\r\n".join(lines) + "\r\n", [], False


def read_list(folder, kind):
    """(текст для окна, это заглушка?). Заглушку окну показываем пустой."""
    path = os.path.join(folder, "lists", LISTS[kind]["file"])
    try:
        text = io.open(path, encoding="utf-8-sig", errors="replace").read()
    except OSError:
        return "", True
    real = [l.strip() for l in text.splitlines()
            if l.strip() and not l.strip().startswith("#")]
    if not real or all(l in _PLACEHOLDER_LINES for l in real):
        return "", True
    return text.replace("\r\n", "\n"), False


def elevated_copy_body(src, dst):
    """Тело админского скрипта: скопировать подготовленный файл на место."""
    return ("  Copy-Item -LiteralPath %s -Destination %s -Force -ErrorAction Stop\r\n"
            "  'OK: список записан' | Out-File -FilePath $log -Encoding utf8\r\n"
            % (zapret._ps_quote(src), zapret._ps_quote(dst)))


def write_list(folder, kind, text):
    """-> (ok, сообщение, нужен ли перезапуск службы).

    %ProgramData% может быть закрыт на запись обычному пользователю. Тогда один
    раз просим права - но только потому, что человек нажал «Сохранить».
    """
    if kind not in LISTS:
        return False, "Неизвестный список", False
    if not folder or not os.path.isdir(os.path.join(folder, "lists")):
        return False, "Не найдена папка lists у zapret", False
    content, errors, placeholder = clean_list(kind, text)
    if errors:
        return False, "; ".join(errors[:5]), False
    dst = os.path.join(folder, "lists", LISTS[kind]["file"])
    tmp = dst + ".tmp"
    note = " Список пуст - записана заглушка, пустой файл ломает winws." if placeholder else ""
    try:
        with io.open(tmp, "w", encoding="ascii", newline="") as f:
            f.write(content)
        os.replace(tmp, dst)
        return True, "Список сохранён." + note + " Чтобы он заработал, перезапусти службу.", True
    except UnicodeEncodeError:
        return False, "В списке есть не-ASCII символы: русские домены пишите в punycode", False
    except PermissionError:
        pass
    except OSError as e:
        return False, "Не удалось записать: %s" % e, False
    # Нет прав на папку: готовим файл у себя и копируем от администратора
    staging = os.path.join(storage.DATA_DIR, "dpi-list-%s.txt" % kind)
    try:
        with io.open(staging, "w", encoding="ascii", newline="") as f:
            f.write(content)
    except OSError as e:
        return False, "Не удалось подготовить файл: %s" % e, False
    ok, msg = zapret._run_elevated(elevated_copy_body(staging, dst), wait=60)
    try:
        os.remove(staging)
    except OSError:
        pass
    if not ok:
        return False, msg, False
    return True, "Список сохранён (с правами администратора)." + note + \
        " Чтобы он заработал, перезапусти службу.", True


# ---------- игровой фильтр ----------

def apply_game_filter(folder, mode, reinstall):
    """Метка режима и (по желанию) переустановка службы одним действием."""
    ok, msg = zapret.set_game_filter(folder, mode)
    if not ok:
        return False, msg
    if not reinstall:
        return True, msg
    return reinstall_service(folder, mode)


def reinstall_service(folder, mode=None):
    """Переустановка службы с текущей стратегией и текущим режимом."""
    image, name = _service_values()
    if not name:
        name = zapret.current_strategy()
    if not name:
        return False, "Служба не установлена или стратегия неизвестна: поставьте её кнопкой"
    ok, msg = zapret.install_service(folder, name + ".bat", mode)
    return ok, msg


# ---------- маршруты ----------

GET_PATHS = ("/api/dpi/state", "/api/dpi/lists")
POST_PATHS = ("/api/dpi/settings", "/api/dpi/lists/save", "/api/dpi/check-now",
              "/api/dpi/gamefilter", "/api/dpi/reinstall")


def state_view(now=None):
    now = now or time.time()
    st = load_state()
    folder = folder_nospawn()
    image, strategy = _service_values()
    mode = zapret.game_filter(folder) if folder else "off"
    applied = "1024-65535" in image
    health = dict(st.get("health") or {})
    upd = dict(st.get("update") or {})
    live_ver = zapret.version_of(folder) if folder else ""
    if live_ver:
        upd["installed"] = live_ver
        upd["outdated"] = is_outdated(live_ver, upd.get("latest"))
    return {
        "settings": settings_of(st),
        "admin": is_admin(),
        "folder": folder,
        "service": bool(image),
        "strategy": strategy,
        "health": {k: health.get(k) for k in ("status", "checked_at", "ok", "total", "streak")},
        "pending": st.get("pending"),
        "update": {k: upd.get(k)
                   for k in ("checked_at", "latest", "installed", "outdated")},
        "game": {"mode": mode, "applied": applied,
                 "needs_reinstall": bool(image) and needs_reinstall(mode, applied)},
        "history": history_read(30),
        "busy": _busy.locked(),
    }


def get(path):
    if path == "/api/dpi/state":
        return 200, state_view()
    if path == "/api/dpi/lists":
        folder = folder_nospawn()
        out = {}
        for kind, spec in LISTS.items():
            text, placeholder = read_list(folder, kind) if folder else ("", True)
            out[kind] = {"title": spec["title"], "hint": spec["hint"], "text": text,
                         "placeholder": placeholder}
        return 200, {"folder": folder, "lists": out}
    return 404, {"error": "Нет такой страницы"}


def post(path, body):
    if path == "/api/dpi/settings":
        with _io_lock:
            st = load_state()
            s = settings_of(st)
            if "auto_pick" in body:
                s["auto_pick"] = bool(body["auto_pick"])
            st["settings"] = s
            save_state(st)
        return 200, {"ok": True, "settings": s}
    if path == "/api/dpi/lists/save":
        ok, msg, restart = write_list(folder_nospawn(), body.get("kind", ""),
                                      body.get("text", ""))
        return (200 if ok else 400), ({"ok": True, "message": msg, "restart": restart}
                                      if ok else {"error": msg})
    if path == "/api/dpi/check-now":
        folder = folder_nospawn()
        if not folder:
            return 400, {"error": "zapret не установлен"}
        with _io_lock:
            st = load_state()
            health = st.setdefault("health", {})
            health["next_at"] = 0
            save_state(st)
        env = Env()
        if not env.service_running():
            return 400, {"error": "Служба zapret не запущена - проверять нечего"}
        ok, total = env.probe(folder)
        with _io_lock:
            st = load_state()
            health = st.setdefault("health", {})
            status, streak = assess(health.get("streak", 0), ok, total)
            health.update({"status": status, "checked_at": int(time.time()), "ok": ok,
                           "total": total, "streak": streak,
                           "next_at": int(time.time()) + next_delay(status)})
            if status == "good":
                st.pop("pending", None)
            save_state(st)
        return 200, {"ok": True, "message": "Открылось %d из %d адресов" % (ok, total),
                     "status": status}
    if path in ("/api/dpi/gamefilter", "/api/dpi/reinstall"):
        folder = folder_nospawn()
        if not folder:
            return 400, {"error": "zapret не установлен"}
        if not _busy.acquire(blocking=False):
            return 409, {"error": "Другая операция с zapret ещё идёт"}
        try:
            if path == "/api/dpi/gamefilter":
                ok, msg = apply_game_filter(folder, body.get("mode", "off"),
                                            bool(body.get("reinstall", True)))
            else:
                ok, msg = reinstall_service(folder)
        finally:
            _busy.release()
        return (200 if ok else 400), ({"ok": True, "message": msg} if ok else {"error": msg})
    return 404, {"error": "Нет такого метода"}

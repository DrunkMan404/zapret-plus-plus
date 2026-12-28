# -*- coding: utf-8 -*-
"""Обновление из публичных релизов GitHub без ключей доступа."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time

import progress
import storage

REPO = "DrunkMan404/zapret-plus-plus"
API = "https://api.github.com/repos/%s/releases/latest" % REPO
CURL = os.path.join(os.environ.get("SystemRoot", "C:/Windows"), "System32", "curl.exe")
CHECK_EVERY = 6 * 3600
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Так называются файлы в релизах. Если exe назван иначе, обновление
# кладётся на его же место под его же именем.
RELEASE_NAME = re.compile(r"^ZapretPlusPlus-[0-9][0-9.]*-(full|lite)\.exe$", re.I)

_lock = threading.Lock()
_run_lock = threading.Lock()        # в сеть одновременно ходит одна проверка
_state ={"checked": 0.0, "checking": False, "info": {}, "asset": None}


# ---------- сеть ----------

def _routes():
    """Сначала напрямую, потом через туннель - если он включён.

    Напрямую первым: на свежей машине туннеля ещё нет, а GitHub у
    большинства провайдеров открыт. Туннель - запасной путь.
    """
    routes = [None]
    try:
        data = storage.load()
        if not data.get("disabled"):
            routes.append("http://127.0.0.1:%d" % data["http_port"])
    except Exception:
        pass
    return routes


def _curl(url, out_file=None, accept="application/vnd.github+json",
          timeout=60, proxy=None):
    """Публичный запрос без пользовательских настроек curl."""
    args = [CURL, "-q", "-s", "-L", "--max-time", str(timeout),
            "-H", "Accept: " + accept,
            "-H", "X-GitHub-Api-Version: 2022-11-28",
            "-A", "ZapretPlusPlus/" + storage.APP_VERSION,
            "-w", "\n%{http_code}"]
    args += ["-x", proxy] if proxy else ["--noproxy", "*"]
    if out_file:
        args += ["-o", out_file]
    args.append(url)
    try:
        r = subprocess.run(args, capture_output=True, text=True,
                           timeout=timeout + 30, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
    except Exception as e:
        return "ошибка: %s" % e, ""
    body, _, code = (r.stdout or "").rpartition("\n")
    return body, code.strip()


# ---------- проверка ----------

def _numbers(text):
    parts = [int(x) for x in re.split(r"[^0-9]+", text or "") if x]
    return tuple(parts) or (0,)


def flavor():
    """full - если ядро и zapret вшиты в сборку, иначе lite."""
    if os.path.isfile(os.path.join(storage.RES_DIR, "payload", "xray-core.zip")):
        return "full"
    return "lite"


def _pick(assets):
    """Файл той же сборки, что запущена: full меняем на full, lite на lite."""
    exes = [a for a in assets if a.get("name", "").lower().endswith(".exe")]
    want = "-%s.exe" % flavor()
    for a in exes:
        if a["name"].lower().endswith(want):
            return a
    return exes[0] if len(exes) == 1 else None


SUMS_NAME = re.compile(r"^sha256sums(\.txt)?$", re.I)


def _pick_sums(assets):
    """Файл с суммами в релизе (SHA256SUMS), если есть. Старые релизы его не имеют."""
    for a in assets:
        if SUMS_NAME.match(a.get("name", "")):
            return a
    return None


def parse_sums(text):
    """Текст формата sha256sum ("<64 hex>  <имя>") -> {имя: сумма}. Мусор пропускаем."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[os.path.basename(m.group(2).replace("\\", "/"))] = m.group(1).lower()
    return out


def _api_url():
    """Последний релиз - или конкретный тег, если задан ZAPRETPP_UPDATE_TAG.

    Тег нужен для проверок: весь путь обновления прогоняется на временном
    предрелизе, не трогая настоящий «последний» релиз.
    """
    tag = os.environ.get("ZAPRETPP_UPDATE_TAG", "").strip()
    if tag:
        return "https://api.github.com/repos/%s/releases/tags/%s" % (REPO, tag)
    return API


def _check():
    info = {
        "current": storage.APP_VERSION,
        "failed_update": last_failure(),
        "latest": "",
        "available": False,
        "can_apply": bool(getattr(sys, "frozen", False)),
        "flavor": flavor(),
        "error": "",
    }
    body, code = "", ""
    for route in _routes():
        body, code = _curl(_api_url(), timeout=30, proxy=route)
        if code in ("200", "401", "403", "404"):
            break                         # ответ окончательный, дальше не пробуем
    if code == "404":
        info["error"] = "Релиз не найден на GitHub"
        return info, None
    if code in ("401", "403"):
        if "rate limit" in body.lower():
            info["error"] = "GitHub временно ограничил запросы, проверю позже"
        else:
            info["error"] = "GitHub отклонил запрос обновления"
        return info, None
    if code != "200":
        info["error"] = "GitHub не ответил" + (" (код %s)" % code if code else "")
        return info, None

    try:
        rel = json.loads(body)
    except ValueError:
        info["error"] = "GitHub прислал непонятный ответ"
        return info, None
    tag = rel.get("tag_name", "")
    asset = _pick(rel.get("assets") or [])
    info.update({
        "latest": tag.lstrip("vV"),
        "tag": tag,
        "page": rel.get("html_url", ""),
        "notes": (rel.get("body") or "")[:3000],
    })
    newer = _numbers(info["latest"]) > _numbers(storage.APP_VERSION)
    if newer and not asset:
        info["error"] = "в релизе %s нет файла сборки %s" % (tag, flavor())
    if asset:
        info["asset"] = asset.get("name", "")
        info["size"] = asset.get("size", 0)
    info["available"] = bool(newer and asset)
    sums = _pick_sums(rel.get("assets") or [])
    info["checksums"] = "file" if sums else ("digest" if asset and asset.get("digest") else "none")
    if asset is not None:
        asset = dict(asset, _sums=sums)       # нужен apply(); в info не попадает
    return info, asset


def check(force=False):
    """Что с обновлением. Сеть дёргаем не чаще раза в шесть часов.

    Без force, пока идёт проверка, отдаём что есть - окну хватит «проверяю».
    С force (кнопки «Проверить» и «Обновить») ждём идущую проверку, а не
    возвращаем пустоту: раньше нажатие сразу после запуска панели, пока
    шла фоновая проверка, получало пустой ответ, и «Обновить» отвечало
    «обновлений нет» при доступной новой версии.
    """
    with _lock:
        fresh = time.time() - _state["checked"] < CHECK_EVERY
        if not force and (_state["checking"] or (fresh and _state["info"])):
            return dict(_state["info"])
    with _run_lock:
        with _lock:
            # Пока ждали очереди, проверку мог закончить другой поток
            just_done = time.time() - _state["checked"] < 10 and _state["info"]
            if just_done or (not force and fresh and _state["info"]):
                return dict(_state["info"])
            _state["checking"] = True
        try:
            info, asset = _check()
        except Exception as e:
            info, asset = {"current": storage.APP_VERSION, "available": False,
                           "error": "проверка сорвалась: %s" % e}, None
        with _lock:
            _state.update({"checked": time.time(), "checking": False,
                           "info": info, "asset": asset})
    return dict(info)


def cached():
    with _lock:
        info = dict(_state["info"])
        info["checking"] = _state["checking"]
    if not info.get("current"):
        info["current"] = storage.APP_VERSION
    return info


def start_check():
    threading.Thread(target=check, daemon=True).start()


# ---------- установка ----------

def _sha256(path):
    h = hashlib.sha256()
    with io.open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(asset, part, title):
    url = asset["browser_download_url"]
    size = int(asset.get("size") or 0)
    last = "нет сети"
    for route in _routes():
        try:
            if os.path.isfile(part):
                os.remove(part)
        except OSError:
            pass
        _, code = progress.download_with_progress(
            part, size, title,
            lambda: _curl(url, out_file=part, accept="application/octet-stream",
                          timeout=900, proxy=route))
        got = os.path.getsize(part) if os.path.isfile(part) else 0
        if code == "200" and got == size:
            return True, ""
        last = "код %s, пришло %d из %d байт" % (code or "нет", got, size)
    return False, last


def _fetch_sums(sums_asset):
    """Скачивает файл сумм из релиза -> ({имя: сумма}, ошибка)."""
    url = sums_asset["browser_download_url"]
    for route in _routes():
        body, code = _curl(url, accept="application/octet-stream", timeout=60,
                           proxy=route)
        if code == "200":
            return parse_sums(body), ""
    return {}, "файл сумм %s не скачался" % sums_asset.get("name", "")


def _verify(path, asset, sums=None):
    """Пустая строка - файл годится. Источников суммы два: digest из API GitHub
    и отдельный файл SHA256SUMS в релизе; какие есть, все должны сойтись.
    Релиз без файла сумм проверяется одним digest, как раньше."""
    with io.open(path, "rb") as f:
        if f.read(2) != b"MZ":
            return "скачанный файл - не программа"
    actual = _sha256(path)
    digest = (asset.get("digest") or "").lower()
    if digest.startswith("sha256:") and actual != digest[7:]:
        return "контрольная сумма не совпала - файл повреждён в дороге"
    if sums is not None:
        want = sums.get(asset.get("name", ""))
        if not want:
            return "в файле сумм релиза нет строки для %s" % asset.get("name", "")
        if actual != want:
            return "контрольная сумма из файла SHA256SUMS не совпала - файл не тот, что в релизе"
    return ""


def _clean_env():
    """Окружение для нового exe.

    Собранная PyInstaller программа, запущенная из другой такой же,
    иначе решит, что она её вложенный процесс, и полезет в чужую
    распакованную папку. PYINSTALLER_RESET_ENVIRONMENT - штатный способ
    сказать «ты самостоятельная программа».
    """
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("_PYI") and k.upper() != "_MEIPASS2"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def apply():
    """Качает новую версию, ставит её на место текущей и запускает.

    Работающий exe нельзя ни удалить, ни перезаписать, но можно
    переименовать - Windows это разрешает. Если файл назван как в
    релизе (ZapretPlusPlus-1.2.3-full.exe), новая версия ложится рядом
    под своим именем, а старую удаляет уже она. Иначе текущий exe
    отодвигается в .old, а новый встаёт под его имя - ярлыки и привычный
    двойной щелчок продолжают работать.

    Старую панель гасит новая: при запуске она видит на порту панель
    другой версии и занимает её место.
    """
    if not getattr(sys, "frozen", False):
        return False, "Панель запущена из исходников - обновляй её через git pull"
    info = check(force=True)
    with _lock:
        asset = _state["asset"]
    if not info.get("available") or not asset:
        return False, info.get("error") or ("Обновлений нет: стоит последняя версия %s"
                                            % storage.APP_VERSION)

    exe = storage.EXE_PATH
    folder = os.path.dirname(exe)
    part = os.path.join(folder, asset["name"] + ".part")
    try:
        io.open(part, "wb").close()
    except OSError:
        return False, "В папку %s нельзя писать - перенеси exe туда, где можно" % folder

    try:
        ok, why = _download(asset, part, "Скачиваю Zapret++ " + info["latest"])
    finally:
        progress.finish()
    if not ok:
        _remove(part)
        return False, "Обновление не скачалось: " + why
    sums = None
    if asset.get("_sums"):
        sums, why = _fetch_sums(asset["_sums"])
        if not sums:
            _remove(part)
            return False, "Обновление не поставлено: " + (why or "файл сумм пуст")
    bad = _verify(part, asset, sums)
    if bad:
        _remove(part)
        return False, "Обновление не поставлено: " + bad

    if RELEASE_NAME.match(os.path.basename(exe)):
        target = os.path.join(folder, asset["name"])
    else:
        target = exe
    old = exe
    try:
        if os.path.normcase(target) == os.path.normcase(exe):
            old = exe + ".old"
            _remove(old)
            os.replace(exe, old)
            try:
                os.replace(part, target)
            except OSError:
                os.replace(old, exe)          # вернуть как было
                raise
        else:
            _remove(target)                   # вдруг уже скачан руками
            os.replace(part, target)
    except OSError as e:
        _remove(part)
        return False, "Не удалось поставить новый файл: %s" % e

    env = _clean_env()
    env["ZAPRETPP_AFTER_UPDATE"] = old
    pending = {"target": target, "old": old, "exe": exe, "version": info["latest"],
               "from_version": storage.APP_VERSION, "old_pid": os.getpid(),
               "port": int(os.environ.get("XRAY_APP_PORT") or 8765),
               "timeout": GUARD_TIMEOUT, "started": time.time()}
    try:
        proc = subprocess.Popen([target], cwd=folder, env=env, close_fds=True,
                                creationflags=DETACHED)
    except OSError as e:
        rollback(pending, "новая версия не запустилась: %s" % e, relaunch=False)
        return False, "Новая версия не запустилась (%s), оставлена прежняя" % e
    pending["new_pid"] = proc.pid
    # Присматривает прежняя версия: если новая не отзовётся, она вернёт всё назад
    if not _start_guard(pending, old if os.path.isfile(old) else exe, folder):
        log_event("сторож отката не запустился, обновление идёт без отката")
    return True, "Скачана версия %s, перезапускаюсь" % info["latest"]


# ---------- откат неудачного обновления ----------
# Новая версия, если она не запустилась, не может сама себя откатить. Поэтому
# перед запуском новой панель выпускает «стража» - тот же прежний exe с флагом
# --update-guard. Страж ждёт, пока на нашем порту не ответит новая версия; не
# дождался за GUARD_TIMEOUT или новый процесс умер - убивает новую, возвращает
# прежний файл на место, запускает его и пишет причину в update-failed.json.
GUARD_FLAG = "--update-guard"
GUARD_TIMEOUT = int(os.environ.get("ZAPRETPP_UPDATE_TIMEOUT") or 120)
GUARD_POLL = 1.0                      # как часто страж спрашивает порт, с
DEAD_RECHECK = 2.0                    # повторная проверка перед откатом по смерти процесса
ROLLBACK_PAUSE = 1.0                  # пауза после убийства процессов, пока Windows отпустит файлы
GUARD_GRACE = 8                       # первые секунды смерть процесса не считаем
DETACHED = 0x00000008 | 0x00000200    # DETACHED_PROCESS | NEW_PROCESS_GROUP
PENDING = os.path.join(storage.DATA_DIR, "update-pending.json")
FAILED = os.path.join(storage.DATA_DIR, "update-failed.json")
GUARD_LOG = os.path.join(storage.DATA_DIR, "update.log")


def log_event(text):
    try:
        with io.open(GUARD_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass


def _write_json(path, data):
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path):
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _start_guard(pending, guard_exe, folder):
    try:
        _write_json(PENDING, pending)
        subprocess.Popen([guard_exe, GUARD_FLAG, PENDING], cwd=folder, env=_clean_env(),
                         close_fds=True, creationflags=DETACHED)
        return True
    except OSError:
        return False


def _pid_alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))      # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259           # STILL_ACTIVE
    except Exception:
        return False


def _kill(pid):
    if not pid or int(pid) == os.getpid():
        return
    try:
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(int(pid))], capture_output=True,
                       timeout=20, creationflags=NO_WINDOW)
    except Exception:
        pass


def _retry(func, tries=40):
    for _ in range(tries):
        try:
            func()
            return True
        except OSError:
            time.sleep(0.25)
    return False


def _remove_retry(path):
    if os.path.isfile(path):
        _retry(lambda: os.remove(path))


def rollback(pending, reason, relaunch=True):
    """Возвращает прежнюю версию на место. -> вернулась ли.

    Работает и из стража, и прямо из apply(), если новый файл не запустился.
    Каждый шаг терпит сбой предыдущего: лучше вернуть частично, чем остановиться.
    """
    target, old, exe = pending["target"], pending["old"], pending["exe"]
    _kill(pending.get("new_pid"))
    if relaunch:
        _kill(pending.get("old_pid"))     # прежняя панель ещё жива - заменим свежей
    time.sleep(ROLLBACK_PAUSE)
    if os.path.normcase(target) == os.path.normcase(exe):
        # новая стоит под именем exe, прежняя лежит в .old
        if os.path.isfile(old):
            _remove_retry(exe)
            restored = _retry(lambda: os.replace(old, exe))
        else:
            restored = os.path.isfile(exe)
    else:
        # новая лежит рядом под своим именем, прежняя на месте
        _remove_retry(target)
        restored = os.path.isfile(exe)
    log_event("откат %s -> %s: %s; причина: %s" % (
        pending.get("version"), pending.get("from_version"),
        "прежний файл на месте" if restored else "ПРЕЖНИЙ ФАЙЛ НЕ ВЕРНУЛСЯ", reason))
    shown_reason = reason
    if restored:
        shown_reason = ("Данная версия приложения (%s) пока не запустилась — выполнен откат "
                        "на прежнюю рабочую версию. Причина: %s"
                        % (pending.get("version") or "?", reason))
    try:
        _write_json(FAILED, {"version": pending.get("version", ""),
                             "from_version": pending.get("from_version", ""),
                             "reason": shown_reason, "restored": restored,
                             "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    except OSError:
        pass
    _remove(PENDING)
    if restored and relaunch:
        env = _clean_env()
        env["XRAY_APP_NO_BROWSER"] = "1"          # вкладка у человека уже открыта
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env, close_fds=True,
                             creationflags=DETACHED)
        except OSError as e:
            log_event("прежняя версия не запустилась после отката: %s" % e)
    return restored


def _answers(port, version):
    """Отвечает ли на порту панель нужной версии."""
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=3) as r:
            return json.loads(r.read().decode("utf-8")).get("version") == version
    except Exception:
        return False


def guard_main(argv):
    """Точка входа стража: panel.exe --update-guard <файл с описанием>."""
    pending = _read_json(argv[0]) if argv else {}
    if not pending.get("target"):
        return 2
    port = int(pending.get("port") or 8765)
    limit = float(pending.get("timeout") or 120)
    deadline = float(pending.get("started") or time.time()) + limit
    log_event("страж: жду версию %s до %s" % (
        pending.get("version"), time.strftime("%H:%M:%S", time.localtime(deadline))))
    begun = time.time()
    while True:
        if _answers(port, pending.get("version")):
            _remove(PENDING)
            _remove(FAILED)                   # прошлая неудача уже не актуальна
            log_event("страж: версия %s отозвалась, откат не нужен" % pending.get("version"))
            return 0
        if time.time() > deadline:
            rollback(pending, "новая версия не отозвалась за %d с" % limit)
            return 1
        if (time.time() - begun > GUARD_GRACE and pending.get("new_pid")
                and not _pid_alive(pending["new_pid"])):
            # Порт мог занять другой процесс, поэтому смерть засчитываем,
            # только если версии на порту нет и после короткой паузы
            time.sleep(DEAD_RECHECK)
            if not _answers(port, pending.get("version")):
                rollback(pending, "новая версия запустилась и закрылась, не ответив")
                return 1
        time.sleep(GUARD_POLL)


def last_failure():
    """Что записал откат: {version, reason, at, restored} или {}."""
    return _read_json(FAILED)


def dismiss_failure():
    return _remove(FAILED)


def _remove(path):
    try:
        if path and os.path.isfile(path):
            os.remove(path)
            return True
    except OSError:
        pass
    return False


def after_start(log):
    """Уборка после обновления. Вызывается новой панелью при запуске.

    Старый exe освобождается не сразу: его процесс гасится, когда новая
    панель уже поднялась. Поэтому пробуем удалить в фоне, с повторами.
    """
    if not getattr(sys, "frozen", False):
        return
    old = os.environ.pop("ZAPRETPP_AFTER_UPDATE", "")
    exe = storage.EXE_PATH
    leftovers = [exe + ".old"]
    folder = os.path.dirname(exe)
    try:
        leftovers += [os.path.join(folder, n) for n in os.listdir(folder)
                      if RELEASE_NAME.match(n[:-5]) and n.lower().endswith(".exe.part")]
    except OSError:
        pass
    if old and os.path.normcase(old) != os.path.normcase(exe):
        leftovers.append(old)
    if old:
        log("обновление до %s поставлено, убираю прежний файл" % storage.APP_VERSION)

    def work():
        pending = [p for p in leftovers if os.path.isfile(p)]
        for _ in range(60):
            pending = [p for p in pending if not _remove(p) and os.path.isfile(p)]
            if not pending:
                break
            time.sleep(1)
        if old:
            for p in pending:
                log("прежний файл не удалился, удали сам: " + p)
            # Ярлык в «Пуске» переводим на новый файл, только если он вёл
            # на заменённый. Ярлык один на пользователя, а копий exe может
            # быть несколько: раньше любое обновление забирало ярлык себе,
            # и проверочный запуск из временной папки однажды увёл его туда.
            try:
                import install
                now = install.shortcut_target_now()
                if now and os.path.normcase(now) == os.path.normcase(old):
                    install.make_shortcut()
            except Exception:
                pass

    threading.Thread(target=work, daemon=True).start()

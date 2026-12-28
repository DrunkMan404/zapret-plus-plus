# -*- coding: utf-8 -*-
"""Первичная настройка: автозапуск, системный прокси, переменные.

Задачу в планировщике из-под обычного пользователя не увидеть - schtasks
отвечает «отказано в доступе» с тем же кодом, что и «нет такой задачи»,
а сообщения переведены. Поэтому проверяем не саму задачу, а её результат:
работает ли xray от SYSTEM, откуда он запущен и кто держит порты.
"""

import io
import os
import re
import shutil
import subprocess
import time

import checks
import keeper
import procinfo
import progress
import regtools
import shell
import storage

XRAY_DIR = storage.XRAY_DIR
PROXY_SCRIPT = os.path.join(XRAY_DIR, "set-proxy.ps1")
# Автозапуск: задача планировщика от пользователя с перезапуском при сбое
# (прав не нужно) запускает сторожа ядра (keeper.py); запасной путь - раздел
# Run реестра. Задачу «xray» от SYSTEM, оставшуюся с прежних версий, снимает
# «Забрать управление».
TASK_CORE = "ZapretPlusPlus-core"
TASK_MARK = os.path.join(XRAY_DIR, "core-task.txt")
RUN_NAME = "ZapretPlusPlus-xray"
OLD_VBS = os.path.join(XRAY_DIR, "run-hidden.vbs")   # прежний способ, файл только убираем
CRLF = chr(13) + chr(10)
CURL = os.path.join(os.environ.get("SystemRoot", "C:/Windows"),
                    "System32", "curl.exe")
TASK = "xray"
ENV_VARS = {
    "HTTP_PROXY": "http://127.0.0.1:%d",
    "HTTPS_PROXY": "http://127.0.0.1:%d",
}
NO_PROXY = "localhost,127.0.0.1,::1,.local"


# Короткий кэш для того, что дорого читать, а меняется редко: окно спрашивает
# состояние каждые 20 секунд, и каждый запрос не должен ничего запускать.
_cache = {}


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    _cache[key] = (time.time(), value)
    return value


def invalidate():
    """Сбросить кэш: вызывают после любого действия, которое что-то меняет."""
    _cache.clear()


def _ps(command, timeout=40):
    # PS_UTF8: без него русский текст ответа приходил мусором (см. shell.py)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", shell.PS_UTF8 + command],
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return "ошибка: %s" % e


def _write(path, text, encoding="utf-8"):
    with io.open(path, "w", encoding=encoding, errors="replace", newline="") as f:
        f.write(text)


def _declined(out):
    """Отказ в UAC. Русская Windows пишет «Операция была отменена
    пользователем» - ни «отклон», ни «denied» там нет, и отказ раньше
    принимался за успех."""
    low = out.lower()
    return any(w in low for w in ("отклон", "отмен", "denied", "cancel"))


def _legacy_cores():
    """Точные пути к xray.exe, откуда ядро запускали прежние версии.

    Нужны, чтобы отличить старое ядро от постороннего: xray.exe бывает
    и у Happ, и у v2rayN, и такое ядро нас не касается - гасить его нельзя.
    Именно пути к файлу, а не папки целиком: exe панели часто лежит в
    «Загрузках», и правило «всё из папки exe» задело бы v2rayN,
    распакованный в соседнюю подпапку.
    """
    here = os.path.dirname(storage.EXE_PATH)
    dirs = [r"C:\Panel", r"C:\xray", here]
    if os.path.basename(here).lower() == "app":
        dirs.append(os.path.dirname(here))       # раскладка C:\xray\app\panel.exe
    ours = os.path.join(XRAY_DIR, "xray.exe").lower()
    out = []
    for d in dirs:
        path = os.path.normpath(os.path.join(d, "xray.exe"))
        if path.lower() != ours and path not in out:
            out.append(path)
    return out


def xray_as_system():
    """Работает ли наше основное ядро в нулевой сессии - то есть поднятое задачей.

    Только наше: ядро «Звонков через туннель» тоже живёт от SYSTEM, и без
    этой оговорки панель решала бы, что основное ядро уже в автозагрузке,
    и не ставила бы его туда.
    """
    ours = os.path.join(XRAY_DIR, "xray.exe").lower()
    return any(session == 0 and (not path or path.lower() == ours)
               for _, session, path in xray_procs())


# ---------- управление ядром ----------

def xray_procs():
    """[(pid, session, path)] по всем xray.exe в системе.

    Список и путь берём у procinfo: прав это не требует (процесс из нулевой
    сессии WMI обычному пользователю не отдавала) и не запускает PowerShell,
    а окно спрашивает об этом каждые 20 секунд. Если путь прочитать не
    вышло, он остаётся пустым: решать, наш это процесс или чужой, должен
    вызывающий.
    """
    return [(pid, session, procinfo.image_path(pid))
            for pid, session in procinfo.processes("xray.exe")]


def port_owner():
    """(pid, путь) процесса, который слушает главный HTTP-порт, или (0, "")."""
    port = storage.load()["http_port"]
    pid = procinfo.listening_pids([port]).get(port, 0)
    return pid, (procinfo.image_path(pid) if pid else "")


def core_holds_port():
    """Слушает ли порт именно наше ядро - а не старое с тем же конфигом."""
    pid, path = port_owner()
    return bool(pid) and path.lower() == os.path.join(XRAY_DIR, "xray.exe").lower()


def our_xray_procs():
    """Только те, что заведомо подняты из нашей папки."""
    exe = os.path.join(XRAY_DIR, "xray.exe").lower()
    return [(p, s, path) for p, s, path in xray_procs() if path.lower() == exe]


def stop_xray():
    """Гасит наше ядро. Возвращает (сколько погашено, нужны ли права).

    Процесс в нулевой сессии обычным пользователем не убить - для него
    возвращаем «нужны права». Если его путь не прочитался даже через
    procinfo, нулевую сессию всё равно считаем нашей. Ошибиться в эту
    сторону безопасно: получим лишний запрос UAC. Ошибка в другую сторону
    дороже - панель решила бы, что гасить нечего, подняла второе ядро, оно
    не заняло бы порты и умерло, а старое осталось бы со старым конфигом.
    """
    exe = os.path.join(XRAY_DIR, "xray.exe").lower()
    killed = 0
    need_admin = False
    for pid, session, path in xray_procs():
        low = path.lower()
        if low and low != exe:
            continue                      # чужое ядро, не трогаем
        if session == 0:
            need_admin = True             # своё, но из-под SYSTEM
            continue
        if not low:
            continue                      # путь неизвестен и сессия не нулевая
        try:
            subprocess.run(["taskkill", "/f", "/pid", str(pid)],
                           capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            killed += 1
        except Exception:
            pass
    return killed, need_admin


def start_xray():
    """Поднимает ядро в сессии пользователя, без окна и без прав.

    Запускаем xray напрямую, без обёртки cmd. Через `cmd /c run.cmd` на
    экране появлялось чёрное окно консоли, которое само не закрывалось:
    DETACHED_PROCESS означает «без родительской консоли», и cmd заводил
    себе собственную - видимую. CREATE_NO_WINDOW рядом с ним не спасал,
    флаги противоречат друг другу. Без обёртки заводить нечего.

    XRAY_LOCATION_ASSET задаём сами: без него ядро ищет geoip.dat рядом
    с рабочим каталогом, а он у запущенного из панели процесса чужой.
    """
    exe = os.path.join(XRAY_DIR, "xray.exe")
    cfg = os.path.join(XRAY_DIR, "config.json")
    if not os.path.isfile(exe):
        return False, "xray.exe не найден"
    if not os.path.isfile(cfg):
        return False, "config.json не собран"

    env = dict(os.environ)
    env["XRAY_LOCATION_ASSET"] = XRAY_DIR

    info = None
    if os.name == "nt":
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0            # SW_HIDE
    try:
        subprocess.Popen(
            [exe, "-config", cfg],
            cwd=XRAY_DIR, env=env, startupinfo=info,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return False, str(e)
    return True, "ядро запущено"


def _wait_port(seconds=5.0):
    """Ждёт, пока ядро сядет на порт. True - если село именно наше."""
    import time as _t
    for _ in range(int(seconds / 0.25)):
        _t.sleep(0.25)
        if core_holds_port():
            return True
    return core_holds_port()


def _start_own():
    """Поднимает своё ядро и проверяет, что порт взяло именно оно.

    Раньше успехом считался сам запуск процесса. Но если порты держит
    прежнее ядро, новое не может на них сесть и тихо умирает, а панель
    рапортовала «ядро перезапущено» - при том что работал старый конфиг.
    """
    ok, msg = start_xray()
    if not ok:
        return False, msg
    if _wait_port():
        return True, msg
    pid, path = port_owner()
    if pid:
        return False, ("ядро не смогло занять порт: его держит %s (pid %d)"
                       % (path or "процесс без доступа", pid))
    return False, "ядро запустилось и сразу упало - смотри xray.log"


def restart(force_elevated=False, allow_admin=True):
    """Перезапуск ядра. UAC поднимаем, только если иначе никак.

    allow_admin=False - для фонового сторожа: окна у него нет, спрашивать
    права некому, и ядро от SYSTEM он не трогает.

    Пока идёт перезапуск, сторож ядра не вмешивается (keeper.hold).

    Обычный путь - панель сама гасит свой xray и поднимает заново: прав
    для этого не нужно, и человек не видит ни одного запроса. Права нужны
    единственно тогда, когда ядро поднято задачей от SYSTEM. Раз уж их
    всё равно спрашиваем, заодно переводим ядро на обычный автозапуск:
    после этого «Применить» больше никогда не просит прав.
    """
    keeper.hold(40)
    try:
        return _restart(force_elevated, allow_admin)
    finally:
        keeper.hold(0)


def _restart(force_elevated, allow_admin):
    import time as _t

    killed, need_admin = stop_xray()
    if (need_admin or force_elevated) and not allow_admin:
        return False, "ядро поднято задачей от SYSTEM: перезапустить без прав нельзя"
    if need_admin or force_elevated:
        ok, done = release_system()
        if not ok:
            return False, done
        steps = [done, ensure_autostart()]
        ok, msg = _start_own()
        steps.append(msg)
        steps.append(keeper.ensure_running())
        text = "; ".join(s for s in steps if s)
        if not ok:
            return False, text
        return True, ("ядро больше не запускается задачей от SYSTEM - теперь "
                      "обычным автозапуском, и «Применить» перестанет спрашивать "
                      "права. " + text)

    _t.sleep(0.7)
    ok, msg = _start_own()
    if not ok:
        return False, msg
    return True, "ядро перезапущено" if killed else "ядро запущено"


# ---------- задача от SYSTEM и прежние установки ----------

def task_target():
    """На что указывает задача планировщика xray, или пустая строка.

    Обычному пользователю задачу от SYSTEM обычно не видно вовсе - тогда
    здесь пусто, и решение о задаче принимает админский скрипт.

    schtasks зовём напрямую и берём CSV без заголовка: подписи полей
    переведены, а номер колонки («Task To Run» - девятая) от языка не
    зависит. Раньше искали русское «Выполнить:» в выводе, прочитанном
    не в той кодировке, и не находили никогда.

    Есть ли задача вообще, видно по реестру без запуска процессов, а ответ
    schtasks запоминается на минуту: состояние запрашивает окно, и задача
    у большинства людей давно снята.
    """
    if not regtools.task_registered(TASK):
        return ""
    return cached("task_target", 60, _task_target)


def _task_target():
    import csv
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", TASK, "/fo", "csv", "/v", "/nh"],
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    for row in csv.reader(shell.decode_oem(r.stdout).splitlines()):
        if len(row) > 8:
            value = row[8].strip().strip('"')
            if value and value.lower() not in ("n/a", "нет данных"):
                return value
    return ""


def legacy_status():
    """Что мешает новой установке.

    Мешает только то, что держит наши порты или запущено из прежней
    папки. Ядро из нашей папки, поднятое задачей от SYSTEM, - наше: оно
    читает наш конфиг, и настройки до него доходят. Раньше его путь без
    прав было не прочитать, и панель принимала его за прежнюю установку.
    «Забрать управление» видело, что ядро своё, не трогало его, и плашка
    возвращалась - замкнутый круг. Теперь путь читается, а такое ядро
    переводится на обычный автозапуск при первом же «Применить».
    """
    data = storage.load()
    holders = set(procinfo.listening_pids(
        [data["socks_port"], data["http_port"]]).values())
    ours = os.path.join(XRAY_DIR, "xray.exe").lower()
    olds = [p.lower() for p in _legacy_cores()]

    foreign, system_core, xray_pids = [], False, set()
    for pid, session, path in xray_procs():
        xray_pids.add(pid)
        low = path.lower()
        if low == ours:
            system_core = system_core or session == 0
            continue
        if pid in holders or low in olds:
            foreign.append({"pid": pid, "session": session, "path": path})

    # Порт может держать и не xray - тогда перехват не поможет, и
    # честнее назвать программу, чем предлагать бесполезную кнопку.
    blocker = ""
    pid, path = port_owner()
    if pid and pid not in xray_pids:
        blocker = "%s (pid %d)" % (path or "процесс без доступа", pid)

    target = task_target()
    task_foreign = bool(target) and os.path.normpath(
        os.path.dirname(target)).lower() != XRAY_DIR.lower()

    bits = []
    if foreign:
        where = foreign[0]["path"]
        bits.append("порты держит прежнее ядро" +
                    (" (%s)" % where if where else " без доступа к пути"))
    if task_foreign:
        bits.append("задача автозапуска ведёт на %s" % target)
    if blocker:
        bits.append("порт %d занят программой %s - закрой её"
                    % (data["http_port"], blocker))
    return {
        "found": bool(bits),
        "can_takeover": bool(foreign or task_foreign),
        "cores": foreign,
        "blocker": blocker,
        "system_core": system_core,
        "task_target": target,
        "task_foreign": task_foreign,
        "text": ("Найдена прежняя установка: " + "; ".join(bits) +
                 ". Пока она работает, новые настройки не применяются: "
                 "конфиг собран, но читает его старое ядро.")
                if bits else "Прежних установок не найдено",
    }


def _cleanup_lines():
    """Строки админского скрипта: снять задачу от SYSTEM и лишние ядра.

    Про задачу решаем внутри скрипта: обычный пользователь её не видит,
    schtasks отвечает «отказано» тем же кодом, что и «нет такой».

    Гасим xray, только если это наше ядро из нулевой сессии, ядро из
    прежней папки или ядро, которое держит наши порты. Всё остальное -
    чужое (Happ, v2rayN) и живёт дальше. Раньше гасились все xray.exe
    не из нашей папки подряд, то есть и чужие тоже.
    """
    data = storage.load()

    def q(text):
        return "'" + text.replace("'", "''") + "'"

    return [
        "$ours = " + q(os.path.join(XRAY_DIR, "xray.exe")),
        "$olds = @(" + ", ".join(q(p) for p in _legacy_cores()) + ")",
        "$ports = @(%d, %d)" % (data["socks_port"], data["http_port"]),
        "$t = Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue" % TASK,
        "if ($t) {",
        "  $what = (($t.Actions | ForEach-Object { [string]$_.Execute + ' ' +"
        " [string]$_.Arguments }) -join '; ').Trim()",
        "  if ($what -match 'xray|run\\.cmd|run-hidden|ZapretPlusPlus|Panel') {",
        "    & schtasks /end /tn '%s' 2>$null | Out-Null" % TASK,
        "    & schtasks /delete /tn '%s' /f 2>$null | Out-Null" % TASK,
        "    $done += 'снята задача автозапуска от SYSTEM (' + $what + ')'",
        "  } else { $done += 'задача xray не наша, не трогал: ' + $what }",
        "}",
        "$holders = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |",
        "  Where-Object { $ports -contains [int]$_.LocalPort } |"
        " ForEach-Object { [int]$_.OwningProcess })",
        "foreach ($x in @(Get-CimInstance Win32_Process -Filter \"Name='xray.exe'\")) {",
        "  $p = [string]$x.ExecutablePath",
        "  $old = [bool]$p -and ($olds -contains $p)",
        "  $mine = [bool]$p -and ($p -ieq $ours)",
        "  if (($mine -and $x.SessionId -eq 0) -or $old -or"
        " ($holders -contains [int]$x.ProcessId)) {",
        "    Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue",
        "    $note = ''; if ($p) { $note = ' (' + $p + ')' }",
        "    $done += 'остановлено ядро pid ' + $x.ProcessId + $note",
        "  }",
        "}",
        "Start-Sleep -Milliseconds 800",
    ]


def _run_admin(body, name, empty="снимать было нечего"):
    """Выполняет строки PowerShell с правами администратора, одним UAC.

    Скрипт копит сделанное в $done и пишет итог в журнал: «OK: ...» или
    «ОШИБКА: ...». Возвращает (успех, текст).
    """
    import time as _t

    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    log = os.path.join(temp, name + ".log")
    script = os.path.join(temp, name + ".ps1")
    if os.path.isfile(log):
        try:
            os.remove(log)
        except OSError:
            pass

    qlog = log.replace("'", "''")
    lines = ["$done = @()", "try {"]
    lines += ["  " + l for l in body]
    lines += [
        "  if (-not $done) { $done += '%s' }" % empty.replace("'", "''"),
        "  ('OK: ' + ($done -join '; ')) | Out-File -FilePath '%s' -Encoding utf8" % qlog,
        "} catch {",
        "  ('ОШИБКА: ' + $_.Exception.Message) | Out-File -FilePath '%s' -Encoding utf8" % qlog,
        "}",
    ]
    _write(script, CRLF.join(lines) + CRLF, "utf-8-sig")

    # -Wait: дальше поднимаем своё ядро, и порты к этому моменту должны
    # быть свободны. Таймаут с запасом - человек может не сразу нажать «Да».
    out = _ps("Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait "
              "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%s'"
              % script.replace("'", "''"), timeout=300)
    invalidate()                     # скрипт мог снять задачу и погасить ядра
    if _declined(out):
        return False, "запрос администратора отклонён, ничего не изменилось"

    result = ""
    for _ in range(20):
        if os.path.isfile(log):
            try:
                result = io.open(log, encoding="utf-8-sig", errors="replace").read().strip()
            except OSError:
                result = ""
            if result:
                break
        _t.sleep(0.5)
    if not result:
        return False, "админский скрипт не ответил"
    if result.startswith("ОШИБКА"):
        return False, result
    return True, result[3:].strip() if result.startswith("OK:") else result


def release_system(extra=None, name="zpp-release"):
    """Одним запросом прав снимает задачу от SYSTEM и мешающие ядра.

    extra - строки, которые надо выполнить с теми же правами (например,
    исключение Defender при полной настройке), чтобы UAC был один.
    """
    return _run_admin(list(extra or []) + _cleanup_lines(), name)


def defender_patterns():
    """Что исключаем: сам exe и его будущие версии с тем же именем-образцом.

    Не папку целиком: exe часто лежит в «Загрузках», а исключить её - значит
    выключить проверку для всего, что туда скачают. Обновление кладёт рядом
    файл ZapretPlusPlus-X.Y.Z-*.exe, поэтому для него нужен образец.
    """
    exe = storage.EXE_PATH
    pats = [exe]
    name = os.path.basename(exe)
    if name.lower().startswith("zapretplusplus-") and name.lower().endswith(".exe"):
        pats.append(os.path.join(os.path.dirname(exe), "ZapretPlusPlus-*.exe"))
    return pats


def defender_exclude():
    """Добавляет приложение в исключения Defender. Нужны права администратора."""
    import sys
    if not getattr(sys, "frozen", False):
        return False, "Запущено из исходников: исключать нечего, это не exe"
    lines = []
    for pat in defender_patterns():
        q = pat.replace("'", "''")
        lines.append("Add-MpPreference -ExclusionPath '%s' -ErrorAction Stop" % q)
    lines.append("$done += 'в исключения Defender добавлено: %s'"
                 % ", ".join(os.path.basename(p) for p in defender_patterns()).replace("'", "''"))
    return _run_admin(lines, "zpp-defender")


def takeover():
    """Забирает управление у прежней установки.

    Файлы прежней папки не трогаем - решать, удалять ли их, человеку,
    а мы уже всё оттуда скопировали.
    """
    info = legacy_status()
    if not info["can_takeover"] and not info["system_core"]:
        return True, "Прежних установок не найдено, перехватывать нечего"

    ok, done = release_system()
    if not ok:
        return False, done
    steps = [done, ensure_autostart()]
    ok, msg = _start_own()
    steps.append(msg)
    steps.append(keeper.ensure_running())
    text = "; ".join(s for s in steps if s)
    invalidate()
    after = legacy_status()
    if not ok or after["found"]:
        return False, text + (". Осталось: " + after["text"] if after["found"] else "")
    return True, text


# ---------- отключить и включить, ничего не удаляя ----------

# Служба zapret не просто останавливается, а получает «Отключена»: иначе
# после перезагрузки она поднялась бы сама, и «отключённое» приложение
# снова крутило бы трафик. winws гасим и вне службы - его мог запустить
# и подбор, и .bat из папки zapret.
ZAPRET_OFF = [
    "$z = Get-Service zapret -ErrorAction SilentlyContinue",
    "if ($z) {",
    "  Stop-Service zapret -Force -ErrorAction SilentlyContinue",
    "  Set-Service zapret -StartupType Disabled",
    "  $done += 'zapret остановлен и не стартует с системой'",
    "}",
    "Get-Process winws, winws2 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue",
    "try { Stop-Service WinDivert -Force -ErrorAction SilentlyContinue } catch { }",
]

ZAPRET_ON = [
    "$z = Get-Service zapret -ErrorAction SilentlyContinue",
    "if ($z) {",
    "  Set-Service zapret -StartupType Automatic",
    "  Start-Service zapret -ErrorAction Stop",
    "  $done += 'zapret запущен'",
    "}",
]


def is_disabled():
    try:
        return bool(storage.load().get("disabled"))
    except Exception:
        return False


def _zapret_installed():
    import zapret as _z
    return _z.service_state() != "нет"


def proxy_off():
    """Снимает системный прокси и переменные окружения. Прав не нужно."""
    if os.path.isfile(PROXY_SCRIPT):
        _ps("& '%s' -Off" % PROXY_SCRIPT)
    for name in list(ENV_VARS) + ["NO_PROXY"]:
        regtools.set_user_env(name, None)


remove_local_parts = proxy_off


def disable():
    """Выключает всё, что приложение делает с системой, ничего не удаляя.

    Гаснут ядро и zapret, снимаются системный прокси и переменные, ядро
    уходит из автозагрузки. Профили, подписки, ядро, конфиг и сама служба
    zapret остаются на месте - «Включить» возвращает всё за один шаг.
    Удаление - отдельная кнопка, и она по-прежнему стирает всё.

    Отметка «отключено» хранится в profiles.json: без неё автонастройка
    при следующем запуске панели молча включила бы всё обратно.
    """
    steps = []
    if _zapret_installed() or xray_as_system():
        # Одним запросом прав: служба zapret и ядро от SYSTEM, если есть.
        # Отказ в правах - отказ от отключения целиком: наполовину
        # выключенное приложение хуже любого из двух честных состояний.
        ok, done = _run_admin(ZAPRET_OFF + _cleanup_lines(), "zpp-disable",
                              empty="zapret и ядра от SYSTEM не нашлось")
        if not ok:
            return False, "Не отключено: " + done
        steps.append(done)

    # Отметку ставим раньше, чем гасим ядро: иначе сторож успел бы его
    # поднять обратно.
    with storage.edit() as data:
        data["disabled"] = True
    keeper.stop()
    killed, _ = stop_xray()
    if killed:
        steps.append("ядро остановлено")
    remove_autostart()
    remove_local_parts()
    steps.append("системный прокси и переменные сняты, автозапуск убран")
    return True, "Приложение отключено: " + "; ".join(steps)


def enable():
    """Возвращает всё, что выключил disable()."""
    import xrayconf

    with storage.edit() as data:
        data["disabled"] = False

    steps = []
    problems = []
    if _zapret_installed():
        ok, done = _run_admin(ZAPRET_ON, "zpp-enable", empty="службы zapret нет")
        (steps if ok else problems).append(done if ok else "zapret не включён: " + done)

    # Профили могли поменяться, пока приложение было выключено
    ok, msg = xrayconf.apply(data)
    if not ok:
        problems.append(msg)
    steps.append(ensure_autostart())
    try:
        import tray_api
        tray_api.sync_login()
    except Exception:
        pass
    if not core_holds_port():
        ok, msg = _start_own()
        (steps if ok else problems).append(msg)
    steps.extend(apply_local_parts(data["http_port"], shortcut=False))
    steps.append(keeper.ensure_running())

    text = "Приложение включено: " + "; ".join(s for s in steps if s)
    if problems:
        return False, text + ". Но: " + "; ".join(problems)
    return True, text


# ---------- автозапуск без прав ----------

def autostart_on():
    return regtools.task_registered(TASK_CORE) or bool(regtools.run_value(RUN_NAME))


def _task_xml(cmd):
    from xml.sax.saxutils import escape

    def quote(arg):
        return '"%s"' % arg if " " in arg else arg

    user = os.environ.get("USERNAME", "")
    if os.environ.get("USERDOMAIN"):
        user = os.environ["USERDOMAIN"] + "\\" + user
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        '  <RegistrationInfo><Description>Zapret++: сторож ядра xray</Description></RegistrationInfo>\n'
        '  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>%(user)s</UserId></LogonTrigger></Triggers>\n'
        '  <Principals><Principal id="Author"><UserId>%(user)s</UserId>'
        '<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>'
        '</Principal></Principals>\n'
        '  <Settings>\n'
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n'
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n'
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n'
        '    <StartWhenAvailable>true</StartWhenAvailable>\n'
        '    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n'
        '    <Hidden>true</Hidden>\n'
        '    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>\n'
        '  </Settings>\n'
        '  <Actions Context="Author"><Exec><Command>%(exe)s</Command>'
        '<Arguments>%(args)s</Arguments><WorkingDirectory>%(cwd)s</WorkingDirectory>'
        '</Exec></Actions>\n'
        '</Task>\n') % {
            "user": escape(user), "exe": escape(cmd[0]),
            "args": escape(" ".join(quote(a) for a in cmd[1:])),
            "cwd": escape(storage.APP_DIR)}


def register_task():
    """Ставит задачу «сторож ядра при входе, с перезапуском при сбое».

    От пользователя и без повышения прав: Планировщик разрешает человеку
    заводить задачи на свой вход. -> (ок, пояснение).
    """
    path = os.path.join(XRAY_DIR, "core-task.xml")
    try:
        with io.open(path, "w", encoding="utf-16", newline="") as f:
            f.write(_task_xml(keeper.command()))
        r = subprocess.run(["schtasks", "/create", "/tn", TASK_CORE, "/xml", path, "/f"],
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        why = (shell.decode_oem(r.stdout) + shell.decode_oem(r.stderr)).strip()
        return r.returncode == 0, why
    except Exception as e:
        return False, str(e)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _task_mark():
    try:
        with io.open(TASK_MARK, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _drop_old_autostart():
    """Убирает прежний способ: запись в Run и тихий .vbs, поднимавшие ядро напрямую."""
    regtools.del_run_value(RUN_NAME)
    try:
        os.remove(OLD_VBS)
    except OSError:
        pass


def ensure_autostart():
    """Ставит автозапуск сторожа ядра для текущего пользователя.

    Именно пользователя, а не SYSTEM: панель, системный прокси и ядро
    живут в одной учётке, и задача от SYSTEM здесь ничего не даёт, зато
    требует UAC и при каждом «Применить» тянет за собой ещё один запрос.

    Задача перезапускает сторожа, если тот упал, а сторож - ядро. Если
    Планировщик задачу не принял, остаётся запись в Run: ядро поднимется
    при входе, но следить за самим сторожем будет некому.

    Если всё уже стоит как надо, ничего не запускает и возвращает пустую
    строку: вызывается при каждом запуске панели.
    """
    cmd = " ".join(keeper.command())
    if regtools.task_registered(TASK_CORE) and _task_mark() == cmd:
        _drop_old_autostart()
        return ""
    ok, why = register_task()
    if ok:
        try:
            with io.open(TASK_MARK, "w", encoding="utf-8") as f:
                f.write(cmd)
        except OSError:
            pass
        _drop_old_autostart()
        return "автозапуск ядра включён (задача планировщика с перезапуском при сбое)"
    c = keeper.command()
    regtools.set_run_value(RUN_NAME, " ".join('"%s"' % a for a in c))
    try:
        os.remove(OLD_VBS)
    except OSError:
        pass
    return ("автозапуск ядра включён через реестр: планировщик задачу не принял (%s)"
            % (why or "без пояснений"))


def remove_autostart():
    regtools.del_run_value(RUN_NAME)
    regtools.del_run_value("ZapretPlusPlus-tray")      # значок при входе (tray_api)
    if regtools.task_registered(TASK_CORE):
        try:
            subprocess.run(["schtasks", "/delete", "/tn", TASK_CORE, "/f"],
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
    try:
        os.remove(TASK_MARK)
    except OSError:
        pass
    _drop_old_autostart()


def env_value(name):
    return regtools.user_env(name).strip()


def status():
    data = storage.load()
    http_port = data["http_port"]
    proxy = checks.system_proxy()
    want = "127.0.0.1:%d" % http_port

    core_ok = core_present()
    ports_ok = checks.port_open(data["socks_port"]) and checks.port_open(http_port)
    proxy_ok = (str(proxy.get("server", "")) == want
                and int(proxy.get("enabled", 0) or 0) == 1
                and not proxy.get("pac_in_blob"))
    env_ok = env_value("HTTP_PROXY") == "http://127.0.0.1:%d" % http_port
    # Ядро может подниматься двумя путями: старой задачей от SYSTEM или
    # автозагрузкой пользователя. Для готовности годится любой - важно,
    # что после перезагрузки туннель встанет сам.
    system_ok = xray_as_system() or autostart_on()

    return {
        "core_ok": core_ok,
        "core_missing": core_missing(),
        "core_version": core_version_installed(),
        "bundle_core": bool(payload_zip("xray-core.zip")),
        "bundle_core_version": payload_version("xray-version.txt"),
        "ports_ok": ports_ok,
        "system_ok": system_ok,
        "proxy_ok": proxy_ok,
        "env_ok": env_ok,
        "proxy_now": proxy.get("server", ""),
        "pac_in_blob": bool(proxy.get("pac_in_blob")),
        "env_now": env_value("HTTP_PROXY"),
        "ready": bool(core_ok and ports_ok and system_ok and proxy_ok and env_ok),
        "disabled": bool(data.get("disabled")),
        "keeper_ok": keeper.running(),
        "xray_dir": XRAY_DIR,
    }


def shortcut_target():
    """Что запускать ярлыком.

    Берём путь к самому себе, а не собираем из папки данных: exe теперь
    может лежать где угодно - хоть в «Загрузках», - а данные всё равно
    в %LOCALAPPDATA%. Раньше ярлык искал panel.exe рядом с профилями
    и на новой раскладке не нашёл бы ничего.
    """
    import sys
    if getattr(sys, "frozen", False):
        return storage.EXE_PATH
    return os.path.join(os.path.dirname(storage.RES_DIR),
                        "Панель маршрутизации.vbs")


SHORTCUT_NAME = "Zapret++.lnk"
# Прежние имена ярлыка: «Panel - …» до 1.2.6, «Панель маршрутизации» ещё раньше
OLD_SHORTCUTS = ("Panel - Панель маршрутизации.lnk", "Панель маршрутизации.lnk")


def _programs(name):
    return ("(Join-Path ([Environment]::GetFolderPath('Programs')) '%s')" % name)


def make_shortcut():
    target = shortcut_target()
    if not os.path.isfile(target):
        return "Ярлык не создан: нечего запускать"
    out = _ps(
        "$sh = New-Object -ComObject WScript.Shell; "
        "$p = %s; "
        "$l = $sh.CreateShortcut($p); "
        "$l.TargetPath = '%s'; $l.WorkingDirectory = '%s'; "
        "$l.IconLocation = '%s'; "
        "$l.Description = 'Zapret++ - раздельная маршрутизация'; $l.Save(); $p"
        % (_programs(SHORTCUT_NAME), target, storage.APP_DIR, deploy_icon()))
    # Под новым именем ярлык есть - прежние (с другим именем) убираем, иначе
    # в «Пуске» оставались бы два одинаковых
    for old in OLD_SHORTCUTS:
        _ps("Remove-Item %s -Force -ErrorAction SilentlyContinue" % _programs(old))
    return "Ярлык в меню «Пуск» создан"


def shortcut_target_now():
    """Куда сейчас ведёт ярлык в «Пуске», или пустая строка, если ярлыка нет."""
    names = (SHORTCUT_NAME,) + OLD_SHORTCUTS
    checks_ = "; ".join(
        "$p = %s; if (Test-Path $p) { (New-Object -ComObject WScript.Shell)."
        "CreateShortcut($p).TargetPath; return }" % _programs(n) for n in names)
    return _ps(checks_).strip()


def deploy_icon():
    """Кладёт иконку приложения в папку данных и возвращает путь к ней.

    Ярлык ссылается на файл рядом с данными, а не на exe: тестовые и старые
    сборки иконки в себе не несут, а ярлык может вести на любую из них.
    Нет вшитой иконки (запуск из исходников без неё) - берём системную.
    """
    src = os.path.join(storage.RES_DIR, "helpers", "icon.ico")
    dst = os.path.join(storage.APP_DIR, "zapretpp.ico")
    try:
        if os.path.isfile(src):
            import shutil
            if (not os.path.isfile(dst)
                    or os.path.getsize(dst) != os.path.getsize(src)):
                shutil.copyfile(src, dst)
            return dst
    except OSError:
        pass
    return r"%SystemRoot%\System32\shell32.dll,14"


def migrate_shortcut():
    """Переименовывает прежний ярлык в Zapret++, не меняя того, куда он ведёт.

    Цель не трогаем: ярлык один на пользователя, а копий exe может быть
    несколько, и решать, на какую он смотрит, должен тот, кто его делал.
    """
    for old in OLD_SHORTCUTS:
        _ps("$o = %s; $n = %s; "
            "if ((Test-Path $o) -and -not (Test-Path $n)) { Move-Item $o $n }; "
            "if ((Test-Path $o) -and (Test-Path $n)) { Remove-Item $o -Force }"
            % (_programs(old), _programs(SHORTCUT_NAME)))
    # Иконку обновляем у любого ярлыка, цель не трогаем
    _ps("$n = %s; if (Test-Path $n) { $l = (New-Object -ComObject WScript.Shell)"
        ".CreateShortcut($n); $l.IconLocation = '%s'; $l.Save() }"
        % (_programs(SHORTCUT_NAME), deploy_icon()))


def drop_shortcut():
    for name in (SHORTCUT_NAME,) + OLD_SHORTCUTS:
        _ps("Remove-Item %s -Force -ErrorAction SilentlyContinue" % _programs(name))


def apply_local_parts(http_port, shortcut=True):

    """Прокси и переменные - прав администратора не требуют."""
    messages = []
    if os.path.isfile(PROXY_SCRIPT):
        out = _ps("& '%s' -Server '127.0.0.1:%d'" % (PROXY_SCRIPT, http_port))
        messages.append("Системный прокси: 127.0.0.1:%d" % http_port)
    else:
        messages.append("Не найден set-proxy.ps1, прокси не тронут")

    for name, template in ENV_VARS.items():
        regtools.set_user_env(name, template % http_port)
    regtools.set_user_env("NO_PROXY", NO_PROXY)
    messages.append("Переменные окружения выставлены")
    if shortcut:
        messages.append(make_shortcut())
    return messages


# ---------- первый запуск без единого нажатия ----------

def autosetup():
    """Готовит всё, что не требует прав администратора.

    Вызывается при каждом запуске панели. Идемпотентна: если всё уже
    сделано, молча ничего не меняет. Задача - чтобы на чистой машине
    человек просто запустил exe и получил рабочий туннель, не нажав
    ни одной кнопки и не увидев ни одного UAC.

    Чего здесь намеренно нет: задачи от SYSTEM и исключения Defender.
    Они требуют прав, и без них всё работает - просто туннель поднимется
    при входе в учётку, а не до него.
    """
    import xrayconf

    steps = []
    try:
        # Первым делом переезд со старой раскладки: всё, что ниже,
        # уже рассчитывает найти профили и ядро на новом месте.
        moved = storage.migrate_layout()
        if moved:
            steps.append(moved)

        made = deploy_helpers()
        if made:
            steps.append("собрано: " + ", ".join(made))

        if not core_present():
            ok, msg = core_from_bundle()
            if not ok:
                ok, msg = download_core()
            if not ok:
                return False, "Ядра нет и развернуть не вышло: " + msg
            steps.append(msg)

        migrate_shortcut()

        # Протухшие подписки обновляем молча. Сервер мог смениться или
        # уехать, и человек узнал бы об этом только когда всё отвалится.
        # Неудача здесь не смертельна: старый список остаётся в силе.
        # Пока качаем, окно уже открыто - поэтому refresh_stored, который
        # не затирает правки, сделанные за это время.
        import subs
        refreshed = ["%s: %s" % (title, msg)
                     for ok, title, msg in subs.refresh_stored(only_stale=True)]
        if refreshed:
            steps.append("подписки - " + "; ".join(refreshed))
        data = storage.load()

        # Конфиг пересобираем всегда: профили могли поменяться руками,
        # а на новой машине его просто нет, и ядру нечего читать.
        import routes_api
        strict_changed = (any(g.get("pin") for p in data["profiles"] for g in p["groups"])
                          and routes_api.pending(data))
        ok, msg = xrayconf.apply(data)
        if not ok:
            return False, msg

        # Человек выключил приложение кнопкой. Конфиг держим свежим, но
        # ни ядро, ни прокси, ни автозапуск не трогаем - иначе каждый
        # запуск панели молча отменял бы его решение.
        if data.get("disabled"):
            steps.append("приложение отключено - ядро, прокси и автозапуск не трогаю")
            return True, "; ".join(steps)

        # Если ядро уже поднимает задача от SYSTEM - в автозагрузку не
        # лезем. Иначе при загрузке стартовали бы два ядра, второе не
        # заняло бы порты и молча умирало, оставляя в журнале мусор.
        own_autostart = not xray_as_system()
        if own_autostart:
            steps.append(ensure_autostart())

        proxy = checks.system_proxy()
        want = "127.0.0.1:%d" % data["http_port"]
        if (str(proxy.get("server", "")) != want
                or int(proxy.get("enabled", 0) or 0) != 1
                or proxy.get("pac_in_blob")):
            steps.extend(apply_local_parts(data["http_port"], shortcut=True))

        # MTU только замеряем и пишем в журнал. Чинить молча не будем:
        # это общесистемная настройка сетевой карты, и менять её за
        # спиной человека нельзя. Но знать о расхождении он должен -
        # без этого «сайты виснут на середине» не с чем связать.
        try:
            import mtu
            info = mtu.status()
            if info.get("need_fix"):
                steps.append("MTU: адаптер %d, проходит %d - в окне есть кнопка"
                             % (info["adapter_mtu"], info["path_mtu"]))
        except Exception:
            pass

        # Ядро поднимаем, только если наших портов ещё никто не слушает.
        if not checks.port_open(data["http_port"], 0.6):
            ok, msg = start_xray()
            steps.append(msg if ok else ("ядро не поднялось: " + msg))
        elif not core_holds_port():
            # Порт занят, но не нашим ядром. Молча пройти мимо нельзя:
            # конфиг мы собрали, а работает чужое ядро со своим - и человек
            # видит «всё настроено», не получив ни одной новой настройки.
            # Своё ядро от SYSTEM сюда не попадает: его путь теперь читается.
            steps.append("ВНИМАНИЕ: порты держит прежняя установка, "
                         "новый конфиг не применён - в окне есть перехват")
        elif strict_changed:
            ok, msg = restart(allow_admin=False)
            if not ok:
                return False, "Не удалось запустить ядро с закреплёнными маршрутами: " + msg
            steps.append(msg)

        # Сторож ядра: поднимает его при падении, снимает прокси, если оно
        # не поднимается, и обновляет подписки, пока окно закрыто.
        if own_autostart:
            steps.append(keeper.ensure_running())
    except Exception as e:
        return False, "Автонастройка споткнулась: %s" % e

    steps = [s for s in steps if s]
    return True, "; ".join(steps) if steps else "всё уже настроено"


def setup(shortcut=True):
    """Полная настройка. Админская часть - одним запросом UAC.

    От администратора здесь только исключение Defender для папки ядра
    (он метит WinDivert и иногда xray как HackTool) и уборка: задача от
    SYSTEM и ядра прежних установок.

    Задачу от SYSTEM эта кнопка раньше сама и создавала. Выигрыша от неё
    никакого - прокси, панель и ядро живут в одной учётке, и туннель до
    входа в неё никому не нужен. Зато ядро от SYSTEM панель не может
    перезапустить без прав: каждое «Применить» тянуло UAC, а путь к такому
    ядру не читался, и панель принимала его за прежнюю установку. Теперь
    ядро поднимается автозапуском пользователя, без прав.
    """
    data = storage.load()
    steps = []

    # На чистой машине рядом нет ни ядра, ни вспомогательных файлов -
    # приложение умеет управлять xray, но само по себе его не содержит.
    made = deploy_helpers()
    if made:
        steps.append("создано: " + ", ".join(made))
    if not core_present():
        # Сначала разворачиваем вшитое: первый запуск работает даже
        # без интернета. В сеть идём, только если архива в сборке нет.
        ok, msg = core_from_bundle()
        if not ok:
            ok, msg = download_core()
        if not ok:
            return False, msg
        steps.append(msg)

    defender = [
        "try { Add-MpPreference -ExclusionPath '%s' -ErrorAction Stop;"
        " $done += 'исключение Defender добавлено' }" % XRAY_DIR.replace("'", "''"),
        "catch { $done += 'Defender: ' + $_.Exception.Message }",
    ]
    ok, result = release_system(defender, name="xray-setup")
    if not ok:
        return False, result
    steps.insert(0, result)

    steps.append(ensure_autostart())
    if not core_holds_port():
        ok, msg = _start_own()
        steps.append(msg if ok else "ядро не поднялось: " + msg)
    steps.append(keeper.ensure_running())

    steps.extend(apply_local_parts(data["http_port"], shortcut))
    return True, "; ".join(s for s in steps if s)


def uninstall(remove_zapret=False, remove_files=False):
    """Убирает всё, что приложение делало с системой.

    Файлы удаляются последними и с задержкой: панель сама живёт внутри
    C:/xray/app, и пока она отвечает на запрос, каталог занят.
    """
    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    log = os.path.join(temp, "xray-uninstall.log")
    script = os.path.join(temp, "xray-uninstall.ps1")
    if os.path.isfile(log):
        try:
            os.remove(log)
        except OSError:
            pass

    body = [
        "$log = '%s'" % log,
        "$done = @()",
        "try {",
        "  & schtasks /delete /tn '%s' /f | Out-Null" % TASK,
        "  $done += 'задача удалена'",
        "  Get-Process xray -ErrorAction SilentlyContinue |",
        "    Where-Object { $_.Path -eq '%s' } | Stop-Process -Force"
        % os.path.join(XRAY_DIR, "xray.exe"),
        "  $done += 'xray остановлен'",
        "  try { Remove-MpPreference -ExclusionPath '%s' -ErrorAction Stop;"
        " $done += 'исключение Defender убрано' } catch { }" % XRAY_DIR,
    ]
    if remove_zapret:
        body += [
            "  Stop-Service zapret -Force -ErrorAction SilentlyContinue",
            "  & sc.exe delete zapret | Out-Null",
            "  Stop-Service WinDivert -Force -ErrorAction SilentlyContinue",
            "  & sc.exe delete WinDivert | Out-Null",
            "  $done += 'служба zapret и драйвер удалены'",
        ]
    elif is_disabled():
        # zapret просили оставить, а кнопка «Отключить» перевела его службу
        # в «Отключена». Без этого Discord и YouTube так и остались бы без
        # обхода, хотя окно обещает, что они продолжат работать.
        body += [
            "  try { Set-Service zapret -StartupType Automatic -ErrorAction Stop;"
            " Start-Service zapret -ErrorAction Stop; $done += 'zapret снова включён' }"
            " catch { $done += 'zapret включить не вышло: ' + $_.Exception.Message }",
        ]
    # «Звонки через туннель» убираем всегда: задача от SYSTEM с адаптером
    # и маршрутом к Apple без основного ядра не нужна никому
    import calls as _calls
    body += ["  " + l for l in _calls.admin_disable_lines()]
    if remove_files:
        body += [
            "  Start-Sleep -Seconds 8",   # ждём, пока панель отпустит свою папку
            "  Remove-Item -LiteralPath '%s' -Recurse -Force -ErrorAction SilentlyContinue"
            % XRAY_DIR,
            "  $done += 'папка с данными удалена'",
        ]
        if remove_zapret:
            # Ту папку, которой пользовались, а не вписанную руками:
            # на старых машинах это C:\zapret, на новых - ProgramData.
            import zapret as _zapret
            folder = _zapret.installed_dir() or _zapret.MANAGED_DIR
            body += [
                "  Remove-Item -LiteralPath '%s' -Recurse -Force"
                " -ErrorAction SilentlyContinue" % folder,
                "  $done += 'папка zapret удалена'",
            ]
    body += [
        "  ('OK: ' + ($done -join '; ')) | Out-File -FilePath $log -Encoding utf8",
        "} catch {",
        "  ('ОШИБКА: ' + $_.Exception.Message) | Out-File -FilePath $log -Encoding utf8",
        "}",
    ]
    with io.open(script, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write("\n".join(body) + "\n")

    # Сторож поднял бы ядро, которое скрипт сейчас гасит
    keeper.stop()
    cmd = ("Start-Process powershell -Verb RunAs -WindowStyle Hidden "
           "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%s'" % script)
    out = _ps(cmd)
    if _declined(out):
        keeper.ensure_running()
        return False, "Запрос администратора отклонён"

    # прокси, переменные, автозапуск и ярлык снимаем сами, прав не нужно
    remove_autostart()
    drop_shortcut()
    remove_local_parts()
    # Если файлы оставили, повторный запуск exe - это установка с нуля,
    # а не «включить отключённое». Отметку снимаем.
    if not remove_files and is_disabled():
        try:
            with storage.edit() as data:
                data["disabled"] = False
        except Exception:
            pass

    return True, ("Удаление запущено. Системный прокси выключен, переменные сняты. " +
                  ("Туннель и zapret убраны." if remove_zapret else
                   "Туннель убран; zapret оставлен, Discord и YouTube через него работают."))


# ---------- развёртывание на чистой машине ----------

CORE_FILES = ["xray.exe", "geoip.dat", "geosite.dat"]
CORE_REPO = "XTLS/Xray-core"
CORE_ASSET = "Xray-windows-64.zip"


def core_present():
    """Есть ли ядро и базы. Без них конфиг не соберётся вовсе."""
    return all(os.path.isfile(os.path.join(XRAY_DIR, n)) for n in CORE_FILES)


def deploy_helpers():
    """Кладёт рядом с ядром вспомогательные файлы.

    Все скрипты с путями собираем на месте, а не копируем готовыми: на
    чужой машине папка может быть не C:/xray. Раньше restart-xray.ps1 и
    run-hidden.vbs лежали в сборке с вписанным C:\\xray, и на любой другой
    раскладке перезапуск не находил процесс: Where-Object по Path не давал
    совпадений, старый xray оставался жить со старым конфигом, а новый не
    мог занять порты и сразу умирал. Снаружи это выглядело так: человек
    добавил влеску, панель отрапортовала «конфиг записан», маршрутизации
    нет. Помогала только перезагрузка.
    """
    made = []
    if not os.path.isdir(XRAY_DIR):
        os.makedirs(XRAY_DIR)

    exe = os.path.join(XRAY_DIR, "xray.exe")
    cfg = os.path.join(XRAY_DIR, "config.json")
    run_cmd = os.path.join(XRAY_DIR, "run.cmd")

    if not os.path.isfile(run_cmd):
        body = (
            "@echo off\r\n"
            "rem Полные пути, а не cd: при NoDefaultCurrentDirectoryInExePath\r\n"
            "rem связка cd + xray.exe падает с «не является внутренней командой».\r\n"
            "rem XRAY_LOCATION_ASSET нужен потому, что из планировщика рабочий\r\n"
            "rem каталог = system32, и geoip.dat там не находится.\r\n"
            'set XRAY_LOCATION_ASSET=%s\r\n'
            '"%s" -config "%s"\r\n'
        ) % (XRAY_DIR, exe, cfg)
        with io.open(run_cmd, "w", encoding="cp866", errors="replace", newline="") as f:
            f.write(body)
        made.append("run.cmd")

    # restart-xray.ps1 больше не нужен: перезапуск с правами понадобится
    # единственный раз, чтобы снять задачу от SYSTEM, и этот скрипт панель
    # собирает на ходу. Старый файл убираем, чтобы никто не запустил его
    # руками: он поднимал ядро обратно через ту самую задачу.
    stale = os.path.join(XRAY_DIR, "restart-xray.ps1")
    if os.path.isfile(stale):
        try:
            os.remove(stale)
        except OSError:
            pass

    src = os.path.join(storage.RES_DIR, "helpers", "set-proxy.ps1")
    if os.path.isfile(src) and not os.path.isfile(PROXY_SCRIPT):
        import shutil
        shutil.copyfile(src, PROXY_SCRIPT)
        made.append("set-proxy.ps1")

    return made


def download_core():
    """Качает ядро Xray с GitHub и кладёт рядом с приложением.

    Напрямую, без туннеля: его на чистой машине ещё нет. Проверено -
    страницы релизов и сами файлы github.com открываются, в отличие от
    api.github.com, который закрыт даже через туннель.
    """
    import re
    import shutil
    import zipfile

    curl = os.path.join(os.environ.get("SystemRoot", "C:/Windows"),
                        "System32", "curl.exe")

    def fetch(url, out=None, timeout=240):
        args = [curl, "-sL", "--max-time", str(timeout), "--noproxy", "*"]
        if out:
            args += ["-o", out, "-w", "%{http_code}"]
        args.append(url)
        try:
            r = subprocess.run(args, capture_output=True, text=True,
                               timeout=timeout + 30, encoding="utf-8",
                               errors="replace",
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return (r.stdout or "")
        except Exception as e:
            return "ошибка: %s" % e

    page = fetch("https://github.com/%s/releases/latest" % CORE_REPO)
    tags = re.findall(r"releases/tag/(v[0-9][0-9A-Za-z.\-]*)", page)
    if not tags:
        return False, "Не удалось узнать версию ядра - GitHub недоступен?"
    tag = tags[0]

    tmp = os.path.join(os.environ.get("TEMP", "C:/Windows/Temp"), "xray-core.zip")
    url = "https://github.com/%s/releases/download/%s/%s" % (CORE_REPO, tag, CORE_ASSET)
    # Полоса в окне: curl умеет показывать прогресс только в консоли,
    # а её у нас нет - поэтому следим за ростом файла.
    total = _content_length(url)
    code = progress.download_with_progress(
        tmp, total, "Скачиваю ядро Xray " + tag,
        lambda: fetch(url, out=tmp)).strip()
    if not code.endswith("200"):
        return False, "GitHub ответил кодом %s" % (code or "нет ответа")
    if not os.path.isfile(tmp) or os.path.getsize(tmp) < 1000000:
        return False, "Архив ядра скачался неполным"

    if not os.path.isdir(XRAY_DIR):
        os.makedirs(XRAY_DIR)
    ok, msg = replace_core(tmp, tag)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return ok, msg


def verify_core_zip(zip_path, tag=""):
    """Проверяет архив нового ядра Xray во временной папке до замены.

    Распаковывает xray.exe (и базы, если есть) в staging и прогоняет
    `xray run -test` на текущем config.json (или на собранном из профилей).
    """
    import tempfile
    import zipfile as _zip

    stage = tempfile.mkdtemp(prefix="zpp-xray-stage-")
    tmp_cfg = None
    try:
        try:
            with _zip.ZipFile(zip_path) as z:
                names = z.namelist()
                for want in CORE_FILES:
                    match = [n for n in names if n.split("/")[-1].lower() == want.lower()]
                    if not match:
                        return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                                       "приложением, прежняя версия оставлена. "
                                       "Скоро добавим поддержку." % (tag or "?"))
                    with z.open(match[0]) as src, io.open(os.path.join(stage, want), "wb") as dst:
                        shutil.copyfileobj(src, dst)
        except Exception:
            return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                           "приложением, прежняя версия оставлена. "
                           "Скоро добавим поддержку." % (tag or "?"))

        stage_xray = os.path.join(stage, "xray.exe")
        if os.path.isfile(storage.XRAY_CONFIG):
            cfg_path = storage.XRAY_CONFIG
        else:
            try:
                import xrayconf
                data = storage.load()
                cfg = xrayconf.build(data) if data.get("profiles") else {
                    "inbounds": [{"listen": "127.0.0.1", "port": 10899, "protocol": "http"}],
                    "outbounds": [{"tag": "direct", "protocol": "freedom"}],
                }
            except Exception:
                cfg = {
                    "inbounds": [{"listen": "127.0.0.1", "port": 10899, "protocol": "http"}],
                    "outbounds": [{"tag": "direct", "protocol": "freedom"}],
                }
            tmp_cfg = os.path.join(stage, "test-config.json")
            with io.open(tmp_cfg, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            cfg_path = tmp_cfg

        asset_dir = stage if os.path.isfile(os.path.join(stage, "geoip.dat")) else XRAY_DIR
        env = dict(os.environ, XRAY_LOCATION_ASSET=asset_dir)
        try:
            r = subprocess.run([stage_xray, "run", "-test", "-config", cfg_path],
                               capture_output=True, text=True, timeout=30,
                               encoding="utf-8", errors="replace", env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                               "приложением, прежняя версия оставлена. "
                               "Скоро добавим поддержку." % (tag or "?"))
        except Exception:
            return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                           "приложением, прежняя версия оставлена. "
                           "Скоро добавим поддержку." % (tag or "?"))
        return True, ""
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _backup_core():
    saved = []
    for name in CORE_FILES + ["wintun.dll"]:
        src = os.path.join(XRAY_DIR, name)
        bak = src + ".update.bak"
        if os.path.isfile(src):
            try:
                shutil.copyfile(src, bak)
                saved.append((src, bak))
            except OSError:
                pass
    return saved


def _restore_core_backup(saved):
    for src, bak in saved:
        if os.path.isfile(bak):
            for _ in range(10):
                try:
                    os.replace(bak, src)
                    break
                except OSError:
                    time.sleep(0.3)


def _drop_core_backup(saved):
    for _, bak in saved:
        try:
            if os.path.isfile(bak):
                os.remove(bak)
        except OSError:
            pass


def replace_core(zip_path, tag):
    """Подменяет файлы ядра, предварительно проверив их совместимость.

    Сначала архив проверяется во временной папке (`verify_core_zip`), не
    останавливая работающее ядро. Если проверка или последующий запуск не
    прошли — выполняется откат на прежние файлы.

    Пока идёт замена, сторож ядра не вмешивается (keeper.hold).
    """
    ok, err = verify_core_zip(zip_path, tag)
    if not ok:
        return False, err

    backups = _backup_core()
    keeper.hold(120)
    try:
        killed, need_admin = stop_xray()
        if need_admin:
            ok, msg = _replace_core_admin(zip_path)
            killed = True
        else:
            ok, msg = _extract_core_retry(zip_path)
        if not ok:
            _restore_core_backup(backups)
            if killed and not is_disabled():
                _start_own()             # не оставляем человека без ядра
            return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                           "приложением — выполнен откат на прежнюю рабочую версию. "
                           "Скоро добавим поддержку." % (tag or "?"))
        text = "Ядро Xray %s установлено" % tag
        if killed and not is_disabled():
            time.sleep(0.7)
            started, why = _start_own()
            if not started:
                _restore_core_backup(backups)
                _start_own()
                return False, ("Данная версия ядра Xray (%s) пока не поддерживается "
                               "приложением — выполнен откат на прежнюю рабочую версию. "
                               "Скоро добавим поддержку." % (tag or "?"))
            text += ", ядро перезапущено"
        _drop_core_backup(backups)
        return True, text
    finally:
        keeper.hold(0)


def _extract_core_retry(zip_path):
    """Распаковывает ядро; пока Windows не отпустила файл, пробует ещё."""
    last = ""
    for _ in range(20):
        try:
            return _extract_core(zip_path)
        except OSError as e:
            last = str(e)
            time.sleep(0.5)
    return False, "Не удалось записать файлы ядра: " + last


def _replace_core_admin(zip_path):
    """Замена, когда ядро держит задача от SYSTEM: гасим его с правами.

    Свежее ядро после этого поднимет вызывающий - уже от пользователя, так что
    задача `xray` больше не нужна.
    """
    quoted = "', '".join(CORE_FILES + ["wintun.dll"])
    exe = os.path.join(XRAY_DIR, "xray.exe")
    body = [
        "Get-Process xray -ErrorAction SilentlyContinue |",
        "  Where-Object { $_.Path -eq '%s' } |" % exe.replace("'", "''"),
        "  Stop-Process -Force -ErrorAction SilentlyContinue",
        "Start-Sleep -Seconds 2",
        "Add-Type -AssemblyName System.IO.Compression.FileSystem",
        "$zip = [System.IO.Compression.ZipFile]::OpenRead('%s')" % zip_path.replace("'", "''"),
        "foreach ($want in @('%s')) {" % quoted,
        "  $e = $zip.Entries | Where-Object { $_.Name -eq $want } | Select-Object -First 1",
        "  if ($e) {",
        "    $dest = Join-Path '%s' $want" % XRAY_DIR.replace("'", "''"),
        "    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, $dest, $true)",
        "    $done += $want",
        "  }",
        "}",
        "$zip.Dispose()",
    ]
    return _run_admin(body, "xray-core", empty="файлы ядра не найдены в архиве")


def core_missing():
    """Каких файлов ядра не хватает - чтобы показать это человеку."""
    return [n for n in CORE_FILES if not os.path.isfile(os.path.join(XRAY_DIR, n))]


# ---------- вшитые архивы ----------

PAYLOAD = os.path.join(storage.RES_DIR, "payload")


def payload_zip(name):
    path = os.path.join(PAYLOAD, name)
    return path if os.path.isfile(path) else ""


def payload_version(name):
    path = os.path.join(PAYLOAD, name)
    if not os.path.isfile(path):
        return ""
    try:
        return io.open(path, encoding="utf-8").read().strip()
    except OSError:
        return ""


def _extract_core(zip_path):
    import zipfile as _zip
    if not os.path.isdir(XRAY_DIR):
        os.makedirs(XRAY_DIR)
    with _zip.ZipFile(zip_path) as z:
        names = z.namelist()
        for want in CORE_FILES:
            match = [n for n in names if n.split("/")[-1].lower() == want.lower()]
            if not match:
                return False, "В архиве ядра нет " + want
            with z.open(match[0]) as src, io.open(os.path.join(XRAY_DIR, want), "wb") as dst:
                shutil.copyfileobj(src, dst)
        # Драйвер виртуального адаптера для «Звонков через туннель».
        # Необязательный: без него работает всё, кроме этой функции.
        extra = [n for n in names if n.split("/")[-1].lower() == "wintun.dll"]
        if extra:
            with z.open(extra[0]) as src, io.open(os.path.join(XRAY_DIR, "wintun.dll"), "wb") as dst:
                shutil.copyfileobj(src, dst)
    return True, "ok"


def core_from_bundle():
    """Разворачивает ядро из архива, вшитого в exe.

    Так первый запуск не зависит от сети вовсе: всё нужное уже внутри.
    Скачивание оставлено для кнопки обновления.
    """
    src = payload_zip("xray-core.zip")
    if not src:
        return False, "В сборке нет вшитого ядра"
    progress.start("Распаковываю ядро Xray", os.path.getsize(src))
    progress.update(done=os.path.getsize(src) // 3, text="читаю архив")
    ok, msg = _extract_core(src)
    progress.finish()
    if not ok:
        return False, msg
    version = payload_version("xray-version.txt") or "из сборки"
    return True, "Ядро Xray %s развёрнуто из сборки" % version


def core_version_installed():
    """Версия установленного ядра - спрашиваем у самого xray.exe."""
    exe = os.path.join(XRAY_DIR, "xray.exe")
    try:
        stat = os.stat(exe)
    except OSError:
        return ""
    # Спрашивать у xray.exe каждые 20 секунд незачем: версия меняется только
    # вместе с файлом, поэтому помним ответ, пока файл тот же.
    stamp = (stat.st_mtime_ns, stat.st_size)
    hit = _core_version.get("stamp")
    if hit == stamp:
        return _core_version["value"]
    out = ""
    try:
        r = subprocess.run([exe, "version"], capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
    except Exception:
        return ""
    import re as _re
    m = _re.search(r"Xray\s+([0-9][0-9.]*)", out)
    if m:
        _core_version.update(stamp=stamp, value=m.group(1))
    return m.group(1) if m else ""


_core_version = {}

def _curl(url, out_file=None, timeout=240):
    """Простая загрузка. Напрямую: туннеля на свежей машине может не быть."""
    args = [CURL, "-sL", "--max-time", str(timeout), "--noproxy", "*"]
    if out_file:
        args += ["-o", out_file, "-w", "%{http_code}"]
    args.append(url)
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 30,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "").strip()
    except Exception as e:
        return "ошибка: %s" % e


def _curl_headers(url, timeout=60):
    args = [CURL, "-sIL", "--max-time", str(timeout), "--noproxy", "*", url]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 20,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout or ""
    except Exception:
        return ""


def _content_length(url):
    """Размер файла заранее - чтобы полоса показывала проценты."""
    import re as _re
    m = None
    for line in _curl_headers(url).splitlines():
        if line.lower().startswith("content-length:"):
            digits = line.split(":", 1)[1].strip()
            if digits.isdigit():
                m = int(digits)
    return m or 0



# ---------- проверка версий ----------

_versions = {"checked": False, "checking": False, "core": {}, "zapret": {}}


def _as_numbers(text):
    """Версия в числа: 26.7.28 -> (26, 7, 28). Для сравнения, а не показа."""
    parts = []
    for chunk in re.split(r"[^0-9]+", (text or "").strip()):
        if chunk:
            parts.append(int(chunk))
    return tuple(parts) or (0,)


def latest_core_tag():
    page = _curl("https://github.com/%s/releases/latest" % CORE_REPO, timeout=40)
    tags = re.findall(r"releases/tag/(v[0-9][0-9A-Za-z.\-]*)", page)
    return tags[0] if tags else ""


def check_versions():
    """Что установлено и что доступно. Считается в фоне при запуске.

    Кнопка обновления показывается только если новое действительно новее:
    ядро из Happ, например, бывает свежее официального релиза, и предлагать
    там «обновление» было бы обманом.
    """
    _versions["checking"] = True
    try:
        core_now = core_version_installed()
        core_new = latest_core_tag()
        _versions["core"] = {
            "installed": core_now,
            "latest": core_new,
            "outdated": bool(core_now and core_new
                             and _as_numbers(core_new) > _as_numbers(core_now)),
        }
    except Exception as e:
        _versions["core"] = {"installed": "", "latest": "", "outdated": False,
                             "error": str(e)}
    try:
        import zapret as _z
        folder = _z.installed_dir()
        now = _z.version_of(folder) if folder else ""
        tag, url, name = _z.latest()
        new = tag or ""
        _versions["zapret"] = {
            "installed": now,
            "latest": new,
            "outdated": bool(now and new and _as_numbers(new) > _as_numbers(now)),
        }
    except Exception as e:
        _versions["zapret"] = {"installed": "", "latest": "", "outdated": False,
                               "error": str(e)}
    _versions["checked"] = True
    _versions["checking"] = False
    return dict(_versions)


def versions():
    return dict(_versions)


def start_version_check():
    import threading
    if _versions["checking"]:
        return
    threading.Thread(target=check_versions, daemon=True).start()

# -*- coding: utf-8 -*-
"""Управление zapret (сборка Flowseal) из приложения.

Почему всё так, а не через api.github.com: он с этой машины недоступен
даже через туннель (SSL error), как и raw.githubusercontent.com.
А обычные страницы github.com открываются. Поэтому версию и ссылку
на архив достаём разбором HTML страницы релизов.

Качать напрямую тоже нельзя - GitHub блокируется. Поэтому загрузка идёт
через порт «всё в туннель» одного из профилей.
"""

import io
import json
import os
import re
import shutil
import subprocess
import time
import zipfile

import progress
import shell
import storage

REPO = "Flowseal/zapret-discord-youtube"
# Не в %LOCALAPPDATA%, в отличие от остального. Здесь ставится служба от
# SYSTEM и грузится драйвер ядра WinDivert64.sys, а драйвер из папки,
# куда пишет обычный пользователь, - плохая идея: часть защитных решений
# такое блокирует, да и служба машины не должна зависеть от того, чей
# профиль сейчас на диске. ProgramData - общее место, ровно для этого.
# normpath, иначе получается смесь слэшей вида C:/zapret\bin/winws.exe:
# работать работает, но поиск по пути такое не находит
_PROGRAMDATA = os.environ.get("ProgramData") or "C:" + chr(92) + "ProgramData"
MANAGED_DIR = os.path.normpath(os.path.join(_PROGRAMDATA, "ZapretPlusPlus", "zapret"))
# Куда ставили раньше. Рабочую установку не трогаем: служба и драйвер
# уже прописаны по этому пути, переезд ради переезда только сломает.
LEGACY_DIR = os.path.normpath("C:/zapret")
CURL = os.path.join(os.environ.get("SystemRoot", "C:/Windows"), "System32", "curl.exe")
SERVICE = "zapret"
# Обратный слэш держим через chr(92): в регулярках он иначе
# превращается в служебную последовательность вроде \b.
SEP = chr(92) + chr(92)
GAME_MODES = ["off", "all", "tcp", "udp"]
# Перевод строки для .cmd и ответов скрипту собираем по кодам:
# в исходнике обратный слэш схлопывается и ломает литерал
CRLF = chr(13) + chr(10)
TAB = chr(9)


def _run(args, timeout=60):
    # Команде PowerShell велим отвечать в UTF-8, иначе русский текст -
    # в том числе отказ в правах - приходил мусором (см. shell.py)
    if args and args[0] == "powershell" and "-Command" in args:
        i = args.index("-Command") + 1
        if i < len(args):
            args = args[:i] + [shell.PS_UTF8 + args[i]] + args[i + 1:]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return "ошибка запуска: %s" % e


def service_image_path():
    """Путь к winws.exe и аргументы из реестра службы, или пустая строка."""
    out = _run(["powershell", "-NoProfile", "-Command",
                r"(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret'"
                " -ErrorAction SilentlyContinue).ImagePath"], timeout=20)
    return out.strip()


def service_state():
    out = _run(["sc", "query", SERVICE], timeout=20)
    if "1060" in out or "does not exist" in out.lower():
        return "нет"
    if "RUNNING" in out.upper():
        return "работает"
    if "STOPPED" in out.upper():
        return "остановлена"
    return "неизвестно"


def service_dir():
    """Папка, из которой работает установленная служба."""
    image = service_image_path()
    pattern = '"?([A-Za-z]:[^"]*?)' + SEP + 'bin' + SEP + 'winws2?[.]exe'
    m = re.search(pattern, image)
    return m.group(1) if m else ""


def installed_dir():
    """Папка, которой управляет приложение.

    Своя папка важнее: качаем мы только в неё, из неё же и ставим.
    Следом - старая C:\\zapret: на машинах, где всё уже работает, служба
    и драйвер прописаны туда, и уводить их на новое место незачем.
    Если нет ни той, ни другой - работаем с той, откуда запущена служба,
    чтобы хотя бы показать состояние.
    """
    for folder in (MANAGED_DIR, LEGACY_DIR):
        if os.path.isfile(os.path.join(folder, "service.bat")):
            return folder
    return service_dir()


def version_of(folder):
    path = os.path.join(folder, "service.bat")
    if not os.path.isfile(path):
        return ""
    try:
        text = io.open(path, encoding="cp866", errors="replace").read(4000)
    except OSError:
        return ""
    m = re.search(r'LOCAL_VERSION=([0-9.]+)', text)
    return m.group(1) if m else ""


def game_filter(folder):
    """Режим из файла-метки: off, all, tcp или udp.

    Поддерживает и старый формат (одно слово в первой строке), и формат
    zapret 2.0 (строки mode=all, tcp=..., udp=...).
    """
    mark = os.path.join(folder, "utils", "game_filter.enabled")
    if not os.path.isfile(mark):
        return "off"
    try:
        lines = io.open(mark, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return "off"
    for raw in lines:
        line = raw.strip().lower()
        if not line:
            continue
        if line.startswith("mode="):
            mode = line.split("=", 1)[1].strip()
            return mode if mode in GAME_MODES else "off"
        if line in GAME_MODES:
            return line
    return "off"


def game_filter_applied():
    """Применён ли фильтр в живой службе.

    Выключённому соответствует порт-заглушка 12, включённому - диапазон
    1024-65535. Метка меняется мгновенно, а служба - только при переустановке,
    поэтому эти два состояния надо показывать раздельно.
    """
    return "1024-65535" in service_image_path()


def strategies(folder):
    """Файлы general*.bat в том же порядке, в каком их нумерует service.bat."""
    if not os.path.isdir(folder):
        return []
    names = [n for n in os.listdir(folder)
             if n.lower().endswith(".bat") and not n.lower().startswith("service")]
    # service.bat сортирует «естественно»: цифры дополняются нулями до 8 знаков
    def key(name):
        return re.sub(r"\d+", lambda m: m.group().zfill(8), name)
    return sorted(names, key=key)


# ---------- загрузка с GitHub ----------

def tunnel_port():
    """Порт «всё в туннель» первого рабочего профиля.

    Напрямую GitHub не открывается, поэтому качаем только через туннель.
    Профиль без доменов порт не занимает, такой не подходит.
    """
    data = storage.load()
    for p in data.get("profiles", []):
        if p.get("enabled", True) and storage.profile_domains(p):
            return p["port"]
    return 0


def _fetch_once(url, port, out_file=None, timeout=180):
    args = [CURL, "-sL", "--max-time", str(timeout)]
    if port:
        args += ["--socks5-hostname", "127.0.0.1:%d" % port]
    else:
        args += ["--noproxy", "*"]
    if out_file:
        args += ["-o", out_file, "-w", "%{http_code}"]
    args.append(url)
    return _run(args, timeout=timeout + 20)


def _looks_ok(result, out_file):
    if out_file:
        code = result.strip()[-3:]
        return code in ("200", "206")
    return len(result) > 500


def _fetch(url, out_file=None, timeout=180):
    """Сначала напрямую, при неудаче - через туннель.

    Порядок именно такой: на свежей машине туннеля ещё нет, а страницы
    и файлы релизов github.com напрямую открываются - проверено.
    Туннель остаётся запасным путём, если провайдер закроет и его.
    """
    result = _fetch_once(url, 0, out_file, timeout)
    if _looks_ok(result, out_file):
        return result
    port = tunnel_port()
    if port:
        return _fetch_once(url, port, out_file, timeout)
    return result


def latest():
    """(версия, ссылка на архив, имя файла) или (None, ошибка, None).

    Через api.github.com не ходим: он с этой машины недоступен даже
    через туннель. Разбираем обычные страницы релизов.
    """
    page = _fetch("https://github.com/%s/releases/latest" % REPO)
    tags = re.findall(r"releases/tag/([0-9][0-9A-Za-z._-]*)", page)
    if not tags:
        return None, "Не удалось прочитать страницу релизов", None
    tag = tags[0]

    assets = _fetch("https://github.com/%s/releases/expanded_assets/%s" % (REPO, tag))
    links = re.findall(r'href="(/%s/releases/download/[^"]+\.zip)"' % REPO, assets)
    if not links:
        return None, "В релизе %s не нашёлся архив" % tag, None
    url = "https://github.com" + links[0]
    return tag, url, url.rsplit("/", 1)[-1]


def download_and_unpack(url, dest=MANAGED_DIR):
    """Качает архив и распаковывает в dest. Возвращает (ок, сообщение)."""
    tmp_zip = os.path.join(os.environ.get("TEMP", "C:/Windows/Temp"), "zapret-download.zip")
    # Полоса в окне: следим за ростом файла, curl сам её показать не может
    total = _content_length(url)
    code = progress.download_with_progress(
        tmp_zip, total, "Скачиваю zapret",
        lambda: _fetch(url, out_file=tmp_zip, timeout=300)).strip()
    if not code.endswith("200"):
        return False, "GitHub ответил кодом %s" % (code or "нет ответа")
    if not os.path.isfile(tmp_zip) or os.path.getsize(tmp_zip) < 100000:
        return False, "Архив скачался неполным"

    ok, msg = _unpack(tmp_zip, dest)
    try:
        os.remove(tmp_zip)
    except OSError:
        pass
    return ok, msg


def keep_ipset(dest):
    """Возвращает настоящий список IP после распаковки.

    В архиве ipset-all.txt лежит заглушкой на 18 байт, а рабочий список
    (полмегабайта) - рядом в ipset-all.txt.backup. Если этого не сделать,
    правила zapret, завязанные на ipset, перестают что-либо ловить,
    и защита тихо становится частичной.
    """
    lists = os.path.join(dest, "lists")
    main = os.path.join(lists, "ipset-all.txt")
    backup = main + ".backup"
    try:
        if (os.path.isfile(backup) and os.path.getsize(backup) > 10000
                and os.path.isfile(main) and os.path.getsize(main) < 1000):
            shutil.copyfile(backup, main)
            return True
    except OSError:
        pass
    return False


def _unpack(zip_path, dest):
    """Распаковка архива zapret. Вынесена отдельно: тем же кодом
    разворачивается и скачанный архив, и вшитый в exe."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = z.namelist()
            # внутри архива одна общая папка - разворачиваем без неё,
            # иначе получится вложенность вида zapret/zapret-1.10.2/
            top = names[0].split("/")[0] + "/" if names else ""
            same_top = top and all(n.startswith(top) for n in names)
            if not os.path.isdir(dest):
                os.makedirs(dest)
            for n in names:
                if n.endswith("/"):
                    continue
                rel = n[len(top):] if same_top else n
                if not rel:
                    continue
                target = os.path.join(dest, rel.replace("/", os.sep))
                folder = os.path.dirname(target)
                if folder and not os.path.isdir(folder):
                    os.makedirs(folder)
                with z.open(n) as src, io.open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    except Exception as e:
        return False, "Не удалось распаковать: %s" % e
    if keep_ipset(dest):
        return True, "Распаковано в " + dest + ", список IP восстановлен из резервной копии"
    return True, "Распаковано в " + dest


# ---------- управление ----------

def current_strategy():
    """Имя стратегии из реестра - service.bat сам его туда пишет."""
    out = _run(["powershell", "-NoProfile", "-Command",
                r"(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret'"
                r" -ErrorAction SilentlyContinue).'zapret-discord-youtube'"], timeout=20)
    return out.strip()


def set_game_filter(folder, mode):
    """off / all / tcp / udp. Метка - обычный файл, админ не нужен.

    Служба подхватит режим только при переустановке: в её команде порты
    зашиты намертво (12 = выключено, 1024-65535 = включено).
    """
    if mode not in GAME_MODES:
        return False, "Неизвестный режим"
    utils = os.path.join(folder, "utils")
    if not os.path.isdir(utils):
        return False, "Не найдена папка utils"
    mark = os.path.join(utils, "game_filter.enabled")
    try:
        if mode == "off":
            if os.path.isfile(mark):
                os.remove(mark)
        else:
            with io.open(mark, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(mode + "\r\n")
    except OSError as e:
        return False, str(e)
    return True, "Режим записан. Чтобы он заработал, переустанови службу."


def ensure_user_lists(folder):
    """Создаёт пользовательские списки, если их нет.

    Ровно то же делает load_user_lists в service.bat. Содержимое не выдумано:
    в list-general-user.txt сам Flowseal пишет «Never leave this file empty» -
    пустой файл ломает winws.
    """
    lists = os.path.join(folder, "lists")
    if not os.path.isdir(lists):
        return
    files = {
        "ipset-exclude-user.txt": "203.0.113.113/32\r\n",
        "list-general-user.txt": "# Never leave this file empty\r\ndomain.example.abc\r\n",
        "list-exclude-user.txt": "domain.example.abc\r\n",
    }
    for name, content in files.items():
        path = os.path.join(lists, name)
        if not os.path.isfile(path):
            try:
                with io.open(path, "w", encoding="ascii", newline="") as f:
                    f.write(content)
            except OSError:
                pass


def _ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


def _run_elevated(body, wait=90):
    """Запускает PowerShell от админа и ждёт, что он напишет в лог.

    Меню service.bat больше не дёргаем: пайп в set /p ведёт себя
    непредсказуемо и однажды загнал установку в бесконечный цикл.
    Здесь всё детерминировано - New-Service и sc delete напрямую.
    """
    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    script = os.path.join(temp, "zapret-admin.ps1")
    log = os.path.join(temp, "zapret-admin.log")
    if os.path.isfile(log):
        try:
            os.remove(log)
        except OSError:
            pass

    text = "$log = %s\r\n" % _ps_quote(log)
    text += "try {\r\n" + body + "\r\n} catch {\r\n"
    text += "  ('ОШИБКА: ' + $_.Exception.Message) | Out-File -FilePath $log -Encoding utf8\r\n}\r\n"
    with io.open(script, "w", encoding="utf-8-sig", newline="") as f:
        f.write(text)

    cmd = ("Start-Process powershell -Verb RunAs -WindowStyle Hidden "
           "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',%s" % _ps_quote(script))
    out = _run(["powershell", "-NoProfile", "-Command", cmd], timeout=40)
    # Русская Windows пишет «Операция была отменена пользователем»
    low = out.lower()
    if any(w in low for w in ("отклон", "отмен", "denied", "cancel")):
        return False, "Запрос администратора отклонён"

    for _ in range(wait):
        if os.path.isfile(log):
            try:
                # utf-8-sig: Out-File в PowerShell 5.1 пишет BOM, и с ним
                # «ОШИБКА» в начале не узнавалась - сбой шёл как успех
                result = io.open(log, encoding="utf-8-sig", errors="replace").read().strip()
            except OSError:
                result = ""
            if result:
                return not result.startswith("ОШИБКА"), result
        time.sleep(1)
    return False, "Ответа не дождались за %d с" % wait


def install_service(folder, strategy, mode=None):
    """Ставит службу с выбранной стратегией.

    Команду собираем сами: она посимвольно сверена с той, что пишет
    service.bat (7467 знаков, совпало полностью).
    """
    if mode is None:
        mode = game_filter(folder)
    binpath, err = service_command(folder, strategy, mode)
    if err:
        return False, err
    ensure_user_lists(folder)
    name = strategy[:-4] if strategy.lower().endswith(".bat") else strategy
    previous = current_strategy()

    body = (
        "  $s = Get-Service zapret -ErrorAction SilentlyContinue\r\n"
        "  if ($s) { Stop-Service zapret -Force -ErrorAction SilentlyContinue\r\n"
        "            & sc.exe delete zapret | Out-Null; Start-Sleep -Seconds 2 }\r\n"
        # Драйвер WinDivert регистрируется по абсолютному пути к .sys.
        # Если его не снести, он останется привязан к прежней папке -
        # и после её удаления система не найдёт файл при следующей загрузке.
        # Уборка драйвера необязательна: её ошибка не должна ронять установку
        r"  try { Stop-Service WinDivert -Force -ErrorAction SilentlyContinue;"
        r" & sc.exe delete WinDivert 2>$null | Out-Null; Start-Sleep -Seconds 2 } catch { }" + CRLF +
        "  New-Service -Name 'zapret' -BinaryPathName %s -DisplayName 'zapret'"
        " -StartupType Automatic -ErrorAction Stop | Out-Null\r\n"
        r"  New-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret'"
        " -Name 'zapret-discord-youtube' -Value %s -PropertyType String -Force | Out-Null\r\n"
        "  Start-Service zapret -ErrorAction SilentlyContinue" + CRLF +
        "  Start-Sleep -Seconds 2" + CRLF +
        "  $ok = Get-Service zapret -ErrorAction SilentlyContinue" + CRLF +
        "  if (-not $ok -or $ok.Status -ne 'Running') { Start-Service zapret -ErrorAction Stop }" + CRLF +
        "  ('OK: служба поставлена, стратегия ' + %s) | Out-File -FilePath $log -Encoding utf8\r\n"
    ) % (_ps_quote(binpath), _ps_quote(name), _ps_quote(name))
    ok, msg = _run_elevated(body)
    try:
        import dpi_api
        dpi_api.record_install(previous, strategy, ok, msg)
    except Exception:
        pass
    return ok, msg


# Чем проверяем - тем же, чем официальный тест zapret: его список лежит
# в utils/targets.txt и обновляется вместе с zapret. Этот - на случай,
# если файла нет (старая сборка или его удалили руками).
#
# Раньше проверка шла по трём «закрытым» адресам, из которых instagram и
# linkedin zapret не касаются вовсе - они закрыты по IP и ходят через
# туннель. Работал один discord, и у девяти стратегий выходил равный
# счёт 1 из 3. Хуже того, стратегия, ломавшая YouTube, получала тот же
# балл, что и рабочая: адреса, которые открыты и без zapret, не смотрели.
DEFAULT_TARGETS = [
    ("DiscordMain", "https://discord.com"),
    ("DiscordGateway", "https://gateway.discord.gg"),
    ("DiscordCDN", "https://cdn.discordapp.com"),
    ("DiscordUpdates", "https://updates.discord.com"),
    ("YouTubeWeb", "https://www.youtube.com"),
    ("YouTubeShort", "https://youtu.be"),
    ("YouTubeImage", "https://i.ytimg.com"),
    ("YouTubeVideoRedirect", "https://redirector.googlevideo.com"),
    ("GoogleMain", "https://www.google.com"),
    ("GoogleGstatic", "https://www.gstatic.com"),
    ("CloudflareWeb", "https://www.cloudflare.com"),
    ("CloudflareCDN", "https://cdnjs.cloudflare.com"),
]


def probe_targets(folder):
    """[(имя, адрес)] из utils/targets.txt; строки PING: пропускаем."""
    path = os.path.join(folder, "utils", "targets.txt")
    found = []
    try:
        text = io.open(path, encoding="utf-8-sig", errors="replace").read()
    except OSError:
        text = ""
    for line in text.splitlines():
        m = re.match(r'\s*(\w+)\s*=\s*"(https?://[^"\s]+)"', line)
        if m:
            found.append((m.group(1), m.group(2)))
    import checks
    patterns = checks.pinned_patterns(storage.load())
    return [(n, u) for n, u in (found or DEFAULT_TARGETS) if not checks.skip_direct_probe(u, patterns)]


def _autopick_progress(prog_file, total):
    """(сделано, всего, подпись) по строкам, которые пишет autopick.ps1.

    0|без zapret|20/36   - замер без zapret
    1|имя|36/36          - первый круг, по строке на стратегию
    T|6                  - сколько равных пойдут во второй круг
    2|имя|24/24          - второй круг
    """
    try:
        with io.open(prog_file, encoding="utf-8-sig", errors="replace") as f:
            rows = [r.strip().split("|") for r in f if r.strip()]
    except OSError:
        return 0, total, ""
    first = [r for r in rows if r[0] == "1" and len(r) == 3]
    second = [r for r in rows if r[0] == "2" and len(r) == 3]
    extra = [r for r in rows if r[0] == "T" and len(r) == 2 and r[1].isdigit()]
    if extra:
        total += int(extra[-1][1])
    done = len(first) + len(second)
    if second or extra:
        last = second[-1] if second else None
        text = "второй круг, равные качают страницы целиком: %d из %s" % (
            len(second), extra[-1][1] if extra else "?")
        if last:
            text += " - %s %s" % (last[1], last[2])
    elif first:
        text = "%d из %d - %s: %s" % (len(first), total, first[-1][1], first[-1][2])
    elif rows:
        text = "без zapret открывается %s, начинаю перебор" % rows[-1][-1]
    else:
        text = "останавливаю службу и замеряю, что открыто без zapret"
    return done, total, text


def autopick(folder, mode=None, wait=1500, source="manual"):
    """Перебирает комплектные стратегии и ставит ту, что работает здесь.

    Зачем вообще: стратегия зависит не от приложения, а от провайдера и
    домашнего роутера конечного человека. Подделки, на которых построено
    большинство комплектных стратегий, гасятся прямо в локалке роутерами
    с аппаратным NAT - у автора всё работает, у человека ничего, и никто
    не понимает почему. Перебирать 22 варианта руками человек не станет.

    Сам перебор - в helpers/autopick.ps1, там же объяснено, чем он лучше
    официального теста. Замер и установка победителя идут внутри одного
    запроса прав, иначе UAC вылезал бы дважды.
    """
    if mode is None:
        mode = game_filter(folder)
    names = strategies(folder)
    if not names:
        return False, "В папке zapret нет ни одной стратегии general*.bat"

    plan = []
    for name in names:
        binpath, err = service_command(folder, name, mode)
        if err:
            continue
        args, _ = strategy_args(folder, name, mode)
        exe = strategy_exe(folder, name)
        plan.append({
            "name": name[:-4] if name.lower().endswith(".bat") else name,
            "file": name,
            "exe": exe,
            "args": args,
            "binpath": binpath,
        })
    if not plan:
        return False, "Ни одна стратегия не разобралась в команду winws"

    helper = os.path.join(storage.RES_DIR, "helpers", "autopick.ps1")
    if not os.path.isfile(helper):
        return False, "В сборке нет helpers/autopick.ps1"

    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    plan_file = os.path.join(temp, "zapret-autopick.json")
    report = os.path.join(temp, "zapret-autopick.txt")
    prog_file = os.path.join(temp, "zapret-autopick.progress")
    script = os.path.join(temp, "zapret-autopick.ps1")
    for stale in (prog_file, report):
        if os.path.isfile(stale):
            try:
                os.remove(stale)
            except OSError:
                pass
    # Копия рядом с планом: скрипт из распакованного exe живёт во временной
    # папке PyInstaller, и если панель закроют посреди подбора, та исчезнет
    # вместе с ним.
    shutil.copyfile(helper, script)
    targets = probe_targets(folder)
    if not targets:
        return False, "Нет адресов для прямой проверки с текущими закреплениями"
    with io.open(plan_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({"exe": plan[0]["exe"],
                            "targets": [{"name": n, "url": u} for n, u in targets],
                            "report": report,
                            "progress": prog_file,
                            "plan": plan}, ensure_ascii=False))

    ensure_user_lists(folder)
    previous = current_strategy()
    body = "  & %s -Plan %s -Log $log\r\n" % (_ps_quote(script), _ps_quote(plan_file))

    # Полоса в окне. Перебор занимает минуты, и без неё человек видит
    # только застывшее «Работаю…»: непонятно, идёт подбор или подвисло.
    import threading
    stop = threading.Event()

    def watch():
        progress.start("Подбираю стратегию", len(plan), unit="count")
        while not stop.is_set():
            done, total, text = _autopick_progress(prog_file, len(plan))
            progress.update(done=done, total=total, text=text)
            time.sleep(0.6)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        ok, msg = _run_elevated(body, wait=wait)
    finally:
        stop.set()
        watcher.join(timeout=2)
        progress.finish()
    # История подборов и пауза автоподбора (dpi_api). Сбой записи не мешает ответу
    try:
        import dpi_api
        dpi_api.record_pick(previous, ok, msg, source)
    except Exception:
        pass
    return ok, msg


def autopick_report():
    """Последняя таблица подбора - её показываем в окне."""
    path = os.path.join(os.environ.get("TEMP", "C:/Windows/Temp"),
                        "zapret-autopick.txt")
    if not os.path.isfile(path):
        return ""
    try:
        # utf-8-sig: PowerShell 5.1 пишет файл с BOM, и без этого в начале
        # отчёта стоял невидимый символ - он уезжал в буфер при копировании.
        return io.open(path, encoding="utf-8-sig", errors="replace").read().strip()
    except OSError:
        return ""


def remove_service(folder=None):
    body = (
        "  Stop-Service zapret -Force -ErrorAction SilentlyContinue\r\n"
        "  & sc.exe delete zapret | Out-Null\r\n"
        "  Start-Sleep -Seconds 1\r\n"
        # Драйвер снимаем тоже: пока он загружен, bin/WinDivert64.sys
        # занят и распаковка обновления падает на нём
        r"  try { Stop-Service WinDivert -Force -ErrorAction SilentlyContinue;"
        r" & sc.exe delete WinDivert 2>$null | Out-Null } catch { }" + CRLF +
        "  'OK: служба удалена' | Out-File -FilePath $log -Encoding utf8\r\n"
    )
    return _run_elevated(body, wait=40)

def run_tests(folder):
    """Открывает окно официальной проверки стратегий.

    Сама проверка при стоящей службе zapret не запускается - требует снять
    её руками. Человек снимал, проверял - и оставался без zapret вовсе:
    вернуть службу было некому, а Discord и YouTube молча отваливались.
    Поэтому окно открываем из админского скрипта, который снимает службу
    перед проверкой и ставит её обратно, как только окно закроют.

    Путь к скрипту берём в кавычки: в нём пробел («test zapret.ps1»), а
    Start-Process в PowerShell 5.1 склеивает аргументы, не заключая их
    в кавычки, - и powershell искал файл «...\\utils\\test».
    """
    script = os.path.join(folder, "utils", "test zapret.ps1")
    if not os.path.isfile(script):
        return False, "Не найден " + script
    body = (
        r"  $key = 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret'" + CRLF +
        "  $k = Get-ItemProperty $key -ErrorAction SilentlyContinue" + CRLF +
        "  $img = ''; $name = ''" + CRLF +
        "  if ($k) { $img = [string]$k.ImagePath; $name = [string]$k.'zapret-discord-youtube' }" + CRLF +
        "  if (Get-Service zapret -ErrorAction SilentlyContinue) {" + CRLF +
        "    Stop-Service zapret -Force -ErrorAction SilentlyContinue" + CRLF +
        "    & sc.exe delete zapret | Out-Null" + CRLF +
        "    Start-Sleep -Seconds 2" + CRLF +
        "  }" + CRLF +
        "  'OK: окно проверки открыто' | Out-File -FilePath $log -Encoding utf8" + CRLF +
        "  Start-Process powershell -Wait -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',"
        + _ps_quote('"' + script + '"') + CRLF +
        "  if ($img -and -not (Get-Service zapret -ErrorAction SilentlyContinue)) {" + CRLF +
        "    New-Service -Name 'zapret' -BinaryPathName $img -DisplayName 'zapret'"
        " -StartupType Automatic -ErrorAction Stop | Out-Null" + CRLF +
        "    if ($name) { New-ItemProperty -Path $key -Name 'zapret-discord-youtube'"
        " -Value $name -PropertyType String -Force | Out-Null }" + CRLF +
        "    Start-Service zapret -ErrorAction SilentlyContinue" + CRLF +
        "  }" + CRLF
    )
    ok, msg = _run_elevated(body, wait=60)
    if not ok:
        return False, msg
    return True, ("Окно проверки открыто, она идёт несколько минут. Службу zapret "
                  "на это время снял - когда закроешь окно, она вернётся сама")


def open_manager(folder):
    """Открыть родное меню service.bat - запасной путь, если автоматика подведёт."""
    if not os.path.isfile(os.path.join(folder, "service.bat")):
        return False, "service.bat не найден"
    cmd = ("Start-Process -FilePath '%s' -Verb RunAs" %
           os.path.join(folder, "service.bat"))
    _run(["powershell", "-NoProfile", "-Command", cmd], timeout=40)
    return True, "Открыл меню zapret отдельным окном"


def status():
    folder = installed_dir()
    running_from = service_dir()
    return {
        "folder": folder,
        "service_folder": running_from,
        "same_folder": (not running_from) or os.path.normcase(running_from.rstrip(SEP[0]))
                       == os.path.normcase(folder.rstrip(SEP[0])),
        "version": version_of(folder),
        "service": service_state(),
        "strategy": current_strategy(),
        "strategies": strategies(folder),
        "game_filter": game_filter(folder) if folder else "off",
        "game_filter_applied": game_filter_applied(),
        "bundle": bool(bundled_zip()),
        "bundle_version": bundled_version(),
        "managed_dir": MANAGED_DIR,
        "tunnel_port": tunnel_port(),
    }


# ---------- сборка команды службы ----------

def game_ports(mode):
    """Порты игрового фильтра: (общий, tcp, udp).

    12 - это порт-заглушка, которым Flowseal гасит правило. Диапазон
    1024-65535 означает «фильтр включён».
    """
    full = "1024-65535"
    off = "12"
    if mode == "all":
        return full, full, full
    if mode == "tcp":
        return full, full, off
    if mode == "udp":
        return full, off, full
    return off, off, off


def _cmd_unescape(text):
    """Снимает экранирование ^ так же, как cmd при запуске .bat.

    В FAKE TLS AUTO стоит --dpi-desync-fake-tls=^! - cmd отдаёт winws
    просто «!» (стандартная подделка). Мы передавали «^!» буквально, winws
    искал файл с таким именем и сразу падал: в подборе эта стратегия
    значилась «winws упал», а поставленная службой не работала бы вовсе.
    Внутри кавычек ^ у cmd - обычный символ, там не трогаем.
    """
    out, quoted, i = [], False, 0
    while i < len(text):
        c = text[i]
        if c == '"':
            quoted = not quoted
        elif c == "^" and not quoted and i + 1 < len(text):
            i += 1
            c = text[i]
        out.append(c)
        i += 1
    return "".join(out)


_YOUTUBE_WS_MODES = {
    "ws-fake": (
        "--lua-desync=fake:blob=gz:tcp_seq=-10000:tcp_ack=-66000:ip_id=zero:repeats=5 "
        "--lua-desync=multidisorder:pos=1,midsld:ip_id=zero",
        "--blob=gz:0x00000000",
    ),
    "ws-disorder": (
        "--lua-desync=multidisorder:pos=1,midsld-1:ip_id=zero",
        "",
    ),
    "ws-disorder2": (
        "--lua-desync=multidisorder:pos=1,sld+2,midsld+2,endhost-3:ip_id=zero",
        "",
    ),
}


def youtube_ws(folder):
    """Параметры YouTube WS для zapret 2.0: (options, profile).

    Повторяет логику :youtube_ws_status из service.bat: без файла настроек
    включается ws-disorder.
    """
    path = os.path.join(folder, "utils", "youtube_ws.enabled")
    mode = "ws-disorder"
    if os.path.isfile(path):
        mode = "disabled"
        try:
            text = io.open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            text = ""
        for raw in text.splitlines():
            m = re.match(r"^\s*mode=([a-z][a-z0-9-]*)\s*$", raw, re.I)
            if m:
                mode = m.group(1).lower()
    if mode not in _YOUTUBE_WS_MODES:
        return "", ""
    actions, extra = _YOUTUBE_WS_MODES[mode]
    opts = ('--wf-tcp-empty=1 --ipcache-hostname=1 '
            '--lua-init=@"..\\lua\\wssize-compensate.lua" '
            '--lua-init=@"..\\lua\\wssize-retry.lua"')
    if extra:
        opts += " " + extra
    profile = ("--name=GooglevideoWS --filter-tcp=443 --hostlist-domains=googlevideo.com "
               "--payload=all --in-range=-s1 --lua-desync=wssize_first_retry "
               "--lua-desync=wssize_compensate --in-range=x "
               "--lua-desync=wssize:wsize=1:scale=1 --payload=tls_client_hello %s --new"
               % actions)
    return opts, profile


def _read_strategy(folder, strategy):
    path = os.path.join(folder, strategy)
    if not os.path.isfile(path):
        return "", "Файл стратегии не найден"
    try:
        return io.open(path, encoding="utf-8", errors="replace").read(), ""
    except OSError as e:
        return "", str(e)


def _strategy_engine(text):
    """Определяет исполняемый файл стратегии: winws2.exe (zapret 2.x) или winws.exe (1.x)."""
    for raw in text.splitlines():
        low = raw.lstrip().lower()
        if not low.startswith("start"):
            continue
        if "winws2.exe" in low:
            return "winws2.exe"
        if "winws.exe" in low:
            return "winws.exe"
    return ""


def strategy_exe(folder, strategy):
    """Полный путь к winws.exe или winws2.exe для выбранной стратегии."""
    sep = chr(92)
    text, err = _read_strategy(folder, strategy)
    engine = _strategy_engine(text) if not err else ""
    if not engine:
        v2 = os.path.join(folder, "bin", "winws2.exe")
        engine = "winws2.exe" if os.path.isfile(v2) else "winws.exe"
    return folder + sep + "bin" + sep + engine


def _strategy_args_v2(folder, text, mode):
    """Разбор стратегии zapret 2.x (winws2.exe).

    Повторяет :service_install из service.bat 2.0: --chdir, относительные пути
    .\\ / ..\\lists\\ / ..\\lua\\, подстановка %YoutubeWS*% и сохранение знаков =.
    """
    parts = ["--chdir"]
    capture = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if capture == 0 and line.lower().startswith("start "):
            m = re.search(r"winws2\.exe", line, re.I)
            if m:
                line = line[m.end():]
                if line.startswith('"'):
                    line = line[1:]
                capture = 1
        if capture != 1:
            continue
        if line.endswith("^"):
            line = line[:-1]
        else:
            capture = 2
        line = line.strip()
        if not line:
            continue
        parts.append(line)

    if capture != 2:
        return "", "В файле нет полной строки запуска winws2.exe"

    full, tcp, udp = game_ports(mode)
    yt_opts, yt_profile = youtube_ws(folder)
    out = []
    for part in parts:
        part = _cmd_unescape(part)
        part = part.replace("%BIN%", ".\\")
        part = part.replace("%LISTS%", "..\\lists\\")
        part = part.replace("%LUA%", "..\\lua\\")
        part = part.replace("%GameFilterTCP%", tcp)
        part = part.replace("%GameFilterUDP%", udp)
        part = part.replace("%GameFilter%", full)
        part = part.replace("%YoutubeWSOptions%", yt_opts)
        part = part.replace("%YoutubeWSProfile%", yt_profile)
        part = re.sub(r" {2,}", " ", part).strip()
        if part:
            out.append(part)
    return " ".join(out).strip(), ""


def strategy_args(folder, strategy, mode):
    """Аргументы winws.exe / winws2.exe из выбранного general*.bat.

    Для zapret 1.x (winws.exe): склеить строки по ^, развернуть
    %BIN%/%LISTS%/%GameFilter*% и заменить первый = в --опция=значение на пробел.
    Для zapret 2.x (winws2.exe): см. _strategy_args_v2.
    """
    text, err = _read_strategy(folder, strategy)
    if err:
        return "", err

    engine = _strategy_engine(text)
    if engine == "winws2.exe":
        return _strategy_args_v2(folder, text, mode)
    if not engine:
        return "", "В файле нет строки запуска winws.exe или winws2.exe"

    # склеиваем переносы ^ в одну строку
    text = re.sub(r"\^\s*\r?\n\s*", " ", text)
    line = ""
    for raw in text.splitlines():
        if "winws.exe" in raw and raw.lstrip().lower().startswith("start"):
            line = raw
            break
    if not line:
        return "", "В файле нет строки запуска winws.exe или winws2.exe"

    args = line.split("winws.exe", 1)[1]
    if args.startswith('"'):
        args = args[1:]
    args = _cmd_unescape(args)

    sep = chr(92)
    full, tcp, udp = game_ports(mode)
    args = args.replace("%BIN%", folder + sep + "bin" + sep)
    args = args.replace("%LISTS%", folder + sep + "lists" + sep)
    args = args.replace("%GameFilterTCP%", tcp)
    args = args.replace("%GameFilterUDP%", udp)
    args = args.replace("%GameFilter%", full)

    out = []
    for token in args.split(" "):
        if token.startswith("--") and "=" in token:
            name, value = token.split("=", 1)
            out.append(name + " " + value)
        else:
            out.append(token)
    return " ".join(out).strip(), ""


def service_command(folder, strategy, mode):
    """Полная строка binPath для sc create / New-Service."""
    args, err = strategy_args(folder, strategy, mode)
    if err:
        return "", err
    exe = strategy_exe(folder, strategy)
    return '"%s" %s' % (exe, args), ""

# ---------- вшитый архив ----------

def _content_length(url):
    args = [CURL, "-sIL", "--max-time", "60", "--noproxy", "*", url]
    out = _run(args, timeout=90)
    size = 0
    for line in out.splitlines():
        if line.lower().startswith("content-length:"):
            digits = line.split(":", 1)[1].strip()
            if digits.isdigit():
                size = int(digits)
    return size


def bundled_zip():
    path = os.path.join(storage.RES_DIR, "payload", "zapret.zip")
    return path if os.path.isfile(path) else ""


def bundled_version():
    path = os.path.join(storage.RES_DIR, "payload", "zapret-version.txt")
    if not os.path.isfile(path):
        return ""
    try:
        return io.open(path, encoding="utf-8").read().strip()
    except OSError:
        return ""


def install_from_bundle(dest=MANAGED_DIR):
    """Разворачивает zapret из архива внутри exe, без сети.

    Нужен для первого запуска на машине, где интернета может не быть
    вовсе или GitHub закрыт. Кнопка обновления тянет свежий с GitHub.
    """
    src = bundled_zip()
    if not src:
        return False, "В сборке нет вшитого zapret"
    progress.start("Распаковываю zapret", os.path.getsize(src))
    progress.update(done=os.path.getsize(src) // 2, text="читаю архив")
    ok, msg = _unpack(src, dest)
    progress.finish()
    if not ok:
        return False, msg
    return True, "zapret %s развёрнут из сборки" % (bundled_version() or "")



# ---------- полный перебор стратегий ----------

_test_state = {"running": False, "best": "", "error": "", "log": ""}


def test_state():
    return dict(_test_state)


def _parse_best(folder, out_file):
    """Ищем рекомендацию: сначала в свежем файле результатов, потом в выводе."""
    import re
    results = os.path.join(folder, "utils", "test results")
    newest, newest_time = "", 0
    if os.path.isdir(results):
        for name in os.listdir(results):
            path = os.path.join(results, name)
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                continue
            if stamp > newest_time:
                newest, newest_time = path, stamp
    for path in (newest, out_file):
        if not path or not os.path.isfile(path):
            continue
        try:
            text = io.open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        m = re.search(r"Best (?:strategy|config):\s*(.+?)\s*$", text, re.M)
        if m:
            return m.group(1).strip()
    return ""


def _watch_test(out_file, total, stop):
    """Тянет прогресс из вывода: скрипт печатает [7/22] general (ALT7).bat."""
    import re
    seen = 0
    while not stop.is_set():
        try:
            text = io.open(out_file, encoding="utf-8", errors="replace").read()
        except OSError:
            text = ""
        found = re.findall(r"\[(\d+)/(\d+)\]\s*(.+?)\s*$", text, re.M)
        if found:
            num, whole, name = found[-1]
            seen = int(num)
            progress.update(done=seen, total=int(whole),
                            text="сейчас " + name)
        time.sleep(1.0)
    return seen


def _write_strategy_map(folder, mode):
    """Заранее считает команду службы для каждой стратегии.

    Нужно, чтобы установка прошла в том же поднятом окне, что и перебор:
    иначе второй запрос прав приходит через десять минут, когда человек
    уже не смотрит на экран, и подстановка молча не случается.
    """
    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    path = os.path.join(temp, "zapret-strategies.txt")
    lines = []
    for name in strategies(folder):
        cmd, err = service_command(folder, name, mode)
        if not err:
            lines.append(name + TAB + cmd)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(CRLF.join(lines) + CRLF)
    return path


def _run_full_test(folder, restore):
    """Перебор и установка лучшей стратегии - одним запросом прав.

    Тест не работает при установленной службе (она держит WinDivert)
    и требует администратора. Поэтому снятие службы, перебор и установка
    найденной стратегии идут в одном поднятом окне, а прогресс тянем
    из вывода: скрипт печатает [7/22] general (ALT7).bat.
    """
    import threading as _th
    temp = os.environ.get("TEMP", "C:/Windows/Temp")
    out_file = os.path.join(temp, "zapret-test-out.txt")
    answers = os.path.join(temp, "zapret-test-in.txt")
    helper = os.path.join(temp, "zapret-test-run.cmd")
    finish = os.path.join(temp, "zapret-test-finish.ps1")
    done_log = os.path.join(temp, "zapret-test-done.txt")
    script = os.path.join(folder, "utils", "test zapret.ps1")

    try:
        _test_state.update({"running": True, "best": "", "error": "", "log": out_file})
        total = len(strategies(folder))
        progress.start("Готовлю проверку стратегий", total)

        mode = game_filter(folder)
        table = _write_strategy_map(folder, mode)
        ensure_user_lists(folder)

        with io.open(answers, "w", encoding="ascii", newline="") as f:
            f.write("1" + CRLF + "1" + CRLF)
        for path in (out_file, done_log):
            try:
                os.remove(path)
            except OSError:
                pass
        # Скрипт, который добьёт дело после перебора: прочитает отчёт,
        # найдёт рекомендацию и поставит службу. Права у него уже есть.
        tail = [
            "$results = " + _ps_quote(os.path.join(folder, "utils", "test results")),
            "$newest = Get-ChildItem $results -Filter *.txt -ErrorAction SilentlyContinue |",
            "  Sort-Object LastWriteTime -Descending | Select-Object -First 1",
            "if (-not $newest) { 'ОШИБКА: отчёта нет' | Out-File " + _ps_quote(done_log) + " -Encoding utf8; exit }",
            "$m = Select-String -Path $newest.FullName -Pattern 'Best strategy:' | Select-Object -Last 1",
            "if (-not $m) { 'ОШИБКА: рекомендации нет' | Out-File " + _ps_quote(done_log) + " -Encoding utf8; exit }",
            "$best = ($m.Line -split 'Best strategy:')[1].Trim()",
            "$rows = Get-Content " + _ps_quote(table) + " -Encoding UTF8",
            "$line = $rows | Where-Object { $_.StartsWith($best + [char]9) } | Select-Object -First 1",
            "if (-not $line) { ('ОШИБКА: нет команды для ' + $best) | Out-File " + _ps_quote(done_log) + " -Encoding utf8; exit }",
            "$bin = $line.Substring($best.Length + 1)",
            "try {",
            "  Stop-Service zapret -Force -ErrorAction SilentlyContinue",
            "  & sc.exe delete zapret 2>$null | Out-Null",
            "  try { Stop-Service WinDivert -Force -ErrorAction SilentlyContinue; & sc.exe delete WinDivert 2>$null | Out-Null } catch { }",
            "  Start-Sleep -Seconds 2",
            "  New-Service -Name 'zapret' -BinaryPathName $bin -DisplayName 'zapret' -StartupType Automatic -ErrorAction Stop | Out-Null",
            "  $short = $best -replace '.bat$',''",
            r"  New-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret' -Name 'zapret-discord-youtube' -Value $short -PropertyType String -Force | Out-Null",
            "  Start-Service zapret -ErrorAction SilentlyContinue",
            "  Start-Sleep -Seconds 2",
            "  $s = Get-Service zapret -ErrorAction SilentlyContinue",
            "  if (-not $s -or $s.Status -ne 'Running') { Start-Service zapret -ErrorAction Stop }",
            "  ('OK: ' + $best) | Out-File " + _ps_quote(done_log) + " -Encoding utf8",
            "} catch {",
            "  ('ОШИБКА: ' + $_.Exception.Message) | Out-File " + _ps_quote(done_log) + " -Encoding utf8",
            "}",
        ]
        with io.open(finish, "w", encoding="utf-8-sig", newline="") as f:
            f.write(CRLF.join(tail) + CRLF)

        body = [
            "@echo off",
            'cd /d "' + folder + '"',
            "sc stop zapret >nul 2>&1",
            "sc delete zapret >nul 2>&1",
            "ping -n 3 127.0.0.1 >nul",
            'powershell -NoProfile -ExecutionPolicy Bypass -File "' + script + '" < "' + answers + '" > "' + out_file + '" 2>&1',
            'powershell -NoProfile -ExecutionPolicy Bypass -File "' + finish + '"',
        ]
        with io.open(helper, "w", encoding="cp866", errors="replace", newline="") as f:
            f.write(CRLF.join(body) + CRLF)

        progress.start("Проверяю стратегии", total)
        progress.update(text="запускаю, подтверди права администратора")
        stop = _th.Event()
        watcher = _th.Thread(target=_watch_test, args=(out_file, total, stop),
                             daemon=True)
        watcher.start()

        cmd = ("$p = Start-Process -FilePath " + _ps_quote(helper) +
               " -Verb RunAs -WindowStyle Hidden -PassThru; "
               "$p.WaitForExit(5400000) | Out-Null")
        out = _run(["powershell", "-NoProfile", "-Command", cmd], timeout=5500)
        stop.set()
        watcher.join(timeout=3)

        if any(w in out.lower() for w in ("отклон", "отмен", "denied", "cancel")):
            _test_state.update({"running": False, "error": "Права не выданы"})
            progress.finish("Проверка не начата: запрос администратора отклонён")
            return

        result = ""
        if os.path.isfile(done_log):
            try:
                result = io.open(done_log, encoding="utf-8-sig", errors="replace").read().strip()
            except OSError:
                result = ""
        best = _parse_best(folder, out_file)
        _test_state["best"] = best
        _test_state["running"] = False

        if result.startswith("OK"):
            progress.finish("Лучшая стратегия: " + best + ", служба поставлена и запущена")
        elif result:
            progress.finish("Перебор закончен (лучшая: " + (best or "?") + "), но " + result)
        else:
            progress.finish("Перебор закончен, лучшая: " + (best or "не определена") +
                            ". Службу поставь кнопкой")
    except Exception as e:
        _test_state.update({"running": False, "error": str(e)})
        progress.finish("Проверка сорвалась: %s" % e)


def start_full_test(folder, restore=True):
    """Запускает перебор в фоне. Возвращает сразу, прогресс идёт в окно."""
    import threading as _th
    if _test_state["running"]:
        return False, "Проверка уже идёт"
    if not os.path.isfile(os.path.join(folder, "utils", "test zapret.ps1")):
        return False, "Не найден скрипт проверки"
    _th.Thread(target=_run_full_test, args=(folder, restore), daemon=True).start()
    return True, ("Проверка запущена. Она перебирает все стратегии и займёт "
                  "несколько минут; Discord и YouTube на это время без zapret")


def verify_staged(stage_dir, strategy="", mode="off", tag=""):
    """Проверяет распакованный zapret во временной папке до остановки службы."""
    ver = tag or version_of(stage_dir) or "?"
    err_msg = ("Данная версия zapret (%s) пока не поддерживается приложением, "
               "прежняя версия оставлена. Скоро добавим поддержку." % ver)
    if not os.path.isfile(os.path.join(stage_dir, "service.bat")):
        return False, err_msg
    avail = strategies(stage_dir)
    if not avail:
        return False, err_msg
    target = strategy if strategy in avail else avail[0]
    cmd, err = service_command(stage_dir, target, mode)
    if err or not cmd or "%" in cmd or "^" in cmd:
        return False, err_msg
    if not os.path.isfile(strategy_exe(stage_dir, target)):
        return False, err_msg
    return True, ""


def _copy_dir_clean(src, dst):
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)


def update_managed(url=None):
    """Безопасное обновление: проверка в staging до снятия службы и откат при сбое."""
    import tempfile

    folder = MANAGED_DIR
    was_strategy = current_strategy()
    had_service = service_state() != "нет"
    mode = game_filter(folder) if os.path.isdir(folder) else "off"

    tag = ""
    if url is None:
        tag, url, name = latest()
        if not tag:
            return False, url

    tmp_zip = os.path.join(os.environ.get("TEMP", "C:/Windows/Temp"), "zapret-download.zip")
    total = _content_length(url)
    code = progress.download_with_progress(
        tmp_zip, total, "Скачиваю zapret " + (tag or ""),
        lambda: _fetch(url, out_file=tmp_zip, timeout=300)).strip()
    if not code.endswith("200"):
        progress.finish()
        return False, "GitHub ответил кодом %s" % (code or "нет ответа")
    if not os.path.isfile(tmp_zip) or os.path.getsize(tmp_zip) < 100000:
        progress.finish()
        return False, "Архив скачался неполным"

    stage_dir = tempfile.mkdtemp(prefix="zpp-zapret-stage-")
    backup_dir = folder + ".bak"
    try:
        ok, msg = _unpack(tmp_zip, stage_dir)
        if not ok:
            progress.finish()
            return False, msg

        want_bat = (was_strategy + ".bat") if was_strategy else ""
        ok, err = verify_staged(stage_dir, want_bat, mode, tag=tag)
        if not ok:
            progress.finish()
            return False, err

        if os.path.isdir(folder):
            try:
                _copy_dir_clean(folder, backup_dir)
            except OSError:
                pass

        if had_service:
            progress.start("Снимаю службу перед обновлением", 0)
            ok, msg = remove_service(folder)
            if not ok:
                shutil.rmtree(backup_dir, ignore_errors=True)
                progress.finish()
                return False, "Не удалось снять службу: " + msg

        ok, msg = _unpack(tmp_zip, folder)
        if not ok:
            if os.path.isdir(backup_dir):
                try:
                    _copy_dir_clean(backup_dir, folder)
                except OSError:
                    pass
            if had_service and was_strategy:
                install_service(folder, was_strategy + ".bat")
            shutil.rmtree(backup_dir, ignore_errors=True)
            progress.finish()
            return False, ("Данная версия zapret (%s) пока не поддерживается приложением — "
                           "выполнен откат на прежнюю рабочую версию. Скоро добавим поддержку."
                           % (tag or "?"))

        tail = ""
        if had_service and was_strategy:
            progress.start("Возвращаю службу", 0)
            avail = strategies(folder)
            target = (was_strategy + ".bat") if (was_strategy + ".bat") in avail else (avail[0] if avail else "")
            ok2, msg2 = install_service(folder, target) if target else (False, "нет стратегий")
            if not ok2:
                if os.path.isdir(backup_dir):
                    try:
                        _copy_dir_clean(backup_dir, folder)
                    except OSError:
                        pass
                    install_service(folder, was_strategy + ".bat")
                shutil.rmtree(backup_dir, ignore_errors=True)
                progress.finish()
                return False, ("Данная версия zapret (%s) пока не поддерживается приложением — "
                               "выполнен откат на прежнюю рабочую версию. Скоро добавим поддержку."
                               % (tag or "?"))
            tail = ". " + msg2

        shutil.rmtree(backup_dir, ignore_errors=True)
        progress.finish()
        return True, msg + tail
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
        try:
            if os.path.isfile(tmp_zip):
                os.remove(tmp_zip)
        except OSError:
            pass

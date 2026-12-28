# -*- coding: utf-8 -*-
"""«Звонки через туннель»: звук и видео FaceTime и других сервисов Apple.

Зачем. Прокси видят только то, что к ним пришло, а браузер шлёт звук и
видео звонка по UDP напрямую на ретрансляторы Apple, мимо любого прокси.
Именно такой UDP ТСПУ и роняет выборочно: звонок соединяется, а потом
картинка рассыпается на пиксели или пропадает звук. Веб-страницу FaceTime
туннель открывает, а сам звонок всё равно идёт напрямую.

Как. Отдельное маленькое ядро Xray с входом TUN создаёт виртуальный
адаптер zpp-calls, а в таблицу маршрутов Windows добавляется одна запись:
сети Apple (17.0.0.0/8) - через этот адаптер. Всё, что туда попало, TCP и
UDP, ядро отдаёт в основное через вход calls-in, а оно - в профиль. Прочий
трафик маршрут не трогает, и в адаптер ничего лишнего не попадает; то,
что всё же попало, ядро выбрасывает.

Проверено на стенде: TCP к facetime.apple.com без всякого прокси ответил
302, UDP-запрос DNS через адаптер пришёл с адреса сервера туннеля.

Подводные камни, найденные на стенде:
  * Xray 26.3.27 не назначает адаптеру адрес и не прописывает маршруты,
    хотя документация обещает, - делает это скрипт.
  * Адаптер без адреса получает 169.254.x.x и начинает рассылать NetBIOS.
    Ядро гнало это в туннель и за полминуты исчерпало UDP-сокеты. Поэтому
    адрес постоянный, IPv6 и NetBIOS на адаптере выключены, а в ядре всё,
    что не к Apple, уходит в blackhole.
  * Маршрут есть, только пока отвечает основное ядро. Иначе весь трафик
    к Apple (iCloud, пуши) уходил бы в пустоту - а так при выключенном
    туннеле он просто идёт напрямую, как без этой функции.

Права администратора нужны один раз - включить и выключить: виртуальный
адаптер без них не создать. Ядро живёт задачей от SYSTEM и поднимается
при загрузке. Его файлы лежат в %ProgramData%\\ZapretPlusPlus\\calls, куда
обычный пользователь писать не может: задача от SYSTEM, исполняющая файлы
из папки пользователя, - готовый способ поднять себе права для любой
программы на машине.
"""

import io
import json
import os
import shutil
import subprocess
import time
import zipfile

import shell
import storage

TASK = "ZapretPlusPlus-calls"
ADAPTER = "zpp-calls"
PREFIXES = ["17.0.0.0/8"]                 # сети Apple, в них ретрансляторы звонков
ADDRESS = "172.19.77.1"
_PROGRAMDATA = os.environ.get("ProgramData") or "C:" + chr(92) + "ProgramData"
CALLS_DIR = os.path.normpath(os.path.join(_PROGRAMDATA, "ZapretPlusPlus", "calls"))
STAGE = os.path.join(storage.DATA_DIR, "calls-stage")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(command, timeout=40):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", shell.PS_UTF8 + command], capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return "ошибка: %s" % e


def _q(text):
    return "'" + text.replace("'", "''") + "'"


# ---------- файлы ----------

def _wintun_from_zip(zip_path, dest):
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            if name.split("/")[-1].lower() == "wintun.dll":
                with z.open(name) as src, io.open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
                return True
    return False


def ensure_wintun():
    """Драйвер виртуального адаптера. Он лежит в том же архиве, что и ядро."""
    import install
    have = os.path.join(storage.XRAY_DIR, "wintun.dll")
    if os.path.isfile(have):
        return True, have
    bundled = install.payload_zip("xray-core.zip")
    if bundled and _wintun_from_zip(bundled, have):
        return True, have
    # Сборка без вшитого ядра: тянем официальный архив Xray целиком
    tag = install.latest_core_tag()
    if not tag:
        return False, "не удалось узнать версию Xray на GitHub"
    tmp = os.path.join(os.environ.get("TEMP", "C:/Windows/Temp"), "xray-wintun.zip")
    url = "https://github.com/%s/releases/download/%s/%s" % (
        install.CORE_REPO, tag, install.CORE_ASSET)
    install._curl(url, out_file=tmp, timeout=300)
    try:
        ok = os.path.isfile(tmp) and _wintun_from_zip(tmp, have)
    except zipfile.BadZipFile:
        ok = False
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return (True, have) if ok else (False, "wintun.dll не скачался")


def tun_config(port):
    log = os.path.join(CALLS_DIR, "calls.log").replace("\\", "/")
    return {
        "log": {"loglevel": "warning", "error": log, "access": "none"},
        "inbounds": [{
            "tag": "calls-tun", "protocol": "tun",
            "settings": {"name": ADAPTER, "desc": "ZapretPlusPlus calls", "mtu": 1400},
        }],
        "outbounds": [
            {"tag": "to-core", "protocol": "socks",
             "settings": {"address": "127.0.0.1", "port": port}},
            {"tag": "drop", "protocol": "blackhole"},
        ],
        "routing": {"rules": [
            {"type": "field", "ip": PREFIXES, "outboundTag": "to-core"},
            # Всё остальное, что попало в адаптер (широковещалки Windows и
            # прочий шум), - в никуда. Иначе оно уходит в туннель пачками.
            {"type": "field", "network": "tcp,udp", "outboundTag": "drop"},
        ]},
    }


RUNNER = r"""# Собран Zapret++, правки затрутся. Запускается задачей от SYSTEM.
# Держит ядро с адаптером и маршрут к сетям Apple - но маршрут только
# пока отвечает основное ядро, иначе трафик к Apple ушёл бы в пустоту.
$ErrorActionPreference = 'Continue'
$dir = __DIR__
$port = __PORT__
$prefixes = @(__PREFIXES__)
$stateFile = Join-Path $dir 'state.txt'
$core = $null; $idx = 0; $routed = $false; $fails = 0; $last = ''; $weak = @()

function Say([string]$text) {
  if ($text -ne $script:last) {
    ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '|' + $text) | Out-File $stateFile -Encoding utf8
    $script:last = $text
  }
}

function Test-Port {
  try {
    $c = New-Object Net.Sockets.TcpClient
    $ok = $c.ConnectAsync('127.0.0.1', $port).Wait(500)
    $c.Close()
    return $ok
  } catch { return $false }
}

# Браузер шлёт звук и видео звонка из сокетов, привязанных к адресу
# сетевой карты. Windows по умолчанию отправляет такой пакет только через
# ту же карту («strong host») - мимо нашего маршрута, прямо в DPI. На
# стенде: обычный сокет - 5 пакетов из 5 в адаптер, привязанный к адресу
# Ethernet - 0 из 5. WeakHostSend на картах разрешает пакету пойти по
# таблице маршрутов, WeakHostReceive на адаптере - принять ответ на адрес
# карты. Только в ActiveStore: после перезагрузки сбрасывается само, а при
# выключении возвращаем ровно то, что меняли (список - в weak.txt).
$weakFile = Join-Path $dir 'weak.txt'
function Set-Weak([bool]$on) {
  if ($on) {
    Set-NetIPInterface -InterfaceIndex $script:idx -AddressFamily IPv4 -WeakHostReceive Enabled -PolicyStore ActiveStore -ErrorAction SilentlyContinue
    $cards = Get-NetIPInterface -AddressFamily IPv4 -ConnectionState Connected -ErrorAction SilentlyContinue |
      Where-Object { $_.ifIndex -ne $script:idx -and $_.InterfaceAlias -notlike 'Loopback*' -and $_.WeakHostSend -ne 'Enabled' }
    foreach ($c in $cards) {
      Set-NetIPInterface -InterfaceIndex $c.ifIndex -AddressFamily IPv4 -WeakHostSend Enabled -PolicyStore ActiveStore -ErrorAction SilentlyContinue
      $script:weak += $c.ifIndex
    }
    if ($cards) { ($script:weak -join ',') | Out-File $weakFile -Encoding ascii }
  } else {
    foreach ($ix in $script:weak) {
      Set-NetIPInterface -InterfaceIndex $ix -AddressFamily IPv4 -WeakHostSend Disabled -PolicyStore ActiveStore -ErrorAction SilentlyContinue
    }
    $script:weak = @()
    Remove-Item $weakFile -Force -ErrorAction SilentlyContinue
  }
}

function Set-Routes([bool]$on) {
  foreach ($pfx in $prefixes) {
    $have = Get-NetRoute -DestinationPrefix $pfx -InterfaceIndex $script:idx -ErrorAction SilentlyContinue
    if ($on -and -not $have) {
      New-NetRoute -DestinationPrefix $pfx -InterfaceIndex $script:idx -NextHop 0.0.0.0 -RouteMetric 1 -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Out-Null
    }
    if (-not $on -and $have) { $have | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue }
  }
  $script:routed = $on
}

function Start-Core {
  $script:core = Start-Process (Join-Path $dir 'xray.exe') -ArgumentList 'run', '-config', (Join-Path $dir 'calls.json') -WorkingDirectory $dir -WindowStyle Hidden -PassThru
  $a = $null
  for ($i = 0; $i -lt 100 -and -not $a; $i++) {
    Start-Sleep -Milliseconds 200
    $a = Get-NetAdapter -Name __ADAPTER__ -ErrorAction SilentlyContinue
  }
  if (-not $a) { return $false }
  # Без адреса адаптер получает 169.254.x.x и сыплет NetBIOS - это шум,
  # который забивает туннель. IPv6 тоже лишний: маршрут только IPv4.
  Disable-NetAdapterBinding -Name __ADAPTER__ -ComponentID ms_tcpip6 -ErrorAction SilentlyContinue
  $nb = 'HKLM:\SYSTEM\CurrentControlSet\Services\NetBT\Parameters\Interfaces\Tcpip_' + $a.InterfaceGuid
  if (Test-Path $nb) { Set-ItemProperty $nb -Name NetbiosOptions -Value 2 -ErrorAction SilentlyContinue }
  New-NetIPAddress -InterfaceIndex $a.ifIndex -IPAddress __ADDRESS__ -PrefixLength 30 -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Out-Null
  $script:idx = $a.ifIndex
  $script:routed = $false
  return $true
}

while ($true) {
  if (Test-Path (Join-Path $dir 'stop.flag')) { break }
  if (-not $core -or $core.HasExited) {
    if ($core) { $fails++ }
    if (-not (Start-Core)) {
      Say 'error|адаптер не создался'
      Start-Sleep -Seconds ([Math]::Min(60, 5 * [Math]::Max(1, $fails)))
      continue
    }
    $fails = 0
  }
  $alive = Test-Port
  if ($alive -ne $routed) {
    Set-Routes $alive
    if (-not $alive) { Set-Weak $false }
  }
  # Каждый круг: ноутбук мог сменить Wi-Fi, и у новой карты настройка своя
  if ($routed) { Set-Weak $true }
  if ($routed) { Say ('on|' + $core.Id) } else { Say ('wait|' + $core.Id) }
  Start-Sleep -Seconds 3
}
Set-Weak $false
if ($core -and -not $core.HasExited) { Stop-Process -Id $core.Id -Force -ErrorAction SilentlyContinue }
Say 'off|'
"""


def runner_text(port):
    text = RUNNER
    for key, value in (("__DIR__", _q(CALLS_DIR)), ("__PORT__", str(int(port))),
                       ("__PREFIXES__", ", ".join(_q(p) for p in PREFIXES)),
                       ("__ADAPTER__", _q(ADAPTER)), ("__ADDRESS__", _q(ADDRESS))):
        text = text.replace(key, value)
    return text


def stage(port):
    """Готовит файлы в папке пользователя; админский скрипт их перенесёт."""
    ok, where = ensure_wintun()
    if not ok:
        return False, where
    if not os.path.isdir(STAGE):
        os.makedirs(STAGE)
    # Своя копия ядра: основное можно обновлять, пока это работает, -
    # иначе замена xray.exe упиралась бы в занятый файл.
    shutil.copyfile(os.path.join(storage.XRAY_DIR, "xray.exe"),
                    os.path.join(STAGE, "xray.exe"))
    shutil.copyfile(where, os.path.join(STAGE, "wintun.dll"))
    with io.open(os.path.join(STAGE, "calls.json"), "w", encoding="utf-8") as f:
        json.dump(tun_config(port), f, ensure_ascii=False, indent=2)
    with io.open(os.path.join(STAGE, "runner.ps1"), "w", encoding="utf-8-sig",
                 newline="\r\n") as f:
        f.write(runner_text(port))
    return True, ""


# ---------- админская часть ----------

def _stop_lines(remove_folder):
    dst = _q(CALLS_DIR)
    lines = [
        "$dst = " + dst,
        "if (Test-Path $dst) { New-Item -ItemType File -Path (Join-Path $dst 'stop.flag') -Force | Out-Null }",
        "Stop-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue" % TASK,
        "Unregister-ScheduledTask -TaskName '%s' -Confirm:$false -ErrorAction SilentlyContinue" % TASK,
        # Даём сценарию выйти самому - он уберёт маршрут и ядро
        "for ($i = 0; $i -lt 20; $i++) { $r = @(Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" |"
        " Where-Object { $_.CommandLine -like ('*' + $dst + '*runner.ps1*') }); if (-not $r) { break }; Start-Sleep -Milliseconds 300 }",
        "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like ('*' + $dst + '*runner.ps1*') } |"
        " ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
        "Get-CimInstance Win32_Process -Filter \"Name='xray.exe'\" | Where-Object { $_.ExecutablePath -eq (Join-Path $dst 'xray.exe') } |"
        " ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
        "Start-Sleep -Milliseconds 800",
        # Если сценарий пришлось гасить силой, он не вернул WeakHostSend
        # на картах - возвращаем по его же списку
        "$wf = Join-Path $dst 'weak.txt'",
        "if (Test-Path $wf) { foreach ($ix in ((Get-Content $wf) -split ',')) { if ($ix.Trim()) {"
        " Set-NetIPInterface -InterfaceIndex ([int]$ix) -AddressFamily IPv4 -WeakHostSend Disabled"
        " -PolicyStore ActiveStore -ErrorAction SilentlyContinue } }; Remove-Item $wf -Force -ErrorAction SilentlyContinue }",
        "foreach ($pfx in @(%s)) { Get-NetRoute -DestinationPrefix $pfx -ErrorAction SilentlyContinue |"
        " Where-Object { $_.InterfaceAlias -eq '%s' } | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue }"
        % (", ".join(_q(p) for p in PREFIXES), ADAPTER),
    ]
    if remove_folder:
        lines.append("if (Test-Path $dst) { Remove-Item -LiteralPath $dst -Recurse -Force -ErrorAction SilentlyContinue }")
    return lines


def admin_enable_lines():
    src = _q(STAGE)
    return _stop_lines(False) + [
        "$src = " + src,
        "New-Item -ItemType Directory -Path $dst -Force | Out-Null",
        # Только SYSTEM и администраторы пишут, остальные читают. Задача от
        # SYSTEM исполняет эти файлы, и папка, куда может писать кто угодно,
        # дала бы любой программе права системы.
        "& icacls $dst /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'"
        " '*S-1-5-32-545:(OI)(CI)RX' | Out-Null",
        "foreach ($f in 'xray.exe', 'wintun.dll', 'calls.json', 'runner.ps1') {"
        " Copy-Item (Join-Path $src $f) (Join-Path $dst $f) -Force -ErrorAction Stop }",
        "Remove-Item (Join-Path $dst 'stop.flag') -Force -ErrorAction SilentlyContinue",
        # Старое «работает» от прошлого запуска приняли бы за свежее
        "Remove-Item (Join-Path $dst 'state.txt') -Force -ErrorAction SilentlyContinue",
        "$act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass"
        " -WindowStyle Hidden -File \"' + (Join-Path $dst 'runner.ps1') + '\"')",
        "$trg = New-ScheduledTaskTrigger -AtStartup",
        "$who = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest",
        # Ноутбук: по умолчанию задачи не стартуют от батареи. Срок работы
        # ноль - иначе через 72 часа планировщик её убьёт.
        "$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries"
        " -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)",
        "Register-ScheduledTask -TaskName '%s' -Action $act -Trigger $trg -Principal $who -Settings $set -Force | Out-Null" % TASK,
        "Start-ScheduledTask -TaskName '%s'" % TASK,
        "$done += 'звонки через туннель включены'",
    ]


def admin_disable_lines():
    return _stop_lines(True) + ["$done += 'звонки через туннель выключены'"]


# ---------- состояние ----------

def state_text():
    try:
        return io.open(os.path.join(CALLS_DIR, "state.txt"), encoding="utf-8-sig",
                       errors="replace").read().strip()
    except OSError:
        return ""


def _adapter_and_route():
    out = _ps("$a = Get-NetAdapter -Name '%s' -ErrorAction SilentlyContinue; "
              "$r = Get-NetRoute -DestinationPrefix '%s' -ErrorAction SilentlyContinue | "
              "Where-Object { $_.InterfaceAlias -eq '%s' }; "
              "'' + [bool]$a + '|' + [bool]$r" % (ADAPTER, PREFIXES[0], ADAPTER))
    adapter, _, route = out.partition("|")
    return adapter.strip() == "True", route.strip() == "True"


def status():
    import install
    import xrayconf
    data = storage.load()
    raw = state_text()
    when, _, rest = raw.partition("|")
    mode, _, extra = rest.partition("|")
    # Окно спрашивает раз в 30 секунд. Пока звонки не включали ни разу
    # (ни отметки, ни файла состояния), адаптера и маршрута нет заведомо -
    # PowerShell ради этого не запускаем. Иначе - не чаще раза в минуту.
    if not data.get("calls_tunnel") and not raw:
        adapter, routed = False, False
    else:
        adapter, routed = install.cached("calls_net", 60, _adapter_and_route)
    chosen = xrayconf.calls_profile(data)
    return {
        "enabled": bool(data.get("calls_tunnel")),
        "adapter": adapter,
        "routed": routed,
        "mode": mode,                        # on / wait / error / off
        "detail": extra,
        "updated": when,
        "profile": chosen["name"] if chosen else "",
        "prefixes": PREFIXES,
    }


def _set_calls(on):
    """Отметка «звонки включены» в profiles.json, под общим замком.

    Пишем в свежие данные, а не в копию, прочитанную до долгой подготовки
    драйвера: иначе правки, сделанные в окне за это время, пропали бы.
    """
    with storage.edit() as data:
        data["calls_tunnel"] = bool(on)
    return data


def _apply_main(data):
    """Пересобрать основной конфиг и перезапустить ядро - вход calls-in
    появляется и исчезает вместе с функцией."""
    import install
    import xrayconf
    ok, msg = xrayconf.apply(data)
    if not ok:
        return False, msg
    if data.get("disabled"):
        return True, ""                  # выключенное приложение не поднимаем
    return install.restart()


def enable():
    import install
    import xrayconf
    data = storage.load()
    chosen = xrayconf.calls_profile(data)
    if not chosen:
        return False, "Нет ни одного рабочего профиля - звонкам некуда идти"

    # Сначала всё, что может не получиться без последствий: драйвер и файлы
    ok, why = stage(data.get("calls_port") or 10817)
    if not ok:
        return False, "Не подготовлено: " + why

    data = _set_calls(True)
    ok, msg = _apply_main(data)
    if not ok:
        data = _set_calls(False)
        _apply_main(data)
        return False, "Основное ядро не поднялось со входом для звонков: " + msg

    ok, done = install._run_admin(admin_enable_lines(), "zpp-calls-on", empty="")
    if not ok:
        data = _set_calls(False)
        _apply_main(data)
        return False, "Не включено: " + done

    mode = wait_state()
    if mode == "on":
        return True, ("Звонки через туннель включены: трафик к сетям Apple, "
                      "включая звук и видео, идёт через профиль «%s»" % chosen["name"])
    if mode == "wait":
        return True, ("Звонки через туннель включены, но основное ядро не отвечает - "
                      "пока приложение выключено, звонки идут напрямую")
    return False, ("Задача запущена, но ядро звонков не отчиталось. "
                   "Смотри %s" % os.path.join(CALLS_DIR, "calls.log"))


def disable():
    import install
    ok, done = install._run_admin(admin_disable_lines(), "zpp-calls-off", empty="")
    if not ok:
        return False, "Не выключено: " + done
    data = _set_calls(False)
    _apply_main(data)
    return True, "Звонки через туннель выключены, трафик к Apple снова идёт напрямую"


def wait_state(want=("on", "wait"), seconds=25):
    for _ in range(int(seconds * 2)):
        raw = state_text()
        mode = raw.partition("|")[2].partition("|")[0]
        if mode in want:
            return mode
        time.sleep(0.5)
    return ""

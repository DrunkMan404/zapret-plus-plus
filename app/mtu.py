# -*- coding: utf-8 -*-
"""Поиск настоящего MTU до интернета и починка адаптера.

Зачем это вообще. Windows ставит адаптеру 1500 и считает, что так и есть.
Но между машиной и интернетом почти всегда что-то стоит: PPPoE у
провайдера (1492), туннель до вышестоящего оператора (1480), VPN
провайдера. Если по дороге пакет больше не проходит, положено получить
ICMP «нужна фрагментация» и уменьшить размер. Этот ICMP режут примерно
везде, и вместо честной ошибки получается чёрная дыра: мелкие пакеты
ходят, крупные исчезают.

Наружу это выглядит издевательски: пинг идёт, DNS отвечает, страница
начинает грузиться и виснет. У TLS первый же ответ сервера - сертификат,
а он крупный, поэтому рвётся именно рукопожатие. Разница с настоящей
блокировкой неразличима на глаз.

Меряем сами: ping -f запрещает фрагментацию, и двоичным поиском находим
самый крупный пакет, который доходит. Проверено на машине автора -
адаптер говорил 1500, на деле 1480.
"""

import os
import re
import subprocess

import shell

# Три цели вместо одной: любая может резать ICMP или просто не отвечать,
# и тогда одиночный зонд соврал бы про чёрную дыру на ровном месте.
TARGETS = ["8.8.8.8", "1.1.1.1", "9.9.9.9"]
# 28 = 20 байт заголовка IP + 8 байт ICMP. Payload 1472 даёт пакет 1500.
OVERHEAD = 28
MAX_PAYLOAD = 1472
MIN_PAYLOAD = 1200
# Ниже этого не опускаемся: 1280 - минимум, гарантированный для IPv6,
# и ниже начинаются собственные неприятности.
FLOOR = 1280


def _ping(payload, target, tries=3):
    """Доходит ли пакет такого размера без фрагментации.

    Три попытки: одиночная потеря на загруженном канале иначе выглядела
    бы как «пакет не проходит», и поиск уехал бы вниз на пустом месте.
    TTL= ищем в выводе потому, что код возврата у ping врёт, а текст
    сообщений переведён и зависит от языка системы.
    """
    for _ in range(tries):
        try:
            r = subprocess.run(
                ["ping", "-f", "-l", str(payload), "-n", "1", "-w", "2500", target],
                capture_output=True, text=True, errors="replace", timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            continue
        if "TTL=" in (r.stdout or ""):
            return True
    return False


def path_mtu(targets=None):
    """Настоящий MTU до интернета или 0, если измерить не вышло."""
    found = []
    for target in (targets or TARGETS):
        if not _ping(MIN_PAYLOAD, target, tries=2):
            continue                       # цель недоступна, к MTU отношения нет
        if _ping(MAX_PAYLOAD, target, tries=2):
            found.append(MAX_PAYLOAD + OVERHEAD)
            continue
        lo, hi = MIN_PAYLOAD, MAX_PAYLOAD + 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if _ping(mid, target):
                lo = mid
            else:
                hi = mid
        found.append(lo + OVERHEAD)
    if not found:
        return 0
    # Берём меньшее: маршрут у целей разный, а нам нужен тот размер,
    # который пройдёт везде.
    return min(found)


# Виртуальные адаптеры VPN. MTU им менять бесполезно: его выставляет своя
# программа и вернёт обратно, а беда с чёрной дырой живёт на настоящей
# карте под ними. Если трафик сейчас идёт через такой адаптер, мерить MTU
# нужно без него. Адаптеры виртуальных машин сюда не входят: внешний
# коммутатор Hyper-V бывает настоящим выходом в интернет.
TUNNEL = re.compile(r"wintun|tap-|tap |wireguard|tunnel|\btun\b"
                    r"|hamachi|radmin|zerotier|tailscale|openvpn|sing-?box|happ|xray", re.I)


def egress():
    """Адаптер, через который Windows отправит пакет в интернет.

    Раньше брали маршрут 0.0.0.0/0 с наименьшей метрикой маршрута. Но
    Windows складывает её с метрикой интерфейса, а VPN в режиме TUN
    ставят маршруты 0.0.0.0/1 и 128.0.0.0/1 - и выбор расходился с тем,
    куда на самом деле уходят пакеты. Find-NetRoute спрашивает у самой
    Windows.

    Возвращает {index, name, mtu, desc, tunnel} или пустой словарь.
    """
    ps = (shell.PS_UTF8 +
          "$f = Find-NetRoute -RemoteIPAddress 8.8.8.8 -ErrorAction SilentlyContinue |"
          " Where-Object { $_.InterfaceIndex } | Select-Object -First 1;"
          " if (-not $f) { $f = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |"
          " Sort-Object RouteMetric | Select-Object -First 1 }"
          " if ($f) { $x = [int]$f.InterfaceIndex;"
          " $i = Get-NetIPInterface -InterfaceIndex $x -AddressFamily IPv4 -ErrorAction SilentlyContinue |"
          " Select-Object -First 1;"
          " $a = Get-NetAdapter -InterfaceIndex $x -ErrorAction SilentlyContinue;"
          " \"$x|$($i.NlMtu)|$($i.InterfaceAlias)|$($a.InterfaceDescription)\" }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
    except Exception:
        return {}
    parts = out.split("|", 3)
    if len(parts) < 4 or not parts[0].isdigit():
        return {}
    name, desc = parts[2].strip(), parts[3].strip()
    return {
        "index": int(parts[0]),
        "mtu": int(parts[1]) if parts[1].strip().isdigit() else 0,
        "name": name,
        "desc": desc,
        "tunnel": bool(TUNNEL.search(name + " " + desc)),
    }


def mtu_of(index):
    """NlMtu интерфейса по номеру - прав не нужно."""
    ps = ("(Get-NetIPInterface -InterfaceIndex %d -AddressFamily IPv4"
          " -ErrorAction SilentlyContinue).NlMtu" % int(index))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
    except Exception:
        return 0
    return int(out) if out.isdigit() else 0


def default_interface():
    """(имя адаптера, его MTU) - оставлено для прежних вызовов."""
    e = egress()
    return e.get("name", ""), e.get("mtu", 0)


def status(measured=None):
    """Что показать в окне: где расходятся адаптер и реальность."""
    e = egress()
    info = {
        "interface": e.get("name", ""),
        "index": e.get("index", 0),
        "adapter_mtu": e.get("mtu", 0),
        "path_mtu": 0,
        "need_fix": False,
        "suggest": 0,
    }
    if e.get("tunnel"):
        # Мерить сквозь VPN бессмысленно: ping пойдёт через туннель, а
        # чинить пришлось бы адаптер, которым управляет чужая программа.
        info["text"] = ("Сейчас интернет идёт через виртуальный адаптер «%s» (%s) - это VPN "
                        "или виртуальная машина. Выключи VPN в режиме TUN и измерь снова: "
                        "MTU нужно мерить и чинить у настоящей сетевой карты."
                        % (e["name"], e.get("desc") or "без описания"))
        return info
    path = path_mtu() if measured is None else measured
    info["path_mtu"] = path
    adapter = info["adapter_mtu"]
    if not path or not adapter:
        info["text"] = "Измерить не вышло - цели не отвечают на ping"
        return info
    if path >= adapter:
        info["text"] = "MTU в порядке: адаптер «%s» %d, до интернета проходит %d" % (
            info["interface"], adapter, path)
        return info
    info["need_fix"] = True
    info["suggest"] = max(path, FLOOR)
    info["text"] = (
        "Адаптер «%s» считает MTU равным %d, а на деле до интернета проходит только %d. "
        "Пакеты крупнее исчезают молча: мелкое работает, крупное виснет."
        % (info["interface"], adapter, path))
    return info


def apply(index, value):
    """Ставит MTU адаптеру по его номеру. Нужен администратор.

    По номеру, а не по имени. Имя на русской Windows кириллическое
    («Беспроводная сеть»), и до netsh оно доходило искажённым - MTU на
    ноутбуке «отказывался меняться». Номер от языка не зависит.

    store=persistent, иначе значение слетит при перезагрузке. Если netsh
    не справился, пробуем Set-NetIPInterface. Ответ обоих показываем
    человеку как есть: «команда прошла, но MTU остался» ничего не
    объясняло, и понять, что пошло не так на чужом ноутбуке, было нельзя.
    """
    import install

    try:
        index, value = int(index), int(value)
    except (TypeError, ValueError):
        return False, "Нечего применять"
    if index <= 0:
        return False, "Не выбран адаптер - измерь заново"
    if value < FLOOR or value > 1500:
        return False, "MTU %d вне разумного диапазона" % value

    body = [
        "$n = & netsh interface ipv4 set subinterface %d mtu=%d store=persistent 2>&1 | Out-String"
        % (index, value),
        "$n = $n.Trim(); if ($n) { $done += 'netsh: ' + $n }",
        "$now = (Get-NetIPInterface -InterfaceIndex %d -AddressFamily IPv4).NlMtu" % index,
        "if ($now -ne %d) {" % value,
        "  try { Set-NetIPInterface -InterfaceIndex %d -AddressFamily IPv4 -NlMtuBytes %d"
        " -ErrorAction Stop; $done += 'Set-NetIPInterface: применено' }" % (index, value),
        "  catch { $done += 'Set-NetIPInterface: ' + $_.Exception.Message }",
        "}",
    ]
    ok, done = install._run_admin(body, "zpp-mtu", empty="команда отработала молча")
    if not ok:
        return False, done
    now = mtu_of(index)
    if now == value:
        return True, "MTU адаптера стал %d. Значение сохранится после перезагрузки" % value
    return False, "MTU остался %d. Ответ системы: %s" % (now, done)

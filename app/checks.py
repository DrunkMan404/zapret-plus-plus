# -*- coding: utf-8 -*-
"""Проверки: жив ли туннель, слушают ли порты, что с системным прокси."""

import os
import re
import socket
import subprocess
import time
from urllib.parse import urlsplit

import procinfo
import storage

CURL = os.path.join(os.environ.get("SystemRoot", "C:/Windows"), "System32", "curl.exe")
# Не один адрес, а несколько по очереди. Поймано на живом примере: через
# сервер подписки открывались и instagram, и всё остальное, а api.ipify.org
# молчал - и панель показывала рабочий профиль мёртвым. Один сервис узнать
# свой адрес - слишком тонкая ниточка, чтобы вешать на неё диагноз.
IP_URLS = [
    "https://api.ipify.org",
    "https://ifconfig.me/ip",
    "https://icanhazip.com",
    "https://ipinfo.io/ip",
]


def _run(args, timeout=25):
    try:
        r = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _looks_like_ip(text):
    t = (text or "").strip()
    if not t or len(t) > 45 or "<" in t:
        return ""
    # ipv4 или ipv6 - достаточно грубой проверки, нам важно лишь отличить
    # адрес от страницы с ошибкой, которую сервис мог отдать вместо него
    if t.count(".") == 3 and all(p.isdigit() for p in t.split(".")):
        return t
    if ":" in t and all(c in "0123456789abcdefABCDEF:" for c in t):
        return t
    return ""


def direct_ip():
    # --noproxy "*" убирает переменные окружения. ВАЖНО: этот же флаг
    # отменяет и --socks5-hostname, поэтому у проверок через прокси его нет.
    for url in IP_URLS:
        ip = _looks_like_ip(_run([CURL, "-s", "--max-time", "10",
                                  "--noproxy", "*", url]))
        if ip:
            return ip
    return ""


def through_port(port):
    """(IP, миллисекунды). Пустой IP - туннель не ответил.

    Перебираем сервисы: один может быть недоступен именно с того выхода,
    который сейчас выбран, и это ещё не значит, что туннель мёртв.
    """
    start = time.time()
    for url in IP_URLS:
        ip = _looks_like_ip(_run([CURL, "-s", "--max-time", "15",
                                  "--socks5-hostname", "127.0.0.1:%d" % port,
                                  url]))
        if ip:
            return ip, int((time.time() - start) * 1000)
    return "", int((time.time() - start) * 1000)


def port_open(port, timeout=1.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout):
            return True
    except OSError:
        return False


# Адреса для «есть ли вообще интернет». Голые IP и обычные сокеты: ни DNS,
# ни системный прокси, ни наше ядро в проверке не участвуют, поэтому
# она отвечает на вопрос «провайдер» против «приложение» честно. Три разных
# оператора, чтобы недоступность одного не принималась за обрыв.
NET_TARGETS = [("1.1.1.1", 443), ("8.8.8.8", 443), ("77.88.8.8", 443)]


def internet_up(timeout=2.5):
    """True, если хотя бы до одного внешнего адреса доходит TCP напрямую."""
    import threading
    hit = threading.Event()

    def one(addr):
        try:
            with socket.create_connection(addr, timeout):
                hit.set()
        except OSError:
            pass

    threads = [threading.Thread(target=one, args=(a,), daemon=True)
               for a in NET_TARGETS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 0.5)
        if hit.is_set():
            return True
    return hit.is_set()


def check_profile(profile, direct=None):
    port = profile.get("port")
    if not port_open(port):
        return {"state": "off", "text": "Порт закрыт, примени настройки"}
    ip, ms = through_port(port)
    if not ip:
        return {"state": "dead", "text": "Сервер не отвечает"}
    if direct and ip == direct:
        # трафик вышел под нашим же адресом: сервер жив, но не заворачивает
        return {"state": "leak", "text": "IP совпал с прямым, трафик мимо туннеля",
                "ip": ip, "ms": ms}
    return {"state": "ok", "text": "Работает", "ip": ip, "ms": ms}


def xray_running():
    # Снимок процессов вместо tasklist: окно спрашивает каждые 20 секунд
    return bool(procinfo.processes("xray.exe"))


def system_proxy():
    """Что стоит в системном прокси и не вернулся ли PAC.

    PAC отдельно проверяем в блобе: витрина в реестре может показывать
    одно, а WinINET после перезагрузки восстановит настройки из блоба.
    """
    import winreg
    result = {"enabled": 0, "server": "", "pac": "", "pac_in_blob": False}
    path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            for name, key in (("enabled", "ProxyEnable"), ("server", "ProxyServer"),
                              ("pac", "AutoConfigURL")):
                try:
                    result[name] = winreg.QueryValueEx(k, key)[0]
                except OSError:
                    pass
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path + r"\Connections") as k:
            blob = winreg.QueryValueEx(k, "DefaultConnectionSettings")[0]
            result["pac_in_blob"] = b".pac" in bytes(blob)
    except OSError:
        pass
    return result


def restart_xray():
    """Перезапуск ядра.

    Вся работа в install.restart: он гасит наш процесс сам и поднимает
    заново без прав, а UAC просит единственно тогда, когда ядро держит
    старая задача от SYSTEM. Импорт внутри функции - install импортирует
    checks, и на уровне модуля вышло бы кольцо.
    """
    import install
    try:
        return install.restart()
    except Exception as e:
        return False, str(e)


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")


def pinned_patterns(data):
    return [d for p in data["profiles"] for g in p.get("groups", []) if g.get("pin")
            for d in g.get("domains", [])]


def skip_direct_probe(url, patterns):
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    labels = set(host.split(".")) if host else set()
    for pattern in patterns:
        if pattern.startswith("full:"):
            if host == pattern[5:]:
                return True
        elif pattern.startswith("regexp:"):
            try:
                if re.search(pattern[7:], host):
                    return True
            except re.error:
                return True
        elif pattern.startswith("geosite:"):
            cat = pattern.split(":", 1)[1].split("@", 1)[0].strip().lower()
            if cat and cat in labels:
                return True
            import catalog
            low = pattern.lower()
            for svc in catalog.SERVICES:
                if low in [d.lower() for d in svc["domains"]]:
                    for d in svc["domains"]:
                        dl = d.lower()
                        if ":" in dl:
                            continue
                        if host == dl or host.endswith("." + dl):
                            return True
        elif pattern.startswith("geoip:"):
            if _looks_like_ip(host):
                return True
        else:
            suffix = pattern.removeprefix("domain:")
            if ":" in suffix or host == suffix or host.endswith("." + suffix):
                return True
    return False


def _probe(url, port=None, timeout=15, redirects=True):
    """Код ответа сайта по одному из путей."""
    args = [CURL, "-s", "-o", "NUL", "-w", "%{http_code}", "-A", UA,
            "--max-time", str(timeout)]
    if redirects:
        args.append("-L")
    if port:
        args += ["--socks5-hostname", "127.0.0.1:%d" % port]
    else:
        args += ["--noproxy", "*"]
    args.append(url)
    out = _run(args, timeout=timeout + 15)
    return (out or "000").strip()[-3:]


def domain_of(url):
    d = url.strip().lower()
    if "//" in d:
        d = d.split("//", 1)[1]
    return d.split("/")[0].split("?")[0].strip()


def diagnose(url, port):
    """Нужен ли сайту туннель. Сравниваем два пути одинаковыми запросами.

    Ровно та проверка, которой ловится «страница открылась, а внутри
    пусто»: значим не сам код, а разница между прямым путём и туннелем.
    """
    if not url.strip():
        return {"error": "Пустой адрес"}
    if "//" not in url:
        url = "https://" + url.strip()

    patterns = pinned_patterns(storage.load())
    if skip_direct_probe(url, patterns):
        return {"error": "Прямая проверка этого адреса исключена правилами закрепления"}
    direct = _probe(url, redirects=not patterns)
    tunnel = _probe(url, port, redirects=not patterns) if port else ""

    blocked = direct in ("000", "451")
    refused = direct == "403" and tunnel not in ("000", "451", "403", "")
    good_direct = not blocked and direct != "403"

    if not port:
        verdict = "Нет рабочей влески - сравнить не с чем"
        need = False
    elif blocked and tunnel not in ("000", "451"):
        verdict = "Напрямую закрыт, через туннель открывается - добавляй"
        need = True
    elif refused:
        verdict = "Напрямую отказ по адресу, через туннель отвечает - добавляй"
        need = True
    elif good_direct and direct == tunnel:
        verdict = "Открывается и так, и так - туннель не нужен"
        need = False
    elif good_direct:
        verdict = "Напрямую работает; через туннель ответ другой, туннель не нужен"
        need = False
    else:
        verdict = "Не отвечает ни напрямую, ни через туннель - дело не в блокировке"
        need = False

    return {"url": url, "domain": domain_of(url), "direct": direct,
            "tunnel": tunnel, "need": need, "verdict": verdict}

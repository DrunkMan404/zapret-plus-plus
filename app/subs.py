# -*- coding: utf-8 -*-
"""Подписки: одна ссылка вместо десятка вручную вбитых серверов.

Продавцы VPN отдают по такой ссылке список серверов и служебные заголовки
со сроком и остатком трафика. Формат один и тот же почти у всех: тело -
это base64, внутри строки vless://. Поэтому разбираем и base64, и голый
текст: часть панелей отдаёт список как есть.

Заголовки по стандарту подписок (его придерживаются v2rayN, Happ и прочие):
  Profile-Title            - как назвать подписку в окне
  Subscription-Userinfo    - сколько трафика ушло и когда истекает
  Profile-Update-Interval  - через сколько дней обновлять
"""

import base64
import io
import json
import os
import re
import subprocess
import time
from urllib.parse import unquote

import storage
import vless

CURL = os.path.join(os.environ.get("SystemRoot", "C:/Windows"),
                    "System32", "curl.exe")
# Схемы, которые мы умеем превращать в outbound. Прочие (tuic://,
# wireguard://...) пропускаем, но считаем и называем в сообщении: иначе
# человек видел меньше серверов, чем у продавца, и не понимал почему.
KNOWN = vless.SCHEMES
# Поля подписки, которые меняет refresh(). Только их переносим в свежие
# данные после загрузки - всё прочее за это время мог поменять человек.
REFRESHED = ("servers", "updated", "title", "userinfo", "interval_days", "source")


def _run(args, timeout=60):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "")
    except Exception:
        return ""


def _fetch_once(url, port):
    """(заголовки, тело). Пустое тело - не достучались."""
    args = [CURL, "-sL", "--max-time", "45", "-D", "-"]
    if port:
        args += ["--socks5-hostname", "127.0.0.1:%d" % port]
    else:
        args += ["--noproxy", "*"]
    args.append(url)
    out = _run(args, timeout=70)
    if not out:
        return {}, ""
    # -D - кладёт заголовки перед телом; при редиректах блоков несколько,
    # нас интересует последний
    parts = re.split(r"\r?\n\r?\n", out)
    if len(parts) < 2:
        return {}, out.strip()
    head, body = parts[-2], parts[-1]
    headers = {}
    for line in head.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return headers, body.strip()


def fetch(url):
    """Тянем подписку. Сначала напрямую, потом через туннель.

    Порядок такой же, как у загрузки zapret: на свежей машине туннеля ещё
    нет. Но и обратный случай бывает - домен подписки закрыт провайдером,
    а туннель уже поднят, - поэтому второй заход через порт профиля.
    """
    headers, body = _fetch_once(url, 0)
    if _looks_like_list(body):
        return True, headers, body

    import zapret
    port = zapret.tunnel_port()
    if port:
        headers2, body2 = _fetch_once(url, port)
        if _looks_like_list(body2):
            return True, headers2, body2

    if not body:
        return False, {}, "Подписка не ответила"
    return False, headers, "Подписка ответила, но списка серверов в ответе нет"


def _looks_like_list(body):
    if not body or len(body) < 20:
        return False
    return bool(parse_body(body))


def _decode_maybe_base64(text):
    """Тело подписки как есть или раскодированное из base64."""
    t = "".join(text.split())
    if not t:
        return text
    # base64 бывает и обычный, и url-safe, и без выравнивания
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", t):
        try:
            data = base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
            decoded = data.decode("utf-8", "replace")
            if "://" in decoded:
                return decoded
        except Exception:
            pass
    return text


def split_body(body):
    """Тело подписки -> (ссылки, которые мы умеем; {схема: сколько пропущено})."""
    text = _decode_maybe_base64(body)
    links, skipped = [], {}
    for line in text.splitlines():
        line = line.strip()
        if line.lower().startswith(KNOWN):
            links.append(line)
            continue
        scheme = vless.scheme_of(line)
        # http(s):// в теле - это не сервер, а чья-то ссылка на сайт
        if scheme and scheme not in ("http", "https"):
            skipped[scheme] = skipped.get(scheme, 0) + 1
    return links, skipped


def parse_body(body):
    """Тело подписки -> список ссылок, которые мы умеем."""
    return split_body(body)[0]


def skipped_text(skipped, bad, bad_by=None):
    """«пропущено: tuic 3 - приложение их не понимает, битых ссылок: 2 (vmess 2)»."""
    parts = []
    if skipped:
        parts.append("пропущено: %s - такие ссылки приложение пока не понимает"
                     % ", ".join("%s %d" % (k, skipped[k]) for k in sorted(skipped)))
    if bad:
        by = ""
        if bad_by:
            by = " (%s)" % ", ".join("%s %d" % (k, bad_by[k]) for k in sorted(bad_by))
        parts.append("битых ссылок: %d%s" % (bad, by))
    return ", ".join(parts)


def servers_from(links):
    """Ссылки -> профили серверов. Битые пропускаем, но считаем."""
    out, bad, _ = servers_report(links)
    return out, bad


def servers_report(links):
    """Как servers_from, плюс {схема: сколько битых}: человеку важно знать,
    что отброшено, а не только сколько."""
    out, bad, bad_by = [], 0, {}
    seen = set()
    for link in links:
        try:
            s = vless.parse(link)
        except Exception:
            bad += 1
            scheme = vless.scheme_of(link) or "?"
            bad_by[scheme] = bad_by.get(scheme, 0) + 1
            continue
        # один и тот же сервер в подписке встречается под разными именами;
        # для запасного выхода дубли бесполезны, но и вредными не будут -
        # убираем только полные совпадения ссылки
        if s["link"] in seen:
            continue
        seen.add(s["link"])
        out.append(s)
    return out, bad, bad_by


def _title(headers):
    raw = headers.get("profile-title", "")
    if raw.startswith("base64:"):
        try:
            return base64.b64decode(raw[7:] + "==").decode("utf-8", "replace").strip()
        except Exception:
            return ""
    return unquote(raw).strip()


def _userinfo(headers):
    """Остаток трафика и срок из Subscription-Userinfo.

    Поля идут как upload=0; download=123; total=0; expire=1795736053.
    total=0 означает безлимит, expire=0 - бессрочно; такие не показываем,
    чтобы не пугать человека нулями.
    """
    raw = headers.get("subscription-userinfo", "")
    if not raw:
        return {}
    vals = {}
    for part in raw.replace(",", ";").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip().lower(), v.strip()
            if v.lstrip("-").isdigit():
                vals[k] = int(v)
    info = {}
    used = vals.get("upload", 0) + vals.get("download", 0)
    if used:
        info["used_gb"] = round(used / float(1 << 30), 1)
    if vals.get("total"):
        info["total_gb"] = round(vals["total"] / float(1 << 30), 1)
    if vals.get("expire"):
        info["expire"] = time.strftime("%d.%m.%Y", time.localtime(vals["expire"]))
        info["days_left"] = int((vals["expire"] - time.time()) // 86400)
    return info


def refresh(sub):
    """Обновляет подписку на месте. Возвращает (ок, сообщение).

    Старый список при неудаче не трогаем: подписка могла просто не
    ответить, а остаться без серверов из-за этого - худшее, что может
    случиться с человеком в дороге.
    """
    ok, headers, body = fetch(sub.get("url", ""))
    source = "main"
    if not ok:
        # Основная не ответила - пробуем резервные по порядку. Список
        # серверов при этом заменяется тем, что отдала резервная.
        for backup in sub.get("backup_urls") or []:
            ok, headers, body2 = fetch(backup)
            if ok:
                body, source = body2, "backup"
                break
        if not ok:
            if sub.get("backup_urls"):
                body += " (резервных ссылок: %d - не ответили тоже)" % len(sub["backup_urls"])
            return False, body

    links, skipped = split_body(body)
    servers, bad, bad_by = servers_report(links)
    if not servers:
        why = skipped_text(skipped, bad, bad_by)
        return False, ("В подписке не нашлось ни одного понятного сервера"
                       + (" (%s)" % why if why else ""))

    sub["source"] = source

    sub["servers"] = servers
    sub["updated"] = time.strftime("%Y-%m-%d %H:%M")
    title = _title(headers)
    if title:
        sub["title"] = title
    info = _userinfo(headers)
    if info:
        sub["userinfo"] = info
    interval = headers.get("profile-update-interval", "")
    if interval.strip().isdigit():
        sub["interval_days"] = int(interval.strip())

    msg = "серверов: %d" % len(servers)
    if source == "backup":
        msg += ", основная ссылка не ответила - взята резервная"
    why = skipped_text(skipped, bad, bad_by)
    if why:
        msg += ", " + why
    return True, msg


def fingerprint(server):
    """Отпечаток сервера: host:port. Имя в подписке может остаться, а адрес
    смениться, - закрепление держится за адресом."""
    return "%s:%s" % (str(server.get("host", "")).lower(), server.get("server_port", ""))


def resolve_pin(pool, group):
    """Закрепление группы -> (индекс сервера в пуле или None, состояние).

    Состояния: "" - не закреплена; "ok"; "moved" - имя есть, а адрес другой;
    "missing" - сервера нет; "ambiguous" - старое закрепление по имени, а
    таких имён в пуле несколько. Нарушенное закрепление блокирует маршрут.
    """
    name = (group.get("pin") or "").strip()
    if not name:
        return None, ""
    if group.get("pin_needs_selection"):
        return None, "unresolved"
    fp = (group.get("pin_fp") or "").strip().lower()
    if fp:
        hits = [n for n, s in enumerate(pool) if fingerprint(s) == fp]
        if hits:
            same = [n for n in hits if pool[n].get("name") == name]
            return (same or hits)[0], "ok"
        if any(s.get("name") == name for s in pool):
            return None, "moved"
        return None, "missing"
    hits = [n for n, s in enumerate(pool) if s.get("name") == name]
    if len(hits) == 1:
        return hits[0], "ok"
    return None, ("ambiguous" if hits else "missing")


_PIN_TEXT = {
    "unresolved": "прежний адрес сервера «%s» неизвестен, выберите сервер вручную",
    "moved": "сервер «%s» остался в подписке, но адрес у него другой",
    "missing": "сервера «%s» в подписке больше нет",
    "ambiguous": "серверов с именем «%s» несколько, какой закреплён - неизвестно",
}


def pin_report(data):
    """{id профиля: {id группы: {state, text}}} - только нарушенные закрепления.

    Тексты без адресов и ключей: идут в окно и в уведомления."""
    out = {}
    for p in data.get("profiles", []):
        pool = servers_for(data, p)
        for g in p.get("groups") or []:
            idx, state = resolve_pin(pool, g)
            if state in ("", "ok"):
                continue
            text = "закрепление нарушено: " + _PIN_TEXT[state] % g.get("pin", "")
            out.setdefault(p["id"], {})[g["id"]] = {
                "state": state, "text": text, "group": g.get("name", "")}
    return out


def backfill_pins(data, sub_id, pool):
    """Старые закрепления (только имя) получают отпечаток, пока имя однозначно."""
    for p in data.get("profiles", []):
        if p.get("sub_id") != sub_id:
            continue
        for g in p.get("groups") or []:
            if g.get("pin") and not g.get("pin_fp"):
                idx, state = resolve_pin(pool, g)
                if state == "ok":
                    g["pin_fp"] = fingerprint(pool[idx])


def refresh_stored(sub_ids=None, only_stale=False):
    """Обновляет подписки из profiles.json и сохраняет. -> [(ок, подпись, сообщение)].

    Загрузка идёт без замка: два запроса curl по 70 секунд держать весь
    файл нельзя. Поэтому качаем в копию, а потом под замком перечитываем
    свежие данные и переносим в них только список серверов и служебные
    поля. Раньше данные целиком держались в памяти до двух минут и потом
    записывались поверх - всё, что человек успел поменять, пропадало.
    """
    import copy
    with storage.LOCK:
        data = storage.load()
        todo = [copy.deepcopy(s) for s in data.get("subscriptions", [])
                if (sub_ids is None or s.get("id") in sub_ids)
                and (not only_stale or stale(s))]
    results, fresh = [], []
    ids_of = {n: sub.get("id") for n, sub in enumerate(todo)}
    for sub in todo:
        ok, msg = refresh(sub)
        results.append((ok, sub.get("title") or sub.get("id"), msg))
        if ok:
            fresh.append(sub)
    if fresh:
        warn = {}
        with storage.edit() as data:
            for sub in fresh:
                target = find(data, sub.get("id"))
                # Подписку могли убрать, пока она грузилась, - не воскрешаем
                if target is not None:
                    # Отпечатки закреплений снимаем со СТАРОГО списка: после
                    # замены имя уже могло указывать на другой адрес
                    backfill_pins(data, target["id"], target.get("servers") or [])
                    for key in REFRESHED:
                        if key in sub:
                            target[key] = sub[key]
                    bad = [r["group"] for pid, groups in pin_report(data).items()
                           if (storage.find(data, pid) or {}).get("sub_id") == target["id"]
                           for r in groups.values()]
                    if bad:
                        warn[sub.get("id")] = bad
        for i, (ok, title, msg) in enumerate(results):
            bad = warn.get(ids_of.get(i))
            if ok and bad:
                results[i] = (ok, title, msg + "; закрепление нарушено у групп: " + ", ".join(bad))
    return results


def stale(sub):
    """Пора ли обновлять. По умолчанию раз в сутки."""
    days = sub.get("interval_days") or 1
    stamp = sub.get("updated", "")
    if not stamp:
        return True
    try:
        when = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M"))
    except ValueError:
        return True
    return (time.time() - when) > days * 86400


def find(data, sub_id):
    for s in data.get("subscriptions", []):
        if s.get("id") == sub_id:
            return s
    return None


def next_id(data):
    used = set(s.get("id") for s in data.get("subscriptions", []))
    n = 1
    while ("s%d" % n) in used:
        n += 1
    return "s%d" % n


def servers_for(data, profile):
    """Серверы, между которыми профиль может переключаться.

    Профиль на подписке берёт её список; обычный профиль с одной ссылкой
    остаётся сам себе пулом из одного элемента. pick - имена серверов,
    которыми человек сузил выбор; пустой список означает «все».
    """
    sub_id = profile.get("sub_id")
    if sub_id:
        sub = find(data, sub_id)
        if sub:
            servers = sub.get("servers") or []
            # Дополнительные подписки профиля: их серверы идут следом за
            # основными, повторы (тот же host:port и протокол) отбрасываем
            for extra_id in profile.get("extra_sub_ids") or []:
                extra = find(data, extra_id)
                if extra and extra_id != sub_id:
                    have = set((fingerprint(x), x.get("protocol")) for x in servers)
                    servers = servers + [x for x in (extra.get("servers") or [])
                                         if (fingerprint(x), x.get("protocol")) not in have]
            pick = profile.get("pick") or []
            if pick:
                chosen = [s for s in servers if s.get("name") in pick]
                if chosen:
                    return chosen
            return servers
    if profile.get("link"):
        return [profile]
    return []

# -*- coding: utf-8 -*-
"""API «Группы 5» (интерфейс и удобство): сводка трафика и быстрое добавление сайта.

В server.py подключено одним ветвлением: `/api/ui/...` целиком уходит сюда.
Ничего здесь не запускает процессов (окно опрашивает сводку раз в полминуты,
см. «Опрос окна не должен запускать процессы» в docs/decisions.md).
"""

import json
import re
import secrets
import time
import urllib.request

import catalog
import checks
import storage
import xrayconf

GET_PATHS = ("/api/ui/traffic",)
POST_PATHS = ("/api/ui/quickadd", "/api/ui/group")

# Имя узла или geosite/geoip-правило; ровно то, что вправе лежать в группе
_HOST = re.compile(r"^[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9_])?$")
_SRV = re.compile(r"^(?P<pid>.+)-srv-\d+$")


# ---------- сводка трафика ----------

def fetch_stats(port):
    """Счётчики выходов из служебного порта xray: {tag: {uplink, downlink}}.
    Нет ответа или xray без счётчиков - None."""
    try:
        url = "http://127.0.0.1:%d/debug/vars" % port
        with urllib.request.urlopen(url, timeout=1.5) as r:
            stats = json.loads(r.read().decode("utf-8")).get("stats")
    except Exception:
        return None
    out = stats.get("outbound") if isinstance(stats, dict) else None
    return out if isinstance(out, dict) else None


def _num(v):
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def summarize(data, outbound):
    """Сколько прошло через туннель: по профилям и мимо него.

    Счётчики xray живут с запуска ядра. Выход профиля называется `p1`, а при
    подписке с несколькими серверами - `p1-srv-N`: складываем всех в профиль.
    Разбить по группам доменов xray не умеет: группа - это правило, а считает
    он выходы. Группы профиля перечислены, чтобы было видно, что в него входит.
    """
    outbound = outbound or {}
    names = {p["id"]: p for p in data.get("profiles", [])}
    rows = {}
    direct = {"up": 0, "down": 0}
    for tag, v in outbound.items():
        if not isinstance(v, dict):
            continue
        up, down = _num(v.get("uplink")), _num(v.get("downlink"))
        if tag == "direct":
            direct = {"up": up, "down": down}
            continue
        m = _SRV.match(tag)
        pid = m.group("pid") if m else tag
        if pid not in names:
            continue
        row = rows.setdefault(pid, {"up": 0, "down": 0})
        row["up"] += up
        row["down"] += down
    profiles = []
    for pid, row in rows.items():
        p = names[pid]
        profiles.append({
            "id": pid, "name": p.get("name") or pid,
            "groups": [g.get("name", "") for g in p.get("groups", [])],
            "up": row["up"], "down": row["down"], "total": row["up"] + row["down"]})
    profiles.sort(key=lambda r: -r["total"])
    tunnel = sum(r["total"] for r in profiles)
    return {"available": True, "profiles": profiles, "tunnel": tunnel,
            "direct": direct["up"] + direct["down"]}


def traffic(data, fetch=None):
    stats = (fetch or fetch_stats)(xrayconf.metrics_port(data))
    if stats is None:
        return {"available": False, "profiles": [], "tunnel": 0, "direct": 0}
    return summarize(data, stats)


# ---------- быстрое добавление сайта ----------

def clean_domain(text):
    """Домен из того, что вставил человек: адрес, ссылка, с www и портом.
    Не домен (пробелы, IP, мусор) - пустая строка."""
    d = checks.domain_of(text or "")
    d = d.split("@")[-1].split(":")[0].strip(".")
    if d.startswith("www."):
        d = d[4:]
    if "." not in d or not _HOST.match(d) or re.match(r"^[\d.]+$", d):
        return ""
    return d


def _target(data):
    """Профиль, через который сравнивали и куда добавлять: первый рабочий с доменами,
    иначе первый включённый (пустому профилю тоже можно завести первый домен)."""
    for p in data.get("profiles", []):
        if p.get("enabled", True) and storage.profile_domains(p):
            return p
    for p in data.get("profiles", []):
        if p.get("enabled", True):
            return p
    return None


def quickadd(body, diagnose=checks.diagnose):
    """Вставил адрес -> проверили -> добавили в группу каталога.

    Без `force` добавляется только то, чему туннель нужен. Иначе ответ
    `added: false` с вердиктом, и окно спрашивает, добавлять ли всё равно.
    """
    domain = clean_domain(body.get("url", ""))
    if not domain:
        return 400, {"error": "Не похоже на адрес сайта: нужен вид example.com"}
    name = body.get("group", "")
    if not isinstance(name, str) or len(name.strip()) > 80:
        return 400, {"error": "Название группы — до 80 символов"}
    data = storage.load()
    prof = _target(data)
    if not prof:
        return 400, {"error": "Сначала добавь подписку или ссылку сервера"}
    for g in prof.get("groups", []):
        if domain in g["domains"]:
            return 200, {"domain": domain, "added": False, "already": True,
                         "group": g["name"], "need": None,
                         "verdict": "Уже в группе «%s»" % g["name"]}
    port = prof["port"] if storage.profile_domains(prof) else 0
    res = diagnose(domain, port)
    if res.get("error"):
        return 400, {"error": res["error"]}
    need = bool(res.get("need"))
    out = {"domain": domain, "need": need, "verdict": res.get("verdict", ""),
           "direct": res.get("direct", ""), "tunnel": res.get("tunnel", ""),
           "added": False, "already": False}
    if not (need or body.get("force")):
        service = catalog.match(domain)
        out["auto_group"] = service["name"] if service else catalog.OTHER_NAME
        out["group"] = name.strip() or out["auto_group"]
        return 200, out
    with storage.edit() as fresh:
        p = storage.find(fresh, prof["id"])
        if not p:
            return 404, {"error": "Профиль не найден"}
        group, ok = storage.add_domain(p, domain, name.strip() or None)
    out["added"] = bool(ok)
    out["group"] = group["name"] if group else ""
    out["catalog"] = bool(catalog.match(domain))
    return 200, out


# ---------- вход из server.py ----------

# Квитанции живут только в этой панели. Показываем кнопку 10 с, оставляем запас
# на доставку запроса. Доступ к квитанциям и файлу — под одним замком.
_undo = {}


def domain_action(action, body):
    with storage.LOCK:
        now = time.monotonic()
        for key in list(_undo):
            if _undo[key][0] < now:
                del _undo[key]
        record = None
        if action == "undo":
            token = body.get("token")
            record = _undo.get(token) if isinstance(token, str) else None
            if not record:
                return 409, {"error": "Время отмены истекло"}
            _, pid, original, domain, index, position = record
        else:
            pid, domain = body.get("id"), body.get("domain")
        with storage.edit() as data:
            profile = storage.find(data, pid)
            if not profile:
                return 404, {"error": "Профиль не найден"}
            groups = profile["groups"]
            owner = next((g for g in groups if domain in g["domains"]), None)
            if record:
                if owner:
                    return 409, {"error": "Домен уже добавлен в группу «%s»" % owner["name"]}
                group = storage.group_by_name(profile, original["name"])
                if not group:
                    group = storage._new_group(profile, original["name"], original["color"])
                    new_id = group["id"]
                    groups.remove(group)
                    group.update(original)
                    if storage.find_group(profile, original["id"]):
                        group["id"] = new_id
                    groups.insert(position, group)
                group["domains"].insert(index, domain)
            else:
                if not owner or owner["id"] != body.get("source"):
                    return 409, {"error": "Расположение домена изменилось"}
                if action == "transfer":
                    dest = storage.find_group(profile, body.get("target"))
                    if not dest or dest is owner:
                        return 409, {"error": "Проверьте группу назначения"}
                    dest["domains"].append(domain)
                index = owner["domains"].index(domain)
                position = groups.index(owner)
                original = {k: v for k, v in owner.items() if k != "domains"}
                owner["domains"].remove(domain)
                if not owner["domains"]:
                    groups.remove(owner)
        if action == "remove":
            token = secrets.token_urlsafe(18)
            _undo[token] = (now + 15, pid, original, domain, index, position)
            return 200, {"token": token}
        if record:
            del _undo[body["token"]]
        return 200, {"ok": True}


def handle(method, path, body):
    """(код, ответ) или None, если путь не наш."""
    if method == "GET" and path == "/api/ui/traffic":
        return 200, traffic(storage.load())
    if method == "POST" and path == "/api/ui/group":
        name = body.get("group")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            return 400, {"error": "Название группы — от 1 до 80 символов"}
        with storage.edit() as data:
            profile = _target(data)
            if not profile:
                return 400, {"error": "Сначала добавь подписку или ссылку сервера"}
            name = name.strip()
            if not storage.group_by_name(profile, name):
                storage._new_group(profile, name, None)
        return 200, {"ok": True}
    if method == "POST" and path == "/api/ui/quickadd":
        return quickadd(body)
    return None

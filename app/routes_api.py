# -*- coding: utf-8 -*-
"""API вкладки «Маршруты»: состояние серверов, неприменённые правки, экспорт/импорт групп.

В server.py подключён одним ветвлением: `/api/routes/...` целиком уходит сюда.
Ничего здесь не запускает процессов - окно опрашивает это раз в полминуты
(см. «Опрос окна не должен запускать процессы» в docs/decisions.md).
"""

import io
import json
import re
import urllib.request

import catalog
import storage
import subs
import xrayconf

FORMAT = "zapretpp-groups"
VERSION = 1
MAX_GROUPS = 300
MAX_DOMAINS = 20000
UNKNOWN = 99999999            # так observatory помечает «ответа не было»

_HOST = re.compile(r"^[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9_])?$")
_GEO = re.compile(r"^(geosite|geoip):[a-z0-9@!._-]{1,100}$")


# ---------- что в xray отличается от настроек ----------

def _on_disk():
    try:
        with io.open(xrayconf.CONFIG, encoding="utf-8") as f:
            text = "".join(l for l in f if not l.lstrip().startswith("//"))
        return json.loads(text)
    except (OSError, ValueError):
        return None


def pending(data):
    """Настройки изменились после последнего «Применить»: config.json на диске
    не совпадает с тем, что собралось бы сейчас."""
    disk = _on_disk()
    expected = json.loads(json.dumps(xrayconf.build(data)))
    if disk == expected:
        return False
    # Порядок правил важен. Порядок доменов внутри одного правила — нет.
    for cfg in (disk, expected):
        if not isinstance(cfg, dict) or not isinstance(cfg.get("routing"), dict):
            return True
        rules = cfg["routing"].get("rules")
        if not isinstance(rules, list):
            return True
        for rule in rules:
            if not isinstance(rule, dict):
                return True
            for field in ("domain", "ip"):
                if field in rule:
                    values = rule[field]
                    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                        return True
                    values.sort()
    return disk != expected


# ---------- какой сервер жив ----------

def fetch_vars(port):
    """Результаты observatory из служебного порта xray. Нет ответа - None."""
    try:
        url = "http://127.0.0.1:%d/debug/vars" % port
        with urllib.request.urlopen(url, timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8")).get("observatory") or {}
    except Exception:
        return None


def servers_status(data, observatory):
    """Профиль -> {current, servers, dead, total}. Только профили, у которых
    есть из чего выбирать (балансировщик), по тем же правилам, что и xrayconf."""
    cfg = xrayconf.build(data)
    out = {}
    for bal in cfg.get("routing", {}).get("balancers", []):
        pid = bal["tag"]
        profile = storage.find(data, pid)
        pool = subs.servers_for(data, profile) if profile else []
        pinned = {}
        shared = []
        for group in profile.get("groups", []):
            idx, _ = subs.resolve_pin(pool, group)
            item = {"name": group["name"], "domains": group.get("domains", [])}
            if not group.get("pin"):
                shared.append(item)
            elif idx is not None:
                pinned.setdefault(idx, []).append(item)
        rows = []
        for n, srv in enumerate(pool):
            e = observatory.get("%s-srv-%d" % (pid, n))
            delay = int(e.get("delay") or 0) if e else 0
            alive = bool(e and e.get("alive") and 0 < delay < UNKNOWN)
            rows.append({"name": srv.get("name", ""),
                         "groups": pinned.get(n, []),
                         "last_try": (e or {}).get("last_try_time") or None,
                         "alive": alive if e else None,    # None - ещё не проверялся
                         "delay": delay if alive else None})
        live = [r for r in rows if r["alive"]]
        best = min(live, key=lambda r: r["delay"]) if live else None
        out[pid] = {
            "current": {"name": best["name"], "delay": best["delay"]} if best else None,
            "servers": rows, "shared": shared,
            "dead": sum(1 for r in rows if r["alive"] is False),
            "total": len(rows),
        }
    return out


def status(data=None):
    data = data or storage.load()
    stale = pending(data)
    result = {"pending": stale, "available": False, "profiles": {}}
    # Пока настройки не применены, номера серверов в работающем xray могут
    # не совпадать с текущими профилями - лучше промолчать, чем назвать чужой.
    if stale:
        return result
    obs = fetch_vars(xrayconf.metrics_port(data))
    if obs is None:
        return result
    result["available"] = True
    result["profiles"] = servers_status(data, obs)
    return result


# ---------- экспорт и импорт групп ----------

def export_groups(profile):
    """Только имя, цвет и домены. Ни ссылок, ни ключей, ни закрепления за
    сервером (имя сервера - из подписки, на другой машине его нет)."""
    return {
        "format": FORMAT,
        "version": VERSION,
        "groups": [{"name": g["name"], "color": g.get("color", ""),
                    "domains": list(g.get("domains", []))}
                   for g in profile.get("groups", [])],
    }


def _show(d):
    """Значение для сообщения об ошибке: ссылки и пароли не повторяем."""
    d = str(d)
    return "<ссылка>" if ("://" in d or "@" in d) else repr(d[:40])


def _check_domain(d):
    return isinstance(d, str) and (bool(_HOST.match(d)) or bool(_GEO.match(d)))


def validate_import(payload):
    """Возвращает список ошибок; пусто - формат верный. Строго: лишний ключ
    (link, uuid, key...) - тоже ошибка, чтобы секреты не доезжали молча."""
    errors = []
    if not isinstance(payload, dict):
        return ["ожидался объект JSON"]
    extra = sorted(set(payload) - {"format", "version", "groups"})
    if payload.get("format") != FORMAT:
        errors.append("это не файл групп Zapret++ (format != %s)" % FORMAT)
    if payload.get("version") != VERSION:
        errors.append("неизвестная версия формата: %r" % (payload.get("version"),))
    if extra:
        errors.append("лишние поля: %s" % ", ".join(str(k)[:30] for k in extra[:5]))
    groups = payload.get("groups")
    if not isinstance(groups, list):
        return errors + ["нет списка groups"]
    if len(groups) > MAX_GROUPS:
        errors.append("групп больше %d" % MAX_GROUPS)
        return errors
    total = 0
    for i, g in enumerate(groups, 1):
        where = "группа %d" % i
        if not isinstance(g, dict):
            errors.append("%s: ожидался объект" % where)
            continue
        extra = sorted(set(g) - {"name", "color", "domains"})
        if extra:
            errors.append("%s: лишние поля %s" % (where, ", ".join(str(k)[:30] for k in extra[:5])))
        name = g.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80 \
                or any(ord(c) < 32 for c in name):
            errors.append("%s: некорректное имя" % where)
        elif "://" in name:
            errors.append("%s: в имени ссылка" % where)
        color = g.get("color", "")
        if color not in ("", None) and color not in catalog.COLORS:
            errors.append("%s: неизвестный цвет" % where)
        domains = g.get("domains")
        if not isinstance(domains, list):
            errors.append("%s: нет списка domains" % where)
            continue
        total += len(domains)
        if total > MAX_DOMAINS:
            errors.append("доменов больше %d" % MAX_DOMAINS)
            break
        bad = [d for d in domains if not _check_domain(d)]
        if bad:
            shown = ", ".join(_show(d) for d in bad[:3])
            errors.append("%s: недопустимые домены (%d): %s" % (where, len(bad), shown))
        if len(errors) >= 10:
            break
    return errors


def import_groups(data, profile_id, payload):
    """Слить группы из файла в профиль. Возвращает (код, ответ)."""
    errors = validate_import(payload)
    if errors:
        return 400, {"error": "Файл не подошёл: " + "; ".join(errors[:5])}
    profile = storage.find(data, profile_id)
    if not profile:
        return 404, {"error": "Профиль не найден"}
    added = skipped = 0
    for g in payload["groups"]:
        for d in g["domains"]:
            _, ok = storage.add_domain(profile, d, g["name"].strip(), g.get("color") or None)
            if ok:
                added += 1
            else:
                skipped += 1
    return 200, {"ok": True, "added": added, "skipped": skipped,
                 "message": "Импорт: добавлено доменов %d, уже были %d" % (added, skipped)}


# ---------- вход для server.py ----------

def handle(method, path, body):
    """(код, ответ) для /api/routes/*, либо None, если путь не наш."""
    if method == "GET" and path == "/api/routes/status":
        return 200, status()
    if method != "POST":
        return None
    if path == "/api/routes/export":
        profile = storage.find(storage.load(), body.get("id"))
        if not profile:
            return 404, {"error": "Профиль не найден"}
        return 200, export_groups(profile)
    if path == "/api/routes/import":
        try:
            with storage.edit() as data:
                code, out = import_groups(data, body.get("id"), body.get("data"))
                if code != 200:
                    raise _Refuse(code, out)
            return code, out
        except _Refuse as r:
            return r.code, r.out
    return None


class _Refuse(Exception):
    """Выйти из edit() без записи."""
    def __init__(self, code, out):
        Exception.__init__(self)
        self.code, self.out = code, out

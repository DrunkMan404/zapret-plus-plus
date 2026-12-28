# -*- coding: utf-8 -*-
"""Импорт настроек из Happ и v2rayN: список доменов, серверы, ссылки подписок.

Принимаем текст, который человек вставил или выбрал файлом:
  - Happ: ссылка `happ://routing/add/<base64>` или JSON маршрутизации
    (ключи ProxySites, ProxyIp, DirectSites, ...);
  - v2rayN: JSON набора правил маршрутизации (список объектов с outboundTag и
    domain/ip), `guiNConfig.json` (подписки в subItem) или конфиг xray с routing;
  - просто список ссылок: vless://, vmess://, ... и https://-ссылки подписок.
Базу `guiNDB.db` и зашифрованные `happ://crypt...` не читаем - они уходят в
счётчик «пропущено».

Секреты: тело импорта содержит ссылки с ключами. В журнал пишутся только
числа, в ответ - счётчики и имена, ссылок и адресов в ответе нет.
"""

import base64
import json
import re
from urllib.parse import unquote

import routes_api
import storage
import subs
import vless

MAX_TEXT = 4 * 1024 * 1024
GROUP_NAMES = {"happ": "Импорт из Happ", "v2rayn": "Импорт из v2rayN",
               "text": "Импорт списка"}
_PROXY_TAGS = ("proxy", "proxy1", "proxy2")
_HAPP_KEYS = ("proxysites", "proxyip", "directsites", "directip", "blocksites",
              "blockip", "globalproxy")


def _lower_keys(obj):
    return {str(k).lower(): v for k, v in obj.items()}


def _b64_json(text):
    t = "".join(text.split())
    for fn in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            return json.loads(fn(t + "=" * (-len(t) % 4)).decode("utf-8"))
        except Exception:
            continue
    return None


class Parsed(object):
    def __init__(self):
        self.source = "text"
        self.domains = []
        self.links = []
        self.sub_urls = []
        self.skipped = {}           # причина -> сколько
        self.ignored_rules = 0      # правила «напрямую»/«блок»: нам не нужны

    def skip(self, why, n=1):
        self.skipped[why] = self.skipped.get(why, 0) + n

    def add_domain(self, raw):
        """Одна запись маршрутизации -> домен нашего формата или причина пропуска."""
        d = str(raw or "").strip().lower()
        if not d:
            return
        kind, _, rest = d.partition(":")
        if kind in ("domain", "full", "suffix") and rest:
            d = rest
        elif kind in ("keyword", "regexp", "ext", "ext-domain", "dotless"):
            return self.skip("правила %s:" % kind)
        elif kind in ("geosite", "geoip"):
            if not routes_api._GEO.match(d):
                return self.skip("неверные geosite/geoip")
            return self._put(d)
        if re.match(r"^\d+\.\d+\.\d+\.\d+(/\d+)?$", d) or ":" in d or "/" in d:
            return self.skip("IP-диапазоны и прочее не доменное")
        if not routes_api._check_domain(d):
            return self.skip("неверные домены")
        self._put(d)

    def _put(self, d):
        if d not in self.domains:
            self.domains.append(d)

    def add_rules(self, rules):
        for r in rules:
            if not isinstance(r, dict):
                continue
            r = _lower_keys(r)
            tag = str(r.get("outboundtag") or "").lower()
            if tag not in _PROXY_TAGS:
                self.ignored_rules += 1
                continue
            for d in r.get("domain") or []:
                self.add_domain(d)
            for ip in r.get("ip") or []:
                self.add_domain(ip)

    def add_text(self, text):
        for line in text.replace(",", "\n").splitlines():
            line = line.strip()
            low = line.lower()
            if not line or line.startswith("#"):
                continue
            if low.startswith(vless.SCHEMES):
                self.links.append(line)
            elif low.startswith(("http://", "https://")):
                self.sub_urls.append(line)
            elif vless.scheme_of(line) and "://" in line:
                self.skip("ссылки %s://" % vless.scheme_of(line))
            else:
                self.add_domain(line)

    def add_json(self, obj):
        if isinstance(obj, list):
            self.source = "v2rayn"
            return self.add_rules(obj)
        if not isinstance(obj, dict):
            return self.skip("непонятный JSON")
        low = _lower_keys(obj)
        if any(k in low for k in _HAPP_KEYS):
            self.source = "happ"
            for d in low.get("proxysites") or []:
                self.add_domain(d)
            for d in low.get("proxyip") or []:
                self.add_domain(d)
            self.ignored_rules += sum(1 for k in ("directsites", "directip",
                                                  "blocksites", "blockip") if low.get(k))
            return
        self.source = "v2rayn"
        found = False
        for key in ("subitem", "subitems"):
            if isinstance(low.get(key), list):
                found = True
                for item in low[key]:
                    url = str((_lower_keys(item) if isinstance(item, dict) else {})
                              .get("url") or "").strip()
                    if url.lower().startswith(("http://", "https://")):
                        self.sub_urls.append(url)
        routing = low.get("routing") if isinstance(low.get("routing"), dict) else low
        rules = _lower_keys(routing).get("rules")
        if isinstance(rules, list):
            found = True
            self.add_rules(rules)
        for key in ("routingitems", "routings"):
            if isinstance(low.get(key), list):
                found = True
                for item in low[key]:
                    if isinstance(item, dict):
                        inner = _lower_keys(item).get("ruleset") or _lower_keys(item).get("rules")
                        if isinstance(inner, str):
                            try:
                                inner = json.loads(inner)
                            except ValueError:
                                inner = []
                        self.add_rules(inner or [])
        if not found:
            self.skip("в JSON нет ни правил, ни подписок")


def parse_text(text):
    out = Parsed()
    text = (text or "").strip()
    if len(text) > MAX_TEXT:
        out.skip("слишком большой текст")
        return out
    if not text:
        return out
    if text.lower().startswith("happ://"):
        out.source = "happ"
        m = re.match(r"(?i)happ://routing/(?:onadd|add)/(.+)$", text)
        if not m:
            out.skip("зашифрованные или чужие happ://")
            return out
        payload = m.group(1).strip()
        obj = _b64_json(payload)
        if obj is None:
            try:
                obj = json.loads(unquote(payload))
            except ValueError:
                out.skip("happ:// не раскодировалась")
                return out
        out.add_json(obj)
        return out
    if text[0] in "[{":
        try:
            out.add_json(json.loads(text))
            return out
        except ValueError:
            out.skip("битый JSON")
            return out
    if text.startswith("SQLite format"):
        out.skip("база guiNDB.db (экспортируйте правила JSON или ссылки)")
        return out
    out.add_text(subs._decode_maybe_base64(text) if "\n" not in text.strip() else text)
    return out


def _safe_name(s):
    """Имя для показа. Без имени в ссылке оно равно host:port - адрес сервера
    в ответ не отдаём."""
    name = str(s.get("name", ""))[:60]
    if s.get("host") and str(s["host"]) in name:
        return "(без имени, %s)" % (s.get("protocol") or "vless")
    return name


def summary(parsed, sample=0):
    """Ответ окну: счётчики и имена, ни ссылок, ни адресов."""
    servers, bad, bad_by = subs.servers_report(parsed.links)
    by_proto = {}
    for s in servers:
        proto = s.get("protocol") or "vless"
        by_proto[proto] = by_proto.get(proto, 0) + 1
    skipped = dict(parsed.skipped)
    for scheme, n in bad_by.items():
        skipped["битые ссылки %s://" % scheme] = n
    return {
        "source": parsed.source,
        "domains": len(parsed.domains),
        "servers": len(servers),
        "servers_by_protocol": by_proto,
        "sub_urls": len(parsed.sub_urls),
        "ignored_rules": parsed.ignored_rules,
        "skipped": skipped,
        "skipped_total": sum(skipped.values()),
        "server_names": [_safe_name(s) for s in servers[:20]],
    }


def apply_import(data, profile_id, parsed, add_servers=True):
    """Домены -> группа профиля; серверы -> новые профили. -> (код, ответ).

    Подписки по ссылкам здесь не скачиваем: это сеть и до двух минут, их
    добавляет handle() отдельно, вне замка."""
    profile = storage.find(data, profile_id)
    added = already = 0
    if parsed.domains and not profile:
        return 404, {"error": "Профиль не найден"}
    group = GROUP_NAMES.get(parsed.source, GROUP_NAMES["text"])
    for d in parsed.domains:
        _, ok = storage.add_domain(profile, d, group, None)
        if ok:
            added += 1
        else:
            already += 1
    profiles_added = 0
    if add_servers:
        servers, _, _ = subs.servers_report(parsed.links)
        for s in servers:
            s["id"] = storage.next_id(data)
            s["port"] = storage.free_port(data)
            s["groups"] = []
            s["enabled"] = True
            data["profiles"].append(s)
            profiles_added += 1
    return 200, {"ok": True, "domains_added": added, "domains_existing": already,
                 "profiles_added": profiles_added}


def _add_subscription(url):
    """Подписка по ссылке из импорта. -> (ок, текст без ссылки)."""
    sub = {"id": "", "url": url, "servers": []}
    ok, msg = subs.refresh(sub)
    if not ok:
        return False, msg
    with storage.edit() as data:
        if any(s.get("url") == url for s in data.get("subscriptions", [])):
            return False, "уже добавлена"
        sub["id"] = subs.next_id(data)
        data.setdefault("subscriptions", []).append(sub)
    return True, msg


def handle(path, body):
    text = body.get("text")
    if not isinstance(text, str):
        return 400, {"error": "Нужен текст для импорта"}
    parsed = parse_text(text)
    info = summary(parsed)
    if path == "/api/servers/import-preview":
        return 200, {"ok": True, "preview": info}
    if not (parsed.domains or parsed.links or parsed.sub_urls):
        return 400, {"error": "В тексте нечего импортировать", "preview": info}
    from servers_api import _log, _Refuse
    try:
        with storage.edit() as data:
            code, out = apply_import(data, body.get("profile"), parsed,
                                     add_servers=bool(body.get("servers", True)))
            if code != 200:
                raise _Refuse(code, out)
    except _Refuse as r:
        return r.code, r.out
    notes = []
    subs_ok = 0
    for url in parsed.sub_urls if body.get("subscriptions", True) else []:
        ok, msg = _add_subscription(url)
        if ok:
            subs_ok += 1
        else:
            notes.append("подписка: " + msg)
    out["subscriptions_added"] = subs_ok
    out["preview"] = info
    out["message"] = ("Импорт: доменов добавлено %d (уже были %d), серверов %d, "
                      "подписок %d" % (out["domains_added"], out["domains_existing"],
                                       out["profiles_added"], subs_ok))
    if info["skipped_total"]:
        out["message"] += ", пропущено %d" % info["skipped_total"]
    if notes:
        out["message"] += "; " + "; ".join(notes)
    _log("импорт %s: доменов %d, серверов %d, подписок %d, пропущено %d" % (
        parsed.source, out["domains_added"], out["profiles_added"], subs_ok,
        info["skipped_total"]))
    return 200, out

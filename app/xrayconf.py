# -*- coding: utf-8 -*-
"""Сборка config.json для xray из профилей."""

import io
import json
import os
import shutil
import subprocess
import time

import storage
import subs
import vless

XRAY_EXE = os.path.join(storage.XRAY_DIR, "xray.exe")
CONFIG = storage.XRAY_CONFIG
BACKUP = CONFIG + ".bak"
BACKUP_DIR = os.path.join(storage.XRAY_DIR, "backups")
# Расширение обязано быть .json: xray определяет формат конфига по нему,
# и на config.json.new падал с "Failed to get format".
TMP_CONFIG = os.path.join(storage.XRAY_DIR, "config-new.json")

# Путь берём из storage, а не пишем строкой: на чужой машине папка другая,
# и жёстко вписанный C:/xray/app вводил бы в заблуждение.
HEADER = (
    "// Этот файл собирает приложение из %s\n"
    "// Ручные правки затрутся при следующем «Применить».\n"
    "// Домены и профили правь в окне приложения.\n"
) % storage.APP_DIR


def _sniffing(with_quic):
    dest = ["http", "tls", "quic"] if with_quic else ["http", "tls"]
    # routeOnly: адрес назначения не подменяем, домен нужен только правилам
    return {"enabled": True, "destOverride": dest, "routeOnly": True}


def calls_profile(data, usable=None):
    """Профиль, через который идут «Звонки через туннель».

    Тот, где заведён FaceTime или что-то от Apple, - человек сам решил,
    через какой сервер ему звонить. Иначе первый рабочий профиль.
    """
    candidates = [p for p in data["profiles"] if p.get("enabled", True)
                  and storage.profile_domains(p)
                  and (usable is None or p["id"] in usable)]
    for p in candidates:
        if any("apple" in d or "facetime" in d for d in storage.profile_domains(p)):
            return p
    return candidates[0] if candidates else None


def metrics_port(data):
    return data.get("metrics_port") or storage.DEFAULTS["metrics_port"]


def _domain_rules(entries, target):
    domains, ips = [], []
    for entry in entries:
        d = entry.strip()
        if not d:
            continue
        if d.startswith("geoip:"):
            ips.append(d)
        else:
            domains.append(d if ":" in d else "domain:" + d)
    for field, values in (("domain", domains), ("ip", ips)):
        if values:
            yield {"type": "field", field: values, **target}


def _specific_pin_rules(pinned_rules):
    """Явные имена, которые могут совпасть с чужим родителем или geosite."""
    hosts = {}
    category_targets = set()
    for rule in pinned_rules:
        for pattern in rule.get("domain", []):
            if pattern.startswith(("domain:", "full:")):
                host = pattern.split(":", 1)[1].lower()
                hosts.setdefault(host, []).append((pattern, rule["outboundTag"]))
            elif pattern.startswith("geosite:"):
                category_targets.add(rule["outboundTag"])

    levels = {}
    for host, entries in hosts.items():
        labels = host.split(".")
        targets = {target for _, target in entries}
        has_foreign_parent = any(
            pattern.startswith("domain:") and targets != {target}
            for i in range(1, len(labels))
            for pattern, target in hosts.get(".".join(labels[i:]), [])
        )
        if has_foreign_parent or any(targets != {target} for target in category_targets):
            level = levels.setdefault(len(labels), {})
            for pattern, target in entries:
                level.setdefault(target, []).append(pattern)
    return [[{"type": "field", "domain": patterns, "outboundTag": target}
             for target, patterns in levels[depth].items()]
            for depth in sorted(levels, reverse=True)]


def _app_pin_blocks(pinned_rules, app_targets):
    for rule in pinned_rules:
        others = [tag for tag, target in app_targets.items()
                  if target != rule["outboundTag"] and target != "block"]
        if others:
            yield {**rule, "inboundTag": others, "outboundTag": "block"}


def build(data):
    inbounds = [
        {
            "tag": "socks-in",
            "listen": "127.0.0.1",
            "port": data["socks_port"],
            "protocol": "socks",
            "settings": {"udp": True, "auth": "noauth"},
            "sniffing": _sniffing(True),
        },
        {
            "tag": "http-in",
            "listen": "127.0.0.1",
            "port": data["http_port"],
            "protocol": "http",
            "sniffing": _sniffing(False),
        },
    ]

    # direct первым: если правила поломаются, трафик утечёт напрямую,
    # а не весь скопом в туннель. Проверено на своей шкуре.
    outbounds = [{"tag": "direct", "protocol": "freedom"}]
    rules = [{"type": "field", "ip": ["geoip:private"], "outboundTag": "direct"}]
    domain_rules = []
    balancers = []
    observed = []
    targets = {}                # id профиля -> куда он отправляет трафик

    pinned_rules = []
    app_targets = {}
    for p in data["profiles"]:
        groups = p.get("groups") or []
        pool = subs.servers_for(data, p) if p.get("enabled", True) else []
        tag = p["id"]
        # Собираем защитные правила даже у выключенного профиля и пустой подписки.
        by_server = {}
        for g in groups:
            if not g.get("pin"):
                continue
            idx, _ = subs.resolve_pin(pool, g)
            outbound = "block"
            if idx is not None:
                outbound = tag if len(pool) == 1 else "%s-srv-%d" % (tag, idx)
            if g.get("pin_http_port"):
                app_tag = "pin-http-%d" % g["pin_http_port"]
                inbounds.append({"tag": app_tag, "listen": "127.0.0.1", "port": g["pin_http_port"],
                                 "protocol": "http", "settings": {}})
                app_targets[app_tag] = outbound
            by_server.setdefault(outbound, []).extend(g.get("domains") or [])
        for outbound, domains in by_server.items():
            pinned_rules.extend(_domain_rules(domains, {"outboundTag": outbound}))

        if not pool or not storage.profile_domains(p):
            continue
        if len(pool) == 1:
            # Один сервер - переключаться не между чем, и балансировщик
            # тут только лишняя прослойка. Раскладка остаётся прежней.
            outbounds.append(vless.to_outbound(pool[0], tag))
            target = {"outboundTag": tag}
        else:
            # Суффикс -srv- обязателен: наблюдатель отбирает аутбаунды по
            # началу имени, а вход профиля зовётся p1-in и по префиксу
            # "p1-" попал бы в ту же выборку.
            prefix = "%s-srv-" % tag
            for n, srv in enumerate(pool):
                outbounds.append(vless.to_outbound(srv, "%s%d" % (prefix, n)))
            balancers.append({
                "tag": tag,
                "selector": [prefix],
                "strategy": {"type": "leastPing"},
            })
            observed.append(prefix)
            target = {"balancerTag": tag}
        targets[tag] = target

        # свой вход у каждого профиля: всё, что сюда пришло, уходит в него
        # без разбора доменов
        inbounds.append({
            "tag": tag + "-in",
            "listen": "127.0.0.1",
            "port": p["port"],
            "protocol": "socks",
            "settings": {"udp": True, "auth": "noauth"},
        })
        rule = {"type": "field", "inboundTag": [tag + "-in"]}
        rule.update(target)
        rules.append(rule)

        shared = [d for g in groups if not g.get("pin") for d in g.get("domains") or []]
        domain_rules.extend(_domain_rules(shared, target))

    outbounds.append({"tag": "block", "protocol": "blackhole"})

    # Вход для «Звонков через туннель». Туда отдаёт трафик отдельное ядро
    # с виртуальным адаптером, которое ловит всё, что идёт к сетям Apple, -
    # в том числе UDP со звуком и видео, мимо прокси. Всё пришедшее сюда
    # уходит в профиль без разбора: правило «напрямую» здесь дало бы петлю
    # (напрямую -> снова в адаптер -> снова сюда).
    if data.get("calls_tunnel"):
        chosen = calls_profile(data, targets)
        if chosen:
            inbounds.append({
                "tag": "calls-in",
                "listen": "127.0.0.1",
                "port": data.get("calls_port") or 10817,
                "protocol": "socks",
                "settings": {"udp": True, "auth": "noauth"},
            })
            rule = {"type": "field", "inboundTag": ["calls-in"]}
            rule.update(targets[chosen["id"]])
            rules.append(rule)

    # Закрепления важнее private/direct, входов профилей и общих правил.
    specific_pins = _specific_pin_rules(pinned_rules)
    rules = [rule for level in specific_pins for rule in level] + pinned_rules + rules
    # На отдельном HTTP-входе любой адрес идёт через сервер группы. Если адрес
    # закреплён за другим сервером, оба ограничения совместимы только с блокировкой.
    app_rules = []
    if specific_pins and app_targets:
        # Пользовательские шаблоны и IP сохраняют приоритет блокировок.
        # Явные имена могут уточнять широкую категорию geosite.
        for rule in pinned_rules:
            patterns = [p for p in rule.get("domain", [])
                        if not p.startswith(("domain:", "full:", "geosite:"))]
            if "ip" in rule or patterns:
                app_rules.extend(_app_pin_blocks([{**rule, "domain": patterns} if patterns else rule],
                                                app_targets))
        for level in specific_pins:
            # Конфликт на той же глубине проверяется до разрешения своего поддомена.
            app_rules.extend(_app_pin_blocks(level, app_targets))
            for rule in level:
                own = [tag for tag, target in app_targets.items() if target == rule["outboundTag"]]
                if own:
                    app_rules.append({**rule, "inboundTag": own})
    app_rules.extend(_app_pin_blocks(pinned_rules, app_targets))
    for tag, target in app_targets.items():
        app_rules.append({"type": "field", "inboundTag": [tag], "outboundTag": target})
    rules = app_rules + rules
    rules.extend(domain_rules)
    # Пустое правило без полей xray 26.x отвергает ("no effective fields"),
    # поэтому у catch-all указан network.
    rules.append({"type": "field", "network": "tcp,udp", "outboundTag": "direct"})

    routing = {"domainStrategy": "IPIfNonMatch", "rules": rules}
    result_extra = {}
    if len(outbounds) > 2:
        # Счётчики трафика по выходам (вкладка «Маршруты», сводка трафика).
        # Xray отдаёт их в том же /debug/vars, что и observatory, поэтому
        # служебный порт нужен теперь при любом профиле, не только с балансировщиком.
        result_extra["stats"] = {}
        result_extra["policy"] = {"system": {"statsOutboundUplink": True,
                                             "statsOutboundDownlink": True}}
        result_extra["metrics"] = {
            "tag": "metrics",
            "listen": "127.0.0.1:%d" % metrics_port(data),
        }
    if balancers:
        routing["balancers"] = balancers
        # Наблюдатель сам стучится в каждый сервер пула и помнит, кто
        # ответил и за сколько. Балансировщик по leastPing берёт живой и
        # самый быстрый, мёртвые просто выпадают из выборки - это и есть
        # автопереключение. enableConcurrency обязателен: иначе тридцать
        # серверов опрашиваются по очереди и круг занимает минуты.
        # Результаты наблюдателя xray отдаёт по HTTP на служебном порту
        # (/debug/vars, только 127.0.0.1): панель читает их без запуска
        # процессов и показывает текущий сервер и мёртвые. Нужен только
        # там, где есть наблюдатель.
        result_extra["observatory"] = {
            "subjectSelector": observed,
            "probeUrl": "https://www.gstatic.com/generate_204",
            "probeInterval": "3m",
            "enableConcurrency": True,
        }

    cfg = {
        "log": {
            "loglevel": "warning",
            "error": (storage.XRAY_DIR + "/xray.log").replace("\\", "/"),
            # Без этой строки журнал доступа уходит в stdout, то есть в
            # консоль. А в нём каждый домен, который человек открыл: имя
            # за именем, в окне, которое видно всей комнате. Плюс лишняя
            # работа на каждое соединение. Ошибки пишутся отдельно, в
            # файл выше - диагностику мы не теряем.
            "access": "none",
        },
        # Свой DNS, а не резолвер системы. Резолвер системы - это роутер
        # пользователя, а на нём бывает что угодно: молчащий форвардер
        # сельского провайдера, подмена ответов, перехват 53 порта.
        # Если имя сервера не разрешилось, туннель мёртв целиком, и
        # выглядит это как «приложение не работает» при живом интернете.
        #
        # Адреса DoH числовые: иначе их самих нечем разрешить.
        # localhost последним - когда до DoH не достучались, работаем
        # ровно как раньше, через систему.
        # UseIPv4 потому, что домашние роутеры часто объявляют IPv6,
        # который не работает, и попытка упирается в долгий таймаут.
        "dns": {
            "servers": [
                "https://1.1.1.1/dns-query",
                "https://8.8.8.8/dns-query",
                "localhost",
            ],
            "queryStrategy": "UseIPv4",
        },
        "inbounds": inbounds,
        "outbounds": outbounds,
        "routing": routing,
    }
    cfg.update(result_extra)
    return cfg


def validate(path):
    """xray -test. Возвращает (ок, текст ошибки)."""
    env = dict(os.environ)
    env["XRAY_LOCATION_ASSET"] = storage.XRAY_DIR
    try:
        r = subprocess.run(
            [XRAY_EXE, "-test", "-format", "json", "-config", path],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace", env=env,
        )
    except Exception as e:
        return False, str(e)
    out = (r.stdout or "") + (r.stderr or "")
    if "Configuration OK" in out:
        return True, ""
    return False, out.strip().splitlines()[-1] if out.strip() else "Неизвестная ошибка"


def apply(data):
    """Собрать, проверить и записать конфиг. Старый - в config.json.bak.

    Возвращает (ок, сообщение). Плохой конфиг до xray не доедет:
    сначала проверяем во временном файле.
    """
    cfg = build(data)
    tmp = TMP_CONFIG
    with io.open(tmp, "w", encoding="utf-8") as f:
        f.write(HEADER)
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    ok, err = validate(tmp)
    if not ok:
        os.remove(tmp)
        return False, "Конфиг не прошёл проверку: " + err

    if os.path.exists(CONFIG):
        shutil.copyfile(CONFIG, BACKUP)
        # .bak затирается каждым применением, поэтому рядом кладём копию
        # с датой: к ней можно вернуться и через неделю
        if not os.path.isdir(BACKUP_DIR):
            os.makedirs(BACKUP_DIR)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(CONFIG, os.path.join(BACKUP_DIR, "config-%s.json" % stamp))
    shutil.move(tmp, CONFIG)
    return True, "Конфиг записан"

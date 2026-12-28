# -*- coding: utf-8 -*-
"""Хранилище профилей: файл profiles.json рядом с этим модулем."""

import contextlib
import io
import json
import os
import shutil
import sys
import threading
import time

import catalog

APP_NAME = "ZapretPlusPlus"
# Версия нужна не для красоты: по ней запущенная панель отличает себя от
# чужой сборки на том же порту. Держать в согласии с app/version.txt.
APP_VERSION = "1.0.0"

# Раньше всё складывалось рядом с exe, то есть в отдельную папку в корне
# диска: C:\xray, потом C:\Panel. Так живут портативные утилиты, но для
# данных это плохое место. Корень диска на чужой машине может оказаться
# защищён от записи, папка видна всем учёткам, а стоит человеку перенести
# exe - и данные остаются позади. Поэтому данные теперь там же, где их
# держат обычные приложения.
#
#   DATA_DIR - %LOCALAPPDATA%\ZapretPlusPlus: ядро, базы, конфиг,
#              профили, журналы, резервные копии;
#   RES_DIR  - вшитое внутрь exe (static, helpers, payload), только чтение;
#   EXE_PATH - сам запускаемый файл, нужен ярлыку.
#
# ZAPRETPP_DATA перекрывает расположение - удобно для проверок и для тех,
# кто хочет держать всё на другом диске.
if getattr(sys, "frozen", False):
    EXE_PATH = os.path.abspath(sys.executable)
    RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(EXE_PATH))
else:
    EXE_PATH = os.path.abspath(__file__)
    RES_DIR = os.path.dirname(EXE_PATH)

_LOCAL = (os.environ.get("LOCALAPPDATA")
          or os.path.join(os.path.expanduser("~"), "AppData", "Local"))
DATA_DIR = os.path.normpath(os.environ.get("ZAPRETPP_DATA")
                            or os.path.join(_LOCAL, APP_NAME))

# APP_DIR и XRAY_DIR раньше могли расходиться (exe в подпапке app).
# Теперь это одно и то же место - разделять больше нечего.
APP_DIR = DATA_DIR
XRAY_DIR = DATA_DIR
STORE = os.path.join(DATA_DIR, "profiles.json")
XRAY_CONFIG = os.path.join(DATA_DIR, "config.json")

# Создаём сразу при импорте: в журнал пишут раньше, чем доходит дело до
# переноса, и на чистой машине первая запись уходила в несуществующую
# папку - то есть молча терялась.
try:
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
except OSError:
    pass

# Старые раскладки, из которых надо перенести данные. Порядок важен:
# первой идёт папка рядом с exe - именно там лежит то, чем человек
# пользовался до обновления.
def _legacy_dirs():
    seen, out = set(), []
    candidates = [os.path.dirname(EXE_PATH)]
    if os.path.basename(os.path.dirname(EXE_PATH)).lower() == "app":
        candidates.append(os.path.dirname(os.path.dirname(EXE_PATH)))
    candidates += [r"C:\Panel", r"C:\xray"]
    for path in candidates:
        path = os.path.normpath(path)
        low = path.lower()
        if low in seen or low == DATA_DIR.lower():
            continue
        seen.add(low)
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "profiles.json")):
            out.append(path)
    return out


# Что переносим. Ядро и базы тоже: это около 60 МБ, качать их заново
# на медленной сети незачем.
MIGRATE_FILES = ["profiles.json", "config.json", "config.json.bak",
                 "xray.exe", "geoip.dat", "geosite.dat"]


def migrate_layout():
    """Переносит данные из старой папки в %LOCALAPPDATA%.

    Копируем, а не двигаем, и ничего не удаляем: если перенос где-то
    споткнётся, прежняя установка обязана остаться рабочей. Старую папку
    человек убирает сам, когда убедится, что всё на месте.
    """
    import shutil

    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    if os.path.isfile(STORE):
        return ""                      # уже переехали

    sources = _legacy_dirs()
    if not sources:
        return ""
    src = sources[0]

    moved = []
    for name in MIGRATE_FILES:
        a = os.path.join(src, name)
        b = os.path.join(DATA_DIR, name)
        if os.path.isfile(a) and not os.path.isfile(b):
            try:
                shutil.copyfile(a, b)
                moved.append(name)
            except OSError:
                pass
    old_backups = os.path.join(src, "backups")
    new_backups = os.path.join(DATA_DIR, "backups")
    if os.path.isdir(old_backups) and not os.path.isdir(new_backups):
        try:
            shutil.copytree(old_backups, new_backups)
            moved.append("backups")
        except OSError:
            pass
    if not moved:
        return ""
    return "перенесено из %s: %s" % (src, ", ".join(moved))

# Главный вход, на который смотрит системный прокси. Эти порты трогать нельзя
# без правки set-proxy.ps1 и настроек Telegram, поэтому держим их отдельно
# от портов профилей.
DEFAULTS = {
    "socks_port": 10818,
    "http_port": 10819,
    "first_profile_port": 10820,
    "profiles": [],
    # Подписки хранятся отдельно от профилей, а не растворяются в них.
    # Профиль - это набор доменов и порт, подписка - список серверов,
    # который обновляется целиком. Смешивать нельзя: при обновлении
    # список серверов заменяется, а группы доменов обязаны пережить это
    # без потерь.
    "subscriptions": [],
    # «Звонки через туннель» (calls.py). Отдельное ядро с виртуальным
    # адаптером отдаёт звонковый трафик к Apple в этот вход, а он - в
    # профиль. Порт постоянный: конфиг того ядра лежит в защищённой
    # папке, и менять его можно только с правами администратора.
    "calls_tunnel": False,
    "calls_port": 10817,
    # Служебный HTTP-вход xray (metrics): оттуда панель читает результаты
    # observatory - какой сервер подписки жив и за сколько отвечает.
    "metrics_port": 10816,
}


# Один замок на все чтения и записи profiles.json. Сервер многопоточный:
# пока одна вкладка правит домены, другой запрос может писать подписку, и
# без замка выигрывал тот, кто сохранил последним, - чужая правка молча
# пропадала. RLock, потому что правка (edit) сама зовёт load и save.
LOCK = threading.RLock()
# Последняя целая копия. Ею load() подменяет файл, если тот оказался битым.
BACKUP = STORE + ".bak"


# ---------- шифрование секретов (DPAPI) ----------
# Включается кнопкой (safety_api.py), по умолчанию выключено. Режим помнит файл
# secrets.mode; читать зашифрованное можно всегда (и при выключенном режиме),
# так что старые открытые файлы и новые зашифрованные читаются одинаково.
# Шифруются только поля с секретами: ссылки, UUID, пароли, ключи Reality у
# профилей, адрес подписки и те же поля у серверов подписки. Структура файла
# остаётся читаемой. config.json для xray остаётся открытым: ядро читает его само.
SECRETS_MODE_FILE = os.path.join(DATA_DIR, "secrets.mode")


class SecretsError(Exception):
    """Зашифрованное значение не открылось (файл из другой учётки или повреждён).
    Намеренно не ValueError: это не «битый файл», подменять его копией нельзя."""


def secrets_mode():
    try:
        with io.open(SECRETS_MODE_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _secret_slots(data):
    """(словарь, ключ) для каждого поля, где может лежать секрет."""
    import vless
    holders = list(data.get("profiles") or [])
    for sub in data.get("subscriptions") or []:
        if not isinstance(sub, dict):
            continue
        holders.append(sub)
        holders.extend(sub.get("servers") or [])
    for holder in holders:
        if not isinstance(holder, dict):
            continue
        keys = list(vless.SECRET_FIELDS)
        if "servers" in holder or "url" in holder:
            keys.append("url")
        for key in keys:
            if key in holder:
                yield holder, key


def sealed_copy(data):
    """Копия данных с зашифрованными секретами; исходный словарь не меняется."""
    import copy
    import dpapi
    out = copy.deepcopy(data)
    for holder, key in _secret_slots(out):
        value = holder[key]
        if isinstance(value, str) and value and not dpapi.is_sealed(value):
            holder[key] = dpapi.protect(value)
    return out


def unseal(data):
    """Расшифровывает секреты на месте. Открытые значения не трогает."""
    import dpapi
    for holder, key in _secret_slots(data):
        value = holder[key]
        if dpapi.is_sealed(value):
            try:
                holder[key] = dpapi.unprotect(value)
            except dpapi.DpapiError as e:
                raise SecretsError("ключи в profiles.json зашифрованы для другой учётной "
                                   "записи Windows или повреждены (%s)" % e)


def _read(path):
    # utf-8-sig, а не utf-8: «Блокнот» сохраняет UTF-8 с BOM, и файл,
    # поправленный руками, валил приложение целиком - json.load падал
    # на первом же символе, а следом умирала и автонастройка, и починка
    # прокси. Без BOM utf-8-sig читает точно так же, так что теряем ноль.
    with io.open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("в файле не словарь")
    unseal(data)
    return data


def _recover():
    """profiles.json не читается: берём последнюю целую копию.

    Битый файл не удаляем, а откладываем с отметкой времени - вдруг его
    правили руками и человеку нужно своё. Копии нет или битая и она -
    начинаем с чистого листа: лучше пустое окно, чем мёртвое приложение.
    """
    try:
        os.replace(STORE, "%s.broken-%s" % (STORE, time.strftime("%Y%m%d-%H%M%S")))
    except OSError:
        pass
    try:
        data = _read(BACKUP)
    except (OSError, ValueError):
        data = dict(DEFAULTS)
        data["profiles"] = []
        data["subscriptions"] = []
        return data
    _write(STORE, data)
    return data


def load():
    with LOCK:
        if not os.path.exists(STORE):
            data = dict(DEFAULTS)
            data["profiles"] = []
            data["subscriptions"] = []
            return data
        try:
            data = _read(STORE)
        except ValueError:
            # Обрезанный файл после сбоя питания или убитого процесса
            data = _recover()
        for key, value in DEFAULTS.items():
            data.setdefault(key, value)
        if migrate(data):
            # Другой процесс мог уже перенести группы или принять ручную правку.
            # Перечитываем под тем же замком, что и edit().
            if not _depth[0]:
                with _process_lock():
                    data = _read(STORE)
                    for key, value in DEFAULTS.items():
                        data.setdefault(key, value)
                    if migrate(data):
                        save(data)
            else:
                save(data)
        return data


def _write(path, data):
    """Запись целиком или никак.

    Пишем рядом во временный файл, сбрасываем на диск и подменяем им
    настоящий. Прямая запись поверх при сбое питания оставляла обрезанный
    файл, на котором падало всё приложение.
    """
    tmp = path + ".tmp"
    if secrets_mode() == "dpapi":
        data = sealed_copy(data)
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    # Windows не даёт подменить файл, пока его держит открытым кто-то
    # ещё (антивирус, индексатор) - пробуем несколько раз
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def save(data):
    with LOCK:
        # Прежний файл - в копию, но только целый: битым её не затираем
        if os.path.exists(STORE):
            try:
                _read(STORE)
                shutil.copyfile(STORE, BACKUP + ".tmp")
                os.replace(BACKUP + ".tmp", BACKUP)
            except (OSError, ValueError):
                pass
        _write(STORE, data)


_depth = [0]


@contextlib.contextmanager
def _process_lock():
    """Замок между процессами: panel.exe и фоновый сторож (keeper.py) правят
    один и тот же profiles.json, а threading-замок виден только внутри одного.
    Не вышло взять за пять секунд - работаем без него: лучше редкая гонка,
    чем зависшее приложение.
    """
    handle = None
    if os.name == "nt":
        try:
            import msvcrt
            handle = io.open(STORE + ".lock", "a+b")
            for _ in range(50):
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                handle.close()
                handle = None
        except OSError:
            handle = None
    try:
        yield
    finally:
        if handle is not None:
            try:
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            handle.close()


@contextlib.contextmanager
def edit():
    """Прочитать, поправить, сохранить - так, чтобы никто не влез посередине.

        with storage.edit() as data:
            data["disabled"] = True

    Сохраняет, только если блок прошёл без исключения. Замок держится и между
    процессами (см. _process_lock).
    """
    with LOCK:
        outer = _depth[0] == 0
        _depth[0] += 1
        try:
            if outer:
                with _process_lock():
                    data = load()
                    yield data
                    save(data)
            else:
                data = load()
                yield data
                save(data)
        finally:
            _depth[0] -= 1


def busy_ports(data):
    ports = {data["socks_port"], data["http_port"], data.get("calls_port"),
             data.get("metrics_port") or DEFAULTS["metrics_port"]}
    for p in data["profiles"]:
        ports.add(p.get("port"))
        ports.update(g["pin_http_port"] for g in p.get("groups", []) if g.get("pin_http_port"))
    return ports


def assign_pin_port(data, group):
    if group.get("pin_http_port"):
        return False
    # Удалённая группа не должна отдать свой HTTP-порт следующей группе.
    port = data.get("next_pin_http_port", 11820)
    busy = busy_ports(data)
    while port in busy:
        port += 1
    if port > 65535:
        raise ValueError("Закончились порты HTTP-прокси групп")
    group["pin_http_port"] = port
    data["next_pin_http_port"] = port + 1
    return True


def free_port(data):
    """Первый свободный порт, начиная с 10820.

    10808/10809 намеренно пропускаем: их занимает Happ, и драка за порт
    уже один раз стоила нам вечера.
    """
    busy = busy_ports(data)
    port = data["first_profile_port"]
    while port in busy or port in (10808, 10809):
        port += 1
    return port


def next_id(data):
    used = set()
    for p in data["profiles"]:
        try:
            used.add(int(p["id"].lstrip("p")))
        except (ValueError, KeyError):
            pass
    n = 1
    while n in used:
        n += 1
    return "p%d" % n


def find(data, profile_id):
    for p in data["profiles"]:
        if p["id"] == profile_id:
            return p
    return None


def import_existing_config():
    """Первый запуск: вытащить домены из уже работающего config.json.

    Профиль при этом не создаётся - ссылки vless:// в конфиге нет,
    только разобранные поля. Домены отдаём наверх, чтобы человек
    привязал их к профилю, который добавит.
    """
    if not os.path.exists(XRAY_CONFIG):
        return []
    try:
        text = io.open(XRAY_CONFIG, encoding="utf-8-sig").read()
        # в конфиге есть комментарии //, обычный json их не переварит
        lines = [l for l in text.splitlines() if not l.strip().startswith("//")]
        cfg = json.loads("\n".join(lines))
    except Exception:
        return []

    found = []
    for rule in cfg.get("routing", {}).get("rules", []):
        if rule.get("outboundTag") != "proxy":
            continue
        for d in rule.get("domain", []):
            # префикс domain: приложение добавит само, в списке он лишний шум
            found.append(d[7:] if d.startswith("domain:") else d)
        # geoip:telegram живёт в поле ip, а не domain - без этого он
        # молча потерялся бы при переносе в приложение
        for d in rule.get("ip", []):
            if d.startswith("geoip:") and d != "geoip:private":
                found.append(d)
    return found


# ---------- группы доменов ----------

def _new_group(profile, name, color):
    used = [g["color"] for g in profile.get("groups", [])]
    gid = "g1"
    numbers = set()
    for g in profile.get("groups", []):
        try:
            numbers.add(int(g["id"].lstrip("g")))
        except (ValueError, KeyError):
            pass
    n = 1
    while n in numbers:
        n += 1
    gid = "g%d" % n
    group = {"id": gid, "name": name, "color": color or catalog.next_color(used),
             "domains": []}
    profile.setdefault("groups", []).append(group)
    return group


def find_group(profile, group_id):
    for g in profile.get("groups", []):
        if g["id"] == group_id:
            return g
    return None


def group_by_name(profile, name):
    for g in profile.get("groups", []):
        if g["name"].lower() == name.lower():
            return g
    return None


def add_domain(profile, domain, group_name=None, color=None):
    """Кладёт домен в подходящую группу. Возвращает (группа, добавлен ли).

    Группу выбираем по каталогу: spotify.com и open.spotify.com попадут
    в одну группу, а не разбредутся по списку.
    """
    domain = domain.strip().lower()
    if not domain:
        return None, False
    for g in profile.get("groups", []):
        if domain in g["domains"]:
            return g, False

    if group_name:
        name = group_name
    else:
        service = catalog.match(domain)
        if service:
            name, color = service["name"], service["color"]
        else:
            name, color = catalog.OTHER_NAME, catalog.OTHER_COLOR

    group = group_by_name(profile, name) or _new_group(profile, name, color)
    group["domains"].append(domain)
    return group, True


def profile_domains(profile):
    out = []
    for g in profile.get("groups", []):
        out.extend(g["domains"])
    return out


def migrate(data):
    """Перенос старых групп, закреплений и дополнений каталога."""
    changed = False
    for p in data.get("profiles", []):
        if "groups" in p:
            p.pop("domains", None)
        else:
            old = p.pop("domains", [])
            p["groups"] = []
            for d in old:
                add_domain(p, d)
            changed = True
        for g in p["groups"]:
            if g.get("pin") and assign_pin_port(data, g):
                changed = True
                if not g.get("pin_fp"):
                    import subs
                    pool = subs.servers_for(data, p)
                    idx, _ = subs.resolve_pin(pool, g)
                    if idx is None:
                        g["pin_needs_selection"] = True
                    else:
                        g["pin_fp"] = subs.fingerprint(pool[idx])
    if not data.get("ai_domains_2026_11"):
        # Сохраняем явно назначенные группы, в том числе в других профилях.
        owned = {d for p in data.get("profiles", []) for d in profile_domains(p)}
        for key in ("openai", "anthropic"):
            service = catalog.by_key(key)
            groups = [g for p in data.get("profiles", []) for g in p["groups"]
                      if g["name"].casefold() == service["name"].casefold()
                      and set(g["domains"]).intersection(service["domains"][:2])]
            if len(groups) == 1:
                for d in service["domains"]:
                    if d not in owned:
                        groups[0]["domains"].append(d)
                        owned.add(d)
                data["ai_domains_2026_11"] = True
                changed = True
    return changed


def relink(profile, link):
    """Меняет сервер у профиля, сохраняя порт, группы и домены.

    Ради этого профиль и хранит ссылку целиком: по ней видно, переименовывал
    ли человек влеску руками. Если имя совпадает с тем, что было в старой
    ссылке, подставляем новое; если он его менял - не трогаем.
    """
    import vless
    fresh = vless.parse(link)
    try:
        old_auto = vless.parse(profile.get("link", "")).get("name")
    except Exception:
        old_auto = None

    keep_name = profile.get("name") not in (None, "", old_auto)
    saved_name = profile.get("name")

    for key in vless.FIELDS:
        profile[key] = fresh.get(key, "")

    if keep_name:
        profile["name"] = saved_name
    return profile

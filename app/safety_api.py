# -*- coding: utf-8 -*-
"""Надёжность и безопасность: шифрование ключей и состояние обновления.

API (server.py только подключает GET_PATHS/POST_PATHS):
  GET  /api/safety/status             режим шифрования, число секретов, откат обновления
  POST /api/safety/secrets/enable     включить DPAPI-шифрование ключей в profiles.json
  POST /api/safety/secrets/disable    вернуть открытый вид
  POST /api/safety/secrets/cleanup    удалить открытую копию, оставленную при включении
  POST /api/safety/update-failure/dismiss   скрыть сообщение об откате обновления

Включение обратимо: перед ним рядом кладётся открытая копия
profiles.json.pre-dpapi; если проверка после записи не сошлась, всё
возвращается само. Копия остаётся (в ней открытые ключи!), пока человек не
нажмёт «Удалить копию» - сознательный выбор между «можно вернуться» и
«нигде не лежит открытым».

Что видит сторож (keeper.py): это тот же пользователь, он читает файл через
storage.load(), который расшифровывает прозрачно. Экспорт групп и так не
содержит ключей (routes_api.export_groups), а отчёты не включают профили.
"""

import copy
import io
import json
import os
import shutil

import dpapi
import storage
import updater

GET_PATHS = ("/api/safety/status",)
POST_PATHS = ("/api/safety/secrets/enable", "/api/safety/secrets/disable",
              "/api/safety/secrets/cleanup", "/api/safety/update-failure/dismiss")

PRE_COPY = storage.STORE + ".pre-dpapi"


def _count(path):
    """(зашифровано, открыто) среди непустых секретных полей файла, без расшифровки."""
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        slots = list(storage._secret_slots(data))
    except (OSError, ValueError):
        return 0, 0
    sealed = plain = 0
    for holder, key in slots:
        value = holder[key]
        if not isinstance(value, str) or not value:
            continue
        if dpapi.is_sealed(value):
            sealed += 1
        else:
            plain += 1
    return sealed, plain


def _plain_leftovers():
    """Файлы рядом с profiles.json, где ключи могут лежать открытыми."""
    folder = os.path.dirname(storage.STORE)
    base = os.path.basename(storage.STORE)
    out = []
    try:
        for name in sorted(os.listdir(folder)):
            if name == base + ".pre-dpapi" or name.startswith(base + ".broken-"):
                out.append(name)
    except OSError:
        pass
    return out


def status():
    sealed, plain = _count(storage.STORE)
    failure = updater.last_failure()
    return {
        "secrets": {
            "available": dpapi.available(),
            "mode": storage.secrets_mode(),
            "sealed": sealed,
            "plain": plain,
            "leftovers": _plain_leftovers(),
        },
        "update_failure": failure,
        "config_note": "config.json для ядра xray остаётся открытым: ядро читает его само",
    }


class _Mismatch(Exception):
    pass


def _remove_flag():
    try:
        os.remove(storage.SECRETS_MODE_FILE)
    except OSError:
        pass


def _write_flag(value):
    tmp = storage.SECRETS_MODE_FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        f.write(value)
    os.replace(tmp, storage.SECRETS_MODE_FILE)


def _selftest():
    try:
        return dpapi.unprotect(dpapi.protect("zapret++")) == "zapret++"
    except Exception:
        return False


def enable_secrets():
    """-> (код, ответ)."""
    if not dpapi.available() or not _selftest():
        return 400, {"error": "Шифрование Windows (DPAPI) здесь недоступно"}
    if storage.secrets_mode() == "dpapi":
        return 200, {"ok": True, "message": "Шифрование уже включено"}
    before = None
    try:
        with storage.edit() as data:
            before = copy.deepcopy(data)
            if os.path.isfile(storage.STORE):
                shutil.copyfile(storage.STORE, PRE_COPY)
            _write_flag("dpapi")
        # Второй проход: первый оставил в .bak прежний, открытый файл
        with storage.edit():
            pass
        sealed, plain = _count(storage.STORE)
        if plain:
            raise _Mismatch("часть ключей осталась открытой (%d)" % plain)
        if storage.load() != before:
            raise _Mismatch("после расшифровки данные не совпали с исходными")
        bsealed, bplain = _count(storage.BACKUP)
        if bplain:
            raise _Mismatch("резервная копия осталась открытой")
    except Exception as e:
        _undo_enable()
        return 500, {"error": "Шифрование не включено, всё возвращено как было: %s" % e}
    return 200, {"ok": True, "message": "Ключи зашифрованы (%d). Открытая копия на случай отката "
                                         "лежит рядом, удали её, когда убедишься, что всё работает"
                                         % sealed, "sealed": sealed}


def _undo_enable():
    """Вернуть открытый файл из копии и выключить режим."""
    _remove_flag()
    if os.path.isfile(PRE_COPY):
        try:
            with storage.LOCK:
                tmp = storage.STORE + ".undo"
                shutil.copyfile(PRE_COPY, tmp)
                os.replace(tmp, storage.STORE)
                shutil.copyfile(PRE_COPY, storage.BACKUP)
        except OSError:
            pass


def disable_secrets():
    if storage.secrets_mode() != "dpapi":
        sealed, _ = _count(storage.STORE)
        if not sealed:
            return 200, {"ok": True, "message": "Шифрование и так выключено"}
    try:
        with storage.edit():                  # читает (расшифровывает) и ниже пишет открытым
            _remove_flag()
        with storage.edit():
            pass
        sealed, _plain = _count(storage.STORE)
        bsealed, _ = _count(storage.BACKUP)
        if sealed or bsealed:
            raise _Mismatch("часть ключей осталась зашифрованной")
    except storage.SecretsError as e:
        return 500, {"error": str(e)}
    except Exception as e:
        return 500, {"error": "Не удалось вернуть открытый вид: %s" % e}
    return 200, {"ok": True, "message": "Шифрование выключено, ключи снова лежат в открытом виде"}


def cleanup_copy():
    removed = []
    for name in _plain_leftovers():
        if name.endswith(".pre-dpapi"):
            try:
                os.remove(os.path.join(os.path.dirname(storage.STORE), name))
                removed.append(name)
            except OSError:
                pass
    return 200, {"ok": True, "message": "Открытая копия удалена" if removed
                 else "Открытой копии нет", "removed": removed}


def get(path):
    return 200, status()


def post(path, body):
    if path == "/api/safety/secrets/enable":
        return enable_secrets()
    if path == "/api/safety/secrets/disable":
        return disable_secrets()
    if path == "/api/safety/secrets/cleanup":
        return cleanup_copy()
    if path == "/api/safety/update-failure/dismiss":
        updater.dismiss_failure()
        return 200, {"ok": True}
    return 404, {"error": "нет такого пути"}

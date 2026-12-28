# -*- coding: utf-8 -*-
"""Шифрование секретов средствами Windows (DPAPI), на ctypes, без зависимостей.

Ключ шифра привязан к учётной записи Windows: расшифровать может любой
процесс этого пользователя (панель и сторож - один и тот же пользователь),
но не файл, унесённый на другую машину или в другую учётку. Это защита от
копирования profiles.json (облако, резервная копия, случайная отправка),
а не от программы, уже запущенной под этим пользователем.

Строка вида "dpapi:v1:<base64>" - зашифрованное значение.
"""

import base64
import ctypes
import os
from ctypes import wintypes

PREFIX = "dpapi:v1:"
# Дополнительная соль: расшифровка чужими программами не «из коробки»
ENTROPY = b"ZapretPlusPlus/profiles"


class DpapiError(Exception):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def available():
    return os.name == "nt"


def _blob(raw):
    buf = ctypes.create_string_buffer(raw, len(raw))
    return _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _call(func_name, raw):
    if not available():
        raise DpapiError("DPAPI есть только в Windows")
    crypt = ctypes.windll.crypt32
    kernel = ctypes.windll.kernel32
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    data_in, keep1 = _blob(raw)
    entropy, keep2 = _blob(ENTROPY)
    data_out = _Blob()
    func = getattr(crypt, func_name)
    # Обе функции: (вход, описание, соль, резерв, окно запроса, флаги, выход)
    if not func(ctypes.byref(data_in), None, ctypes.byref(entropy), None, None, 0,
                ctypes.byref(data_out)):
        raise DpapiError("%s: код ошибки Windows %d" % (func_name, ctypes.GetLastError()))
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        kernel.LocalFree(ctypes.cast(data_out.pbData, ctypes.c_void_p))
        del keep1, keep2


def protect(text):
    """Строка -> "dpapi:v1:..." ."""
    return PREFIX + base64.b64encode(_call("CryptProtectData", text.encode("utf-8"))).decode("ascii")


def unprotect(value):
    """"dpapi:v1:..." -> строка. Не наша строка - DpapiError."""
    if not is_sealed(value):
        raise DpapiError("значение не зашифровано")
    try:
        raw = base64.b64decode(value[len(PREFIX):], validate=True)
    except Exception:
        raise DpapiError("зашифрованное значение повреждено")
    return _call("CryptUnprotectData", raw).decode("utf-8")


def is_sealed(value):
    return isinstance(value, str) and value.startswith(PREFIX)

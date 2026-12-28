# -*- coding: utf-8 -*-
"""Реестр без PowerShell: автозапуск, переменные пользователя, наличие задачи.

Раньше каждое чтение (`autostart_on`, `env_value`) запускало powershell.exe, а
окно спрашивало состояние каждые 20 секунд. Модуль winreg читает то же самое
за доли миллисекунды и без дочерних процессов.
"""

import ctypes
import os

try:
    import winreg
except ImportError:                      # не Windows: тесты логики на других ОС
    winreg = None

RUN_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
ENV_PATH = "Environment"
TASKS_PATH = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\TaskCache\Tree"


def _get(path, name):
    if winreg is None:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except OSError:
        return ""


def _set(path, name, value):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0,
                            winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def _delete(path, name):
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def run_value(name):
    """Что записано в автозагрузке пользователя (раздел Run), или пустая строка."""
    return _get(RUN_PATH, name)


def set_run_value(name, value):
    _set(RUN_PATH, name, value)


def del_run_value(name):
    _delete(RUN_PATH, name)


def user_env(name):
    """Переменная окружения уровня пользователя (то, что видят новые программы)."""
    return _get(ENV_PATH, name)


def _broadcast_env_change():
    """Сообщает программам, что переменные поменялись, - как это делает .NET."""
    try:
        result = ctypes.c_size_t(0)
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x1A, 0, "Environment", 0x2, 3000, ctypes.byref(result))
    except Exception:
        pass


def set_user_env(name, value):
    """Ставит переменную пользователя; None - убирает. Прав не нужно."""
    if winreg is None:
        return
    if value is None:
        _delete(ENV_PATH, name)
    else:
        _set(ENV_PATH, name, value)
    _broadcast_env_change()


def task_registered(name):
    """Есть ли задача планировщика с таким именем.

    Содержимое задачи обычному пользователю читать нельзя, но сам факт видно:
    ключа нет - FileNotFoundError, а есть - доступ к нему закрыт (или открыт).
    Поэтому `schtasks /query` ради простого «есть ли» не нужен.
    Не Windows или ключ не открылся по другой причине - считаем, что нет.
    """
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TASKS_PATH + "\\" + name):
            return True
    except FileNotFoundError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False

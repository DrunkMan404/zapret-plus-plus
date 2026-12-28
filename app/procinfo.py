# -*- coding: utf-8 -*-
"""Сведения о чужих процессах, которые обычный пользователь не видит.

Процесс от SYSTEM обычному пользователю не открыть: OpenProcess
отвечает «отказано», и путь к exe через WMI приходит пустым. Из-за
этого панель не могла отличить своё ядро, поднятое задачей от SYSTEM,
от ядра прежней установки, - и показывала плашку «осталась прежняя
установка» на собственное ядро. «Забрать управление» видело, что
ядро своё, и ничего не трогало, а плашка возвращалась. Замкнутый круг.

NtQuerySystemInformation с классом SystemProcessIdInformation отдаёт
путь к образу по одному pid, не открывая сам процесс, - а значит, без
проверки прав. Так же путь показывает Process Explorer без повышения.
"""

import ctypes
import os
import socket
import struct

_IS_WIN = os.name == "nt"

if _IS_WIN:
    from ctypes import wintypes

    _ntdll = ctypes.WinDLL("ntdll")
    _k32 = ctypes.WinDLL("kernel32")
    _iphlp = ctypes.WinDLL("iphlpapi")

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT),
                    ("MaximumLength", wintypes.USHORT),
                    ("Buffer", ctypes.c_void_p)]

    class _ProcessIdInfo(ctypes.Structure):
        _fields_ = [("ProcessId", ctypes.c_void_p),
                    ("ImageName", _UnicodeString)]

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    _k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
    _k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]

_SYSTEM_PROCESS_ID_INFORMATION = 88
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


def _nt_image(pid):
    size = 520
    for _ in range(3):
        buf = ctypes.create_string_buffer(size)
        info = _ProcessIdInfo(pid, _UnicodeString(0, size, ctypes.cast(buf, ctypes.c_void_p)))
        status = _ntdll.NtQuerySystemInformation(
            _SYSTEM_PROCESS_ID_INFORMATION, ctypes.byref(info),
            ctypes.sizeof(info), None) & 0xFFFFFFFF
        if status == 0:
            return ctypes.wstring_at(info.ImageName.Buffer, info.ImageName.Length // 2)
        if status != _STATUS_INFO_LENGTH_MISMATCH:
            return ""
        size = max(info.ImageName.MaximumLength, size * 2)
    return ""


def _dos_path(nt_path):
    r"""\Device\HarddiskVolume3\... -> C:\..."""
    low = nt_path.lower()
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
        buf = ctypes.create_unicode_buffer(512)
        if not _k32.QueryDosDeviceW(letter + ":", buf, 512):
            continue
        device = buf.value.lower()
        if device and low.startswith(device + "\\"):
            return letter + ":" + nt_path[len(device):]
    return ""


def image_path(pid):
    """Полный путь к exe процесса или пустая строка. Прав не требует."""
    if not _IS_WIN or not pid:
        return ""
    try:
        nt_path = _nt_image(int(pid))
        return _dos_path(nt_path) if nt_path else ""
    except Exception:
        return ""


def processes(name):
    """[(pid, номер сессии)] всех процессов с таким именем exe. Прав не требует.

    Раньше список брали у PowerShell (Get-CimInstance), и каждый запрос окна
    запускал лишний процесс. Снимок процессов (Toolhelp) отдаёт то же самое
    за доли миллисекунды и без единого дочернего процесса.
    """
    if not _IS_WIN:
        return []
    want = name.lower()
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    found = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == want:
                session = wintypes.DWORD(0)
                _k32.ProcessIdToSessionId(entry.th32ProcessID, ctypes.byref(session))
                found.append((int(entry.th32ProcessID), int(session.value)))
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return found


def listening_pids(ports):
    """{порт: pid} для TCP-портов, которые кто-то слушает. Прав не требует.

    Кто держит порт - главный признак мешающего ядра. Путь к exe сам по
    себе не решает: xray.exe из чужой папки может оказаться ядром Happ
    или v2rayN, которое нас никак не касается, и гасить его нельзя.
    """
    if not _IS_WIN:
        return {}
    want = set(int(p) for p in ports if p)
    size = wintypes.DWORD(0)
    # TCP_TABLE_OWNER_PID_LISTENER = 3
    _iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, socket.AF_INET, 3, 0)
    if not size.value:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    if _iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0):
        return {}
    raw = buf.raw
    count = struct.unpack_from("<I", raw, 0)[0]
    found = {}
    # MIB_TCPROW_OWNER_PID: state, local addr, local port, remote addr,
    # remote port, pid - по 4 байта. Порт лежит в сетевом порядке.
    for i in range(count):
        _, _, port, _, _, pid = struct.unpack_from("<IIIIII", raw, 4 + i * 24)
        port = socket.ntohs(port & 0xFFFF)
        if port in want:
            found[port] = pid
    return found

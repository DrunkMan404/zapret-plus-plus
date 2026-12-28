# -*- coding: utf-8 -*-
"""Значок в области уведомлений: только ctypes, без зависимостей.

Окно сообщений и цикл сообщений живут в отдельном потоке. Всё, что можно
проверить без Windows-оболочки (меню, подсказка, пиксели значка), вынесено
в обычные функции наверху: их гоняют тесты. Сам значок проверяется руками
(см. docs/decisions.md, «Значок в трее»).
"""

import os
import threading

IS_WIN = os.name == "nt"

# Команды меню
CMD_OPEN, CMD_TOGGLE, CMD_STATUS, CMD_QUIT = 1, 2, 3, 4
CMD_CALLS, CMD_ZAPRET, CMD_CHECK = 5, 6, 7        # быстрые действия (Группа 1)

COLORS = {            # (R, G, B) плашки значка
    "ok": (44, 95, 216),      # синий: ядро наше и держит порт
    "off": (130, 134, 142),   # серый: приложение отключено
    "bad": (200, 55, 55),     # красный: ядро не работает
    "warn": (214, 150, 30),   # жёлтый: порт держит чужое ядро
}


def menu_items(info):
    """Пункты меню: [(команда, текст, доступен)]; None - разделитель.

    info: {"disabled": bool, "text": "строка статуса"}.
    Пункт статуса не нажимается: это просто строка.
    """
    return [
        (CMD_OPEN, "Открыть окно", True),
        (CMD_TOGGLE, "Включить" if info.get("disabled") else "Отключить", True),
    ] + quick_items(info.get("quick")) + [
        None,
        (CMD_STATUS, (info.get("text") or "Состояние неизвестно")[:90], False),
        None,
        (CMD_QUIT, "Выйти", True),
    ]


def quick_items(quick):
    """Быстрые действия; без данных (info["quick"]) их в меню нет.

    quick: {"calls": bool, "zapret": None | "работает" | "остановлена" | ...}.
    """
    if not quick:
        return []
    z = quick.get("zapret")
    if z is None:
        zapret = (CMD_ZAPRET, "zapret не установлен", False)
    else:
        zapret = (CMD_ZAPRET, "zapret: выключить" if z == "работает" else "zapret: включить", True)
    return [
        None,
        (CMD_CALLS, "Звонки через туннель: " + ("выключить" if quick.get("calls") else "включить"), True),
        zapret,
        (CMD_CHECK, "Проверить сейчас", True),
    ]


def tooltip(info):
    """Подсказка над значком: в NOTIFYICONDATA на неё 127 символов."""
    return ("Zapret++ - " + (info.get("text") or "состояние неизвестно"))[:120]


def icon_pixels(kind="ok", size=32):
    """BGRA-пиксели значка: скруглённая плашка с двумя стрелками, как в окне."""
    r, g, b = COLORS.get(kind, COLORS["ok"])
    out = bytearray(size * size * 4)
    radius = size // 4
    for y in range(size):
        for x in range(size):
            # скругление углов
            cx = min(max(x, radius), size - 1 - radius)
            cy = min(max(y, radius), size - 1 - radius)
            inside = (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2
            px = (b, g, r, 255) if inside else (0, 0, 0, 0)
            u, v = x * 32 // size, y * 32 // size
            if inside:
                # две стрелки, как в логотипе окна: белая вправо, голубая влево
                if (6 <= u <= 19 and 10 <= v <= 12) or                         (17 <= u <= 25 and abs(v - 11) * 8 <= (25 - u) * 5):
                    px = (255, 255, 255, 255)
                if (12 <= u <= 26 and 20 <= v <= 22) or                         (7 <= u <= 15 and abs(v - 21) * 8 <= (u - 7) * 5):
                    px = (255, 196, 168, 255)
            i = (y * size + x) * 4
            out[i:i + 4] = bytes(px)
    return bytes(out)


if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _s32 = ctypes.WinDLL("shell32", use_last_error=True)
    _g32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HANDLE), ("hIcon", wintypes.HANDLE),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE),
                    ("szTip", ctypes.c_wchar * 128), ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
                    ("uVersion", wintypes.UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                    ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16),
                    ("hBalloonIcon", wintypes.HANDLE)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                    ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HANDLE),
                    ("hbmColor", wintypes.HANDLE)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                    ("wParam", WPARAM), ("lParam", LPARAM), ("time", wintypes.DWORD),
                    ("pt", POINT)]

    _u32.DefWindowProcW.restype = LRESULT
    _u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    _u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                     wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                     wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p]
    _u32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT,
                                 wintypes.UINT]
    _u32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    _u32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    _u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    _u32.PostQuitMessage.argtypes = [ctypes.c_int]
    _u32.DestroyWindow.argtypes = [wintypes.HWND]
    _u32.CreatePopupMenu.restype = wintypes.HANDLE
    _u32.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t,
                                 wintypes.LPCWSTR]
    _u32.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                    ctypes.c_void_p]
    _u32.DestroyMenu.argtypes = [wintypes.HANDLE]
    _u32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    _u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _u32.CreateIconIndirect.restype = wintypes.HANDLE
    _u32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    _u32.DestroyIcon.argtypes = [wintypes.HANDLE]
    _u32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _s32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _g32.CreateBitmap.restype = wintypes.HANDLE
    _g32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT,
                                  wintypes.UINT, ctypes.c_void_p]
    _g32.DeleteObject.argtypes = [wintypes.HANDLE]
    _k32.GetModuleHandleW.restype = wintypes.HANDLE
    _k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

    WM_DESTROY, WM_CLOSE, WM_NULL = 0x0002, 0x0010, 0x0000
    WM_USER = 0x0400
    WM_TRAY = WM_USER + 20
    WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
    NIIF_INFO, NIIF_WARNING = 1, 2
    MF_STRING, MF_GRAYED, MF_SEPARATOR = 0, 1, 0x800
    TPM_RIGHTBUTTON, TPM_RETURNCMD = 2, 0x100


class Tray:
    """Значок с меню. on_command(команда) вызывается в отдельном потоке."""

    def __init__(self, get_info, on_command, get_menu_info=None):
        self.get_info = get_info
        self.get_menu_info = get_menu_info or get_info
        self.on_command = on_command
        self.alive = False
        self.error = ""
        self._ready = threading.Event()
        self._hwnd = None
        self._icons = {}
        self._kind = "ok"
        self._tip = "Zapret++"
        self._created_msg = 0

    # ---- жизненный цикл ----

    def start(self, timeout=5.0):
        """Поднимает значок. False - не вышло (причина в self.error)."""
        if not IS_WIN:
            self.error = "значок есть только в Windows"
            return False
        threading.Thread(target=self._run, name="tray", daemon=True).start()
        self._ready.wait(timeout)
        return self.alive

    def stop(self):
        if self.alive and self._hwnd:
            _u32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    # ---- то, что вызывает остальной код ----

    def update(self, kind, tip):
        """Сменить цвет значка и подсказку."""
        self._kind, self._tip = kind, tip
        if self.alive:
            self._modify(NIF_ICON | NIF_TIP)

    def balloon(self, title, text, warning=False):
        if not self.alive:
            return
        data = self._data(NIF_INFO)
        data.szInfoTitle = title[:63]
        data.szInfo = text[:255]
        data.dwInfoFlags = NIIF_WARNING if warning else NIIF_INFO
        _s32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))

    # ---- внутри ----

    def _icon(self, kind):
        if kind not in self._icons:
            size = 32
            pixels = icon_pixels(kind, size)
            buf = ctypes.create_string_buffer(pixels, len(pixels))
            mask = ctypes.create_string_buffer(size * size // 8)
            info = ICONINFO(True, 0, 0,
                            _g32.CreateBitmap(size, size, 1, 1, mask),
                            _g32.CreateBitmap(size, size, 1, 32, buf))
            self._icons[kind] = _u32.CreateIconIndirect(ctypes.byref(info))
        return self._icons[kind]

    def _data(self, flags):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uID = 1
        data.uFlags = flags
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self._icon(self._kind)
        data.szTip = self._tip[:127]
        return data

    def _modify(self, flags):
        data = self._data(flags)
        _s32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))

    def _add(self):
        data = self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        return bool(_s32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)))

    def _remove(self):
        data = self._data(0)
        _s32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))

    def _menu(self):
        items = menu_items(self.get_menu_info())
        menu = _u32.CreatePopupMenu()
        for item in items:
            if item is None:
                _u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            else:
                cmd, text, enabled = item
                _u32.AppendMenuW(menu, MF_STRING | (0 if enabled else MF_GRAYED),
                                 cmd, text)
        pt = POINT()
        _u32.GetCursorPos(ctypes.byref(pt))
        # Без SetForegroundWindow меню не закрывается щелчком мимо него
        _u32.SetForegroundWindow(self._hwnd)
        cmd = _u32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y,
                                  0, self._hwnd, None)
        _u32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        _u32.DestroyMenu(menu)
        if cmd:
            self._dispatch(cmd)

    def _dispatch(self, cmd):
        threading.Thread(target=self.on_command, args=(cmd,), daemon=True).start()

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam == WM_LBUTTONUP:
                    self._dispatch(CMD_OPEN)
                elif lparam == WM_RBUTTONUP:
                    self._menu()
                return 0
            if msg == self._created_msg and msg:
                self._add()          # Проводник перезапустили: значок надо вернуть
                return 0
            if msg == WM_CLOSE:
                self._remove()
                _u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self.alive = False
                _u32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        try:
            proc = WNDPROC(self._proc)          # ссылка живёт, пока работает поток
            wc = WNDCLASSW()
            wc.lpfnWndProc = proc
            wc.hInstance = _k32.GetModuleHandleW(None)
            wc.lpszClassName = "ZapretPlusPlusTray"
            _u32.RegisterClassW(ctypes.byref(wc))
            self._created_msg = _u32.RegisterWindowMessageW("TaskbarCreated")
            self._hwnd = _u32.CreateWindowExW(0, wc.lpszClassName, "Zapret++", 0,
                                              0, 0, 0, 0, None, None, wc.hInstance, None)
            if not self._hwnd:
                self.error = "не создалось окно сообщений"
                return
            if not self._add():
                self.error = "оболочка не приняла значок"
                _u32.DestroyWindow(self._hwnd)
                return
            self.alive = True
        except Exception as e:
            self.error = str(e)
            return
        finally:
            self._ready.set()
        msg = MSG()
        while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _u32.TranslateMessage(ctypes.byref(msg))
            _u32.DispatchMessageW(ctypes.byref(msg))
        self.alive = False

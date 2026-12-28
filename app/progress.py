# -*- coding: utf-8 -*-
"""Состояние долгой операции для полосы в окне.

Окно опрашивает /api/progress, а загрузка обновляет это состояние.
Проще, чем гнать поток событий, и переживает перезагрузку вкладки.
"""

import os
import threading
import time

_lock = threading.Lock()
# unit говорит окну, как читать done и total: "bytes" - это загрузка,
# "count" - счёт шагов. Без него подбор стратегии, где шагов 22, рисовал
# «0.0 МБ из 0.0 МБ»: полоса была честной, подпись - бессмысленной.
_state = {"active": False, "title": "", "done": 0, "total": 0,
          "text": "", "unit": "bytes"}


def start(title, total=0, unit="bytes"):
    with _lock:
        _state.update({"active": True, "title": title, "done": 0,
                       "total": total, "text": "", "unit": unit})


def update(done=None, total=None, text=None):
    with _lock:
        if done is not None:
            _state["done"] = done
        if total is not None:
            _state["total"] = total
        if text is not None:
            _state["text"] = text


def finish(text=""):
    with _lock:
        _state.update({"active": False, "text": text, "done": 0, "total": 0})


def snapshot():
    with _lock:
        return dict(_state)


def watch_file(path, total, stop_event, title):
    """Следит за растущим файлом, пока идёт загрузка.

    curl пишет прогресс только в консоль, а её у нас нет. Поэтому просто
    смотрим, насколько вырос файл - этого хватает для честной полосы.
    """
    start(title, total)
    while not stop_event.is_set():
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        update(done=size)
        time.sleep(0.4)


def download_with_progress(path, total, title, worker):
    """Запускает worker() и параллельно показывает рост файла."""
    stop = threading.Event()
    t = threading.Thread(target=watch_file, args=(path, total, stop, title),
                         daemon=True)
    t.start()
    try:
        return worker()
    finally:
        stop.set()
        t.join(timeout=2)

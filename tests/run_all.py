# -*- coding: utf-8 -*-
"""Все проверки Zapret++ одной командой.

    python tests\\run_all.py           всё
    python tests\\run_all.py --fast    без xray -test и HTTP-сервера

Только stdlib, прав администратора не нужно, в настоящие данные ничего не
пишется: папка данных подменяется временной (см. support.py).

Слои:
  test_static     синтаксис всех модулей, id в разметке, секреты в git
  test_links      разбор ссылок vless/trojan/ss и тел подписок
  test_xrayconf   сборка config.json; с настоящим xray.exe - ещё и xray -test
  test_storage    атомарная запись, откат на копию, замок, подписки без затирания
  test_zapret     разбор .bat стратегий, экранирование ^, кодировки
  test_server     контракт HTTP: Host, Origin, ключ, тип тела, секреты в /api/state
"""

import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import support  # noqa: E402,F401  - изоляция данных раньше всего прочего

SLOW = ("test_server", "test_tray_http")


def main():
    fast = "--fast" in sys.argv
    if fast:
        os.environ["ZPP_TEST_FAST"] = "1"
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name in sorted(os.listdir(HERE)):
        if not (name.startswith("test_") and name.endswith(".py")):
            continue
        mod = name[:-3]
        if fast and mod in SLOW:
            continue
        suite.addTests(loader.loadTestsFromName(mod))
    started = time.time()
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    took = time.time() - started
    skipped = len(result.skipped)
    print("\nИтог: прошло %d, упало %d, ошибок %d, пропущено %d (%.1f с)%s" % (
        result.testsRun - len(result.failures) - len(result.errors) - skipped,
        len(result.failures), len(result.errors), skipped, took,
        "  [--fast: без HTTP-сервера и xray -test]" if fast else ""))
    for test, why in result.skipped:
        print("  пропущено: %s - %s" % (test.id(), why))
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()

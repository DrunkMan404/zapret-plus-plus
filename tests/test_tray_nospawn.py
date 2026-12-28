# -*- coding: utf-8 -*-
"""Опрос значка при входе не запускает процессов (как test_nospawn для окна).

Диагностика и отчёт - по кнопке, им можно; а status, tray_info и сама
запись в Run - нельзя: окно и значок зовут их постоянно.
"""

import subprocess
import unittest

import support as S
import system_api
import tray_api as T


class NoSpawn(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.spawned = []
        self.real = subprocess.Popen

        def popen(*a, **k):
            self.spawned.append(a[0] if a else k.get("args"))
            raise AssertionError("запустил процесс: %r" % (self.spawned[-1],))
        subprocess.Popen = popen

    def tearDown(self):
        subprocess.Popen = self.real
        self.assertEqual(self.spawned, [])

    def test_status_and_login_toggle(self):
        code, body = T.get("/api/tray/status")
        self.assertEqual(code, 200)
        self.assertIn("login", body)
        T.login_status()
        T.sync_login()

    def test_tray_info_has_no_quick_data(self):
        # Состояние zapret (sc) узнаётся только при открытии меню
        self.assertNotIn("quick", system_api.tray_info())

    def test_zapret_installed_reads_registry_only(self):
        T.zapret_installed()

    def test_rotation_is_pure_file_work(self):
        T.rotate_all()


if __name__ == "__main__":
    unittest.main()

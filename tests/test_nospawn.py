# -*- coding: utf-8 -*-
"""Окно опрашивает сервер каждые 20-30 секунд: запросы состояния не должны
запускать ни PowerShell, ни tasklist, ни schtasks, ни xray version.

Раньше каждый такой запрос рождал 5-7 процессов, и на слабом ноутбуке это
было заметно по загрузке процессора и вентилятору.
"""

import os
import subprocess
import sys
import unittest

import support as S
import calls
import checks
import install
import procinfo
import regtools
import server
import storage


class NoSpawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spawned = []
        cls.saved = {}

        def popen(*a, **k):
            cls.spawned.append(a[0] if a else k.get("args"))
            raise AssertionError("запрос состояния запустил процесс: %r" % (cls.spawned[-1],))

        patches = {
            (subprocess, "Popen"): popen,
            # Задач нет, сети нет: ответы не должны зависеть от машины
            (regtools, "task_registered"): lambda name: False,
            (checks, "port_open"): lambda *a, **k: False,
            (checks, "internet_up"): lambda *a, **k: True,
            (calls, "state_text"): lambda: "",
        }
        for (mod, name), fn in patches.items():
            cls.saved[(mod, name)] = getattr(mod, name)
            setattr(mod, name, fn)

    @classmethod
    def tearDownClass(cls):
        for (mod, name), fn in cls.saved.items():
            setattr(mod, name, fn)

    def setUp(self):
        S.reset_store()
        install.invalidate()
        del self.spawned[:]

    def tearDown(self):
        # Часть кода глотает исключения, поэтому одного запрета на Popen мало
        self.assertEqual(self.spawned, [], "запрос состояния запустил процессы")

    def test_state(self):
        server.state()
        server.state()

    def test_install_status(self):
        install.status()
        install.status()

    def test_calls_status(self):
        calls.status()

    def test_net_status(self):
        server.net_status()

    def test_system_header_and_status(self):
        import system_api
        system_api.header()
        system_api.get("/api/system/status")
        system_api.get("/api/wizard")

    def test_legacy_status(self):
        install.legacy_status()

    def test_process_list_and_xray_running(self):
        checks.xray_running()
        install.xray_procs()
        install.xray_as_system()

    def test_core_version_is_asked_once_per_file(self):
        exe = os.path.join(install.XRAY_DIR, "xray.exe")
        with open(exe, "wb") as f:
            f.write(b"MZ")
        runs = []
        saved = subprocess.Popen
        subprocess.Popen = saved          # снимаем запрет: тут запуск ожидаем

        class Result:
            stdout = "Xray 26.1.1 (Xray, Penetrates Everything.)"

        real_run = subprocess.run
        subprocess.run = lambda *a, **k: runs.append(a[0]) or Result()
        try:
            install._core_version.clear()
            self.assertEqual(install.core_version_installed(), "26.1.1")
            self.assertEqual(install.core_version_installed(), "26.1.1")
            self.assertEqual(len(runs), 1, "xray version на каждый опрос окна")
            with open(exe, "wb") as f:
                f.write(b"MZ-new-file")
            install.core_version_installed()
            self.assertEqual(len(runs), 2, "файл сменился - версию надо спросить заново")
        finally:
            subprocess.run = real_run


class Sources(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_process_list_sees_this_process(self):
        name = os.path.basename(sys.executable)
        found = [pid for pid, session in procinfo.processes(name)]
        self.assertIn(os.getpid(), found)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_unknown_process_name_gives_nothing(self):
        self.assertEqual(procinfo.processes("no-such-program-zzz.exe"), [])

    def test_task_cache_hits_and_resets(self):
        calls_made = []
        value = install.cached("k", 60, lambda: calls_made.append(1) or "v")
        self.assertEqual(install.cached("k", 60, lambda: calls_made.append(1) or "w"), value)
        self.assertEqual(len(calls_made), 1)
        install.invalidate()
        install.cached("k", 60, lambda: calls_made.append(1) or "v")
        self.assertEqual(len(calls_made), 2)

    def test_polling_code_has_no_powershell(self):
        # Что окно дёргает постоянно, читать надо через winreg и procinfo
        with open(os.path.join(S.APP, "install.py"), encoding="utf-8") as f:
            text = f.read()
        for fn in ("def autostart_on", "def env_value", "def xray_procs"):
            body = text.split(fn, 1)[1].split("\ndef ", 1)[0]
            self.assertNotIn("_ps(", body, "%s снова запускает PowerShell" % fn)


if __name__ == "__main__":
    unittest.main()

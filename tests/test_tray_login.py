# -*- coding: utf-8 -*-
"""Группа 1: значок при входе (запись в Run, режим --tray), меню быстрых действий."""

import sys
import unittest
from unittest import mock

import support as S
import install
import regtools
import storage
import tray
import tray_api as T


class FakeRun:
    """Реестр Run в памяти: настоящий HKCU тесты не трогают."""

    def __init__(self):
        self.values = {}
        self.patches = [
            mock.patch.object(regtools, "run_value", lambda n: self.values.get(n, "")),
            mock.patch.object(regtools, "set_run_value", lambda n, v: self.values.__setitem__(n, v)),
            mock.patch.object(regtools, "del_run_value", lambda n: self.values.pop(n, None)),
        ]

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.patches:
            p.stop()


class Login(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.reg = FakeRun().__enter__()

    def tearDown(self):
        self.reg.__exit__()

    def test_on_by_default_and_writes_run_entry(self):
        self.assertTrue(T.login_enabled())
        self.assertEqual(T.sync_login(), "set")
        value = self.reg.values[T.RUN_NAME]
        self.assertIn("--tray", value)
        self.assertNotIn("--daemon", value)
        self.assertEqual(T.sync_login(), "", "второй раз ничего не пишем")

    def test_switch_off_removes_entry(self):
        T.sync_login()
        T.set_login(False)
        self.assertNotIn(T.RUN_NAME, self.reg.values)
        self.assertFalse(storage.load()["tray_login"])
        T.set_login(True)
        self.assertIn(T.RUN_NAME, self.reg.values)

    def test_disabled_app_keeps_no_entry(self):
        T.sync_login()
        with storage.edit() as d:
            d["disabled"] = True
        self.assertEqual(T.sync_login(), "del")
        self.assertNotIn(T.RUN_NAME, self.reg.values)

    def test_stale_path_after_update_is_rewritten(self):
        self.reg.values[T.RUN_NAME] = '"C:\\old\\ZapretPlusPlus-1.0.0.exe" --tray'
        self.assertEqual(T.sync_login(), "set")
        self.assertEqual(self.reg.values[T.RUN_NAME], T.login_value())

    def test_remove_autostart_drops_tray_entry(self):
        T.sync_login()
        with mock.patch.object(regtools, "task_registered", lambda n: False):
            install.remove_autostart()
        self.assertNotIn(T.RUN_NAME, self.reg.values)

    def test_enable_restores_entry(self):
        T.sync_login()
        with mock.patch.object(regtools, "task_registered", lambda n: False):
            install.remove_autostart()
        self.assertNotIn(T.RUN_NAME, self.reg.values)
        T.sync_login()                # то, что зовёт install.enable()
        self.assertIn(T.RUN_NAME, self.reg.values)


class TrayMode(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_flag_detected(self):
        with mock.patch.object(sys, "argv", ["panel.exe", "--tray"]):
            self.assertTrue(T.tray_mode())
        with mock.patch.object(sys, "argv", ["panel.exe"]):
            self.assertFalse(T.tray_mode())

    def test_exits_when_login_off_or_app_disabled(self):
        with mock.patch.object(sys, "argv", ["panel.exe", "--tray"]):
            self.assertEqual(T.skip_reason(), "")
            with storage.edit() as d:
                d["tray_login"] = False
            self.assertIn("выключен", T.skip_reason())
            with storage.edit() as d:
                d["tray_login"] = True
                d["disabled"] = True
            self.assertIn("отключено", T.skip_reason())

    def test_normal_start_never_skipped(self):
        with storage.edit() as d:
            d["tray_login"] = False
        with mock.patch.object(sys, "argv", ["panel.exe"]):
            self.assertEqual(T.skip_reason(), "")

    def test_grace_longer_only_in_tray_mode(self):
        with mock.patch.object(sys, "argv", ["panel.exe", "--tray"]):
            self.assertGreater(T.start_grace(60), 60)
        with mock.patch.object(sys, "argv", ["panel.exe"]):
            self.assertEqual(T.start_grace(60), 60)


class QuickMenu(unittest.TestCase):
    def cmds(self, info):
        return [i[0] for i in tray.menu_items(info) if i]

    def test_quick_items_only_with_data(self):
        self.assertNotIn(tray.CMD_CALLS, self.cmds({}))
        cmds = self.cmds({"quick": {"calls": False, "zapret": "работает"}})
        for c in (tray.CMD_CALLS, tray.CMD_ZAPRET, tray.CMD_CHECK):
            self.assertIn(c, cmds)

    def test_labels_follow_state(self):
        def item(info, cmd):
            return [i for i in tray.menu_items(info) if i and i[0] == cmd][0]
        on = {"quick": {"calls": True, "zapret": "работает"}}
        off = {"quick": {"calls": False, "zapret": "остановлена"}}
        self.assertIn("выключить", item(on, tray.CMD_CALLS)[1])
        self.assertIn("включить", item(off, tray.CMD_CALLS)[1])
        self.assertEqual(item(on, tray.CMD_ZAPRET)[1], "zapret: выключить")
        self.assertEqual(item(off, tray.CMD_ZAPRET)[1], "zapret: включить")

    def test_zapret_missing_is_greyed(self):
        z = [i for i in tray.menu_items({"quick": {"calls": False, "zapret": None}})
             if i and i[0] == tray.CMD_ZAPRET][0]
        self.assertFalse(z[2])

    def test_menu_info_reads_zapret_only_when_installed(self):
        with mock.patch.object(T, "zapret_installed", lambda: False):
            self.assertIsNone(T.menu_info({})["quick"]["zapret"])
        import zapret
        with mock.patch.object(T, "zapret_installed", lambda: True), \
                mock.patch.object(zapret, "service_state", lambda: "работает"):
            self.assertEqual(T.menu_info({})["quick"]["zapret"], "работает")

    def test_commands_run_the_right_action(self):
        calls = []
        said = []
        with mock.patch.object(T, "toggle_calls", lambda: calls.append("calls") or (True, "звонки ок")), \
                mock.patch.object(T, "toggle_zapret", lambda: calls.append("zapret") or (True, "z ок")), \
                mock.patch.object(T, "check_now", lambda: calls.append("check") or (True, "итог")), \
                mock.patch.object(T, "_say", said.append):
            for c in (tray.CMD_CALLS, tray.CMD_ZAPRET, tray.CMD_CHECK):
                T.on_command(c)
        self.assertEqual(calls, ["calls", "zapret", "check"])
        self.assertEqual(said, ["звонки ок", "z ок", "итог"])

    def test_zapret_toggle_uses_admin_script_by_state(self):
        import zapret
        seen = []

        def admin(lines, name, empty=""):
            seen.append(lines)
            return True, "готово"
        with mock.patch.object(install, "_run_admin", admin):
            with mock.patch.object(zapret, "service_state", lambda: "работает"):
                T.toggle_zapret()
            with mock.patch.object(zapret, "service_state", lambda: "остановлена"):
                T.toggle_zapret()
            with mock.patch.object(zapret, "service_state", lambda: "нет"):
                ok, msg = T.toggle_zapret()
        self.assertIs(seen[0], install.ZAPRET_OFF)
        self.assertIs(seen[1], install.ZAPRET_ON)
        self.assertEqual(len(seen), 2, "без службы права не просим")
        self.assertFalse(ok)

    def test_calls_toggle_follows_flag(self):
        import calls
        seen = []
        S.reset_store()
        with mock.patch.object(calls, "enable", lambda: seen.append("on") or (True, "")), \
                mock.patch.object(calls, "disable", lambda: seen.append("off") or (True, "")):
            T.toggle_calls()
            with storage.edit() as d:
                d["calls_tunnel"] = True
            T.toggle_calls()
        self.assertEqual(seen, ["on", "off"])

    def test_second_action_while_busy_is_refused(self):
        said = []
        T._action.acquire()
        try:
            with mock.patch.object(T, "_say", said.append):
                T.on_command(tray.CMD_CHECK)
        finally:
            T._action.release()
        self.assertIn("ещё выполняется", said[0])


if __name__ == "__main__":
    unittest.main()

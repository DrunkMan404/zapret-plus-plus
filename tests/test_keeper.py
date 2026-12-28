# -*- coding: utf-8 -*-
"""Фоновый сторож ядра, автозапуск и замена ядра без прав администратора.

Ничего настоящего не трогаем: ядро, прокси, Планировщик и реестр подменены,
файлы - во временной папке (support.py).
"""

import io
import os
import sys
import unittest
import xml.etree.ElementTree as ET
import zipfile

import support as S
import install
import keeper
import regtools
import storage


class FakeEnv:
    """Руки сторожа, которые только запоминают, что их просили сделать."""

    def __init__(self):
        self.is_disabled = False
        self.is_held = False
        self.alive = True
        self.start_ok = True
        self.ours = True              # системный прокси смотрит на наш порт
        self.calls = []
        self.jobs = 0

    def disabled(self):
        return self.is_disabled

    def held(self):
        return self.is_held

    def core_alive(self):
        return self.alive

    def start_core(self):
        self.calls.append("start")
        if self.start_ok:
            self.alive = True
            return True, "ядро запущено"
        return False, "ядро запустилось и сразу упало"

    def proxy_ours(self):
        return self.ours

    def has_pins(self):
        return getattr(self, "pinned", False)

    def proxy_off(self):
        self.calls.append("proxy_off")

    def proxy_on(self):
        self.calls.append("proxy_on")

    def log(self, text):
        self.calls.append("log")

    def background(self, fn):
        self.jobs += 1

    def refresh_subscriptions(self):
        pass

    def did(self, what):
        return self.calls.count(what)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(**kw):
    env, clock = FakeEnv(), Clock()
    for k, v in kw.items():
        setattr(env, k, v)
    return keeper.Keeper(env, now=clock), env, clock


class Decisions(unittest.TestCase):
    def test_alive_core_is_left_alone(self):
        k, env, _ = make()
        for _ in range(5):
            self.assertEqual(k.step(), "alive")
        self.assertEqual(env.did("start"), 0)

    def test_dead_core_is_restarted_after_two_polls(self):
        # Первая проверка - «подождём»: панель могла перезапускать ядро сама
        k, env, _ = make()
        self.assertEqual(k.step(), "alive")       # ядро уже работало
        env.alive = False
        self.assertEqual(k.step(), "waiting")
        self.assertEqual(env.did("start"), 0)
        self.assertEqual(k.step(), "started")
        self.assertEqual(env.did("start"), 1)
        self.assertEqual(env.did("proxy_off"), 0, "ядро поднялось - прокси трогать нельзя")

    def test_core_is_started_at_once_after_login(self):
        # Ядра ещё не видели (вход в Windows): ждать две проверки, то есть 8 секунд, незачем
        k, env, _ = make(alive=False)
        self.assertEqual(k.step(), "started")
        self.assertEqual(env.did("start"), 1)

    def test_panel_restart_is_not_raced(self):
        k, env, _ = make(alive=False, is_held=True)
        for _ in range(6):
            self.assertEqual(k.step(), "held")
        self.assertEqual(env.did("start"), 0)
        env.is_held = False
        self.assertEqual(k.step(), "waiting", "после отметки счёт проверок начинается заново")

    def test_disabled_app_is_not_touched(self):
        k, env, _ = make(alive=False, is_disabled=True)
        self.assertEqual(k.step(), "disabled")
        self.assertEqual(env.calls, [])

    def test_proxy_dropped_when_core_will_not_start(self):
        k, env, clock = make(alive=False, start_ok=False)
        events = []
        for _ in range(8):
            events.append(k.step())
            clock.t += 70            # пауза между попытками уже прошла
        self.assertIn("proxy-off", events)
        self.assertEqual(env.did("proxy_off"), 1, "снимать прокси надо один раз, а не каждый круг")
        self.assertGreaterEqual(env.did("start"), 2)

    def test_foreign_proxy_is_not_removed(self):
        # Системный прокси смотрит не на нас (Happ, v2rayN): не наше - не трогаем
        k, env, clock = make(alive=False, start_ok=False, ours=False)
        for _ in range(8):
            k.step()
            clock.t += 70
        self.assertEqual(env.did("proxy_off"), 0)

    def test_pinned_groups_keep_proxy_after_repeated_failures(self):
        k, env, clock = make(alive=False, start_ok=False, pinned=True)
        for _ in range(6):
            k.step()
            clock.t += 70
        self.assertGreater(env.did("start"), 2)
        self.assertEqual(env.did("proxy_off"), 0)

    def test_proxy_returns_when_core_revives(self):
        k, env, clock = make(alive=False, start_ok=False)
        for _ in range(6):
            k.step()
            clock.t += 70
        self.assertEqual(env.did("proxy_off"), 1)
        env.alive = True
        self.assertEqual(k.step(), "proxy-on")
        k.step()
        self.assertEqual(env.did("proxy_on"), 1, "возвращать прокси надо один раз")

    def test_retries_are_spaced_out(self):
        k, env, clock = make(alive=False, start_ok=False)
        k.step()                      # waiting
        k.step()                      # первая попытка, неудача
        starts = env.did("start")
        self.assertEqual(k.step(), "backoff", "сразу долбить ядро заново нельзя")
        self.assertEqual(env.did("start"), starts)
        clock.t += 6
        k.step()
        self.assertEqual(env.did("start"), starts + 1)

    def test_subscriptions_are_refreshed_in_background(self):
        k, env, clock = make()
        self.assertEqual(k.step(), "alive", "сразу после запуска подписки не трогаем")
        clock.t += keeper.SUBS_EVERY + 100
        self.assertEqual(k.step(), "subs")
        self.assertEqual(env.jobs, 1)
        self.assertEqual(k.step(), "alive", "следующий раз - через полчаса, а не каждый круг")
        self.assertEqual(env.jobs, 1)


class HoldFile(unittest.TestCase):
    def tearDown(self):
        keeper.hold(0)

    def test_hold_and_release(self):
        self.assertFalse(keeper.held())
        keeper.hold(30)
        self.assertTrue(keeper.held())
        keeper.hold(0)
        self.assertFalse(keeper.held())

    def test_hold_expires_by_itself(self):
        # Панель упала посреди перезапуска - сторож не должен ждать вечно
        keeper.hold(1)
        self.assertFalse(keeper.held(now=__import__("time").time() + 5))

    def test_restart_holds_keeper_and_releases(self):
        seen = []
        saved = (install.stop_xray, install._start_own)
        install.stop_xray = lambda: (seen.append(keeper.held()) or (1, False))
        install._start_own = lambda: (seen.append(keeper.held()) or (True, "ok"))
        try:
            ok, _ = install.restart()
        finally:
            install.stop_xray, install._start_own = saved
        self.assertTrue(ok)
        self.assertEqual(seen, [True, True], "на время перезапуска сторож обязан ждать")
        self.assertFalse(keeper.held(), "после перезапуска отметка снимается")

    def test_background_restart_never_asks_for_admin(self):
        asked = []
        saved = (install.stop_xray, install.release_system)
        install.stop_xray = lambda: (0, True)         # ядро держит задача SYSTEM
        install.release_system = lambda *a, **k: asked.append(1) or (True, "")
        try:
            ok, _ = install.restart(allow_admin=False)
        finally:
            install.stop_xray, install.release_system = saved
        self.assertFalse(ok)
        self.assertEqual(asked, [], "у сторожа нет окна - запрашивать UAC некому")


class Command(unittest.TestCase):
    def test_frozen_runs_own_exe(self):
        sys.frozen = True
        try:
            cmd = keeper.command()
        finally:
            del sys.frozen
        self.assertEqual(cmd, [storage.EXE_PATH, "--daemon"])

    def test_source_runs_server_py(self):
        cmd = keeper.command()
        self.assertEqual(cmd[-1], "--daemon")
        self.assertTrue(cmd[-2].endswith("server.py"))


class Autostart(unittest.TestCase):
    """ensure_autostart: задача планировщика, запасной путь через Run, тишина при готовом."""

    def setUp(self):
        S.reset_store()
        self.run = {}                 # поддельный раздел Run
        self.tasks = set()
        self.registered = []
        self.saved = {}
        patches = {
            (regtools, "task_registered"): lambda name: name in self.tasks,
            (regtools, "run_value"): lambda name: self.run.get(name, ""),
            (regtools, "set_run_value"): lambda name, v: self.run.__setitem__(name, v),
            (regtools, "del_run_value"): lambda name: self.run.pop(name, None),
            (install, "register_task"): self._register,
            (install, "TASK_MARK"): os.path.join(S.TMP, "core-task.txt"),
        }
        for (mod, name), fn in patches.items():
            self.saved[(mod, name)] = getattr(mod, name)
            setattr(mod, name, fn)
        self.accept = True

    def tearDown(self):
        for (mod, name), fn in self.saved.items():
            setattr(mod, name, fn)

    def _register(self):
        self.registered.append(1)
        if self.accept:
            self.tasks.add(install.TASK_CORE)
            return True, ""
        return False, "Отказано в доступе"

    def test_installs_task_and_drops_old_run_entry(self):
        self.run[install.RUN_NAME] = 'wscript.exe "C:\\x\\run-hidden.vbs"'
        text = install.ensure_autostart()
        self.assertIn("задача планировщика", text)
        self.assertIn(install.TASK_CORE, self.tasks)
        self.assertNotIn(install.RUN_NAME, self.run, "иначе ядро поднимали бы двое")

    def test_second_call_does_nothing(self):
        install.ensure_autostart()
        self.assertEqual(install.ensure_autostart(), "")
        self.assertEqual(len(self.registered), 1, "лишний schtasks при каждом запуске панели")

    def test_moved_exe_reregisters_task(self):
        install.ensure_autostart()
        with io.open(install.TASK_MARK, "w", encoding="utf-8") as f:
            f.write("C:\\старый\\путь\\panel.exe --daemon")
        install.ensure_autostart()
        self.assertEqual(len(self.registered), 2, "после переезда exe задача указывала бы в пустоту")

    def test_falls_back_to_run_key(self):
        self.accept = False
        text = install.ensure_autostart()
        self.assertIn("через реестр", text)
        self.assertIn("--daemon", self.run[install.RUN_NAME])
        self.assertTrue(install.autostart_on())

    def test_task_xml_is_valid_and_unprivileged(self):
        xml = install._task_xml([r"C:\Мои & программы\panel.exe", "--daemon"])
        root = ET.fromstring(xml.split("?>", 1)[1])
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.find(".//t:RunLevel", ns).text, "LeastPrivilege",
                         "задача не должна просить права администратора")
        self.assertEqual(root.find(".//t:Command", ns).text, r"C:\Мои & программы\panel.exe")
        self.assertEqual(root.find(".//t:Arguments", ns).text, "--daemon")
        restart = root.find(".//t:RestartOnFailure", ns)
        self.assertIsNotNone(restart, "без перезапуска при сбое сторожа некому поднять")
        self.assertEqual(root.find(".//t:ExecutionTimeLimit", ns).text, "PT0S",
                         "по умолчанию Планировщик убивает задачу через 72 часа")
        self.assertIsNotNone(root.find(".//t:LogonTrigger", ns))


class CoreReplacement(unittest.TestCase):
    """Замена ядра: без запроса прав, кроме ядра от SYSTEM; и без задачи xray."""

    def setUp(self):
        S.reset_store()
        self.zip = os.path.join(S.TMP, "core.zip")
        with zipfile.ZipFile(self.zip, "w") as z:
            for name in ("xray.exe", "geoip.dat", "geosite.dat", "wintun.dll"):
                z.writestr("Xray-windows-64/" + name, b"new-" + name.encode())
        self.admin = []
        self.started = []
        self.stop = (0, False)
        self.saved = {}
        patches = {
            "verify_core_zip": lambda zip_path, tag="": (True, ""),
            "stop_xray": lambda: self.stop,
            "_run_admin": lambda body, name, empty="": self.admin.append(name) or (True, "ok"),
            "_start_own": lambda: self.started.append(1) or (True, "ядро запущено"),
        }
        for name, fn in patches.items():
            self.saved[name] = getattr(install, name)
            setattr(install, name, fn)

    def tearDown(self):
        for name, fn in self.saved.items():
            setattr(install, name, fn)

    def test_first_install_needs_no_admin_and_no_restart(self):
        ok, msg = install.replace_core(self.zip, "v26.1.1")
        self.assertTrue(ok, msg)
        self.assertEqual(self.admin, [], "на чистой машине lite спрашивал UAC при первом запуске")
        self.assertEqual(self.started, [], "ядро не работало - запускать нечего")
        with io.open(os.path.join(install.XRAY_DIR, "xray.exe"), "rb") as f:
            self.assertEqual(f.read(), b"new-xray.exe")
        self.assertTrue(os.path.isfile(os.path.join(install.XRAY_DIR, "wintun.dll")))

    def test_running_core_is_restarted_by_us(self):
        self.stop = (1, False)
        ok, msg = install.replace_core(self.zip, "v26.1.1")
        self.assertTrue(ok, msg)
        self.assertEqual(self.admin, [])
        self.assertEqual(self.started, [1], "после замены ядро должно подняться само")
        self.assertFalse(keeper.held(), "сторож не должен остаться в ожидании")

    def test_system_core_still_needs_admin(self):
        self.stop = (0, True)
        ok, msg = install.replace_core(self.zip, "v26.1.1")
        self.assertTrue(ok, msg)
        self.assertEqual(self.admin, ["xray-core"])
        self.assertEqual(self.started, [1])

    def test_no_dead_scheduler_task_in_code(self):
        with io.open(os.path.join(S.APP, "install.py"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("schtasks /run", text,
                         "задачи xray больше нет: после обновления ядро не поднималось")


class FileLockAcrossProcesses(unittest.TestCase):
    """panel.exe и сторож правят один profiles.json: правки не должны теряться."""

    def test_edits_from_two_processes_do_not_lose_updates(self):
        import subprocess
        S.reset_store()
        storage.save({"profiles": [], "counter": 0})
        code = (
            "import sys; sys.path.insert(0, %r); import storage\n"
            "for _ in range(40):\n"
            "    with storage.edit() as d:\n"
            "        d['counter'] = d.get('counter', 0) + 1\n" % S.APP)
        env = dict(os.environ, ZAPRETPP_DATA=S.TMP, PYTHONUTF8="1")
        child = subprocess.Popen([sys.executable, "-c", code], env=env)
        for _ in range(40):
            with storage.edit() as d:
                d["counter"] = d.get("counter", 0) + 1
        self.assertEqual(child.wait(timeout=120), 0)
        self.assertEqual(storage.load()["counter"], 80)

    def test_nested_edit_does_not_deadlock(self):
        # Вложенной правки в коде нет, но вечно ждать самих себя замок не должен
        S.reset_store()
        with storage.edit() as outer:
            outer["x"] = 1
            with storage.edit() as inner:
                inner["y"] = 2
        self.assertEqual(storage.load().get("x"), 1)


if __name__ == "__main__":
    unittest.main()

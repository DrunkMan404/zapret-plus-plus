# -*- coding: utf-8 -*-
"""Группа 2: фоновый шаг наблюдения (tick) на поддельном окружении, записи
в историю из zapret.autopick/install_service, игровой фильтр, проверка сайтов."""

import os
import shutil
import tempfile
import unittest
import urllib.error

import support as S
import dpi_api as D
import zapret


class Store:
    def __init__(self):
        self.data = {}

    def load(self):
        import copy
        return copy.deepcopy(self.data)

    def save(self, d):
        import copy
        self.data = copy.deepcopy(d)


class FakeEnv:
    def __init__(self, ok=12, total=12, admin=False, running=True):
        self.ok, self.total, self.admin, self.running = ok, total, admin, running
        self.picks, self.notes, self.latest_calls = [], [], 0
        self.tag, self.have = "1.0.0", "1.0.0"

    def folder(self):
        return "C:\\fake"

    def service_running(self):
        return self.running

    def probe(self, folder):
        return self.ok, self.total

    def is_admin(self):
        return self.admin

    def pick(self, folder):
        self.picks.append(folder)
        return True, "OK"

    def latest(self):
        self.latest_calls += 1
        return self.tag

    def installed(self, folder):
        return self.have

    def notify(self, kind, title, text):
        self.notes.append(kind)


T0 = 100 * 86400


class Tick(unittest.TestCase):
    def setUp(self):
        self.store, self.env = Store(), FakeEnv()

    def run_at(self, now):
        return D.tick(self.env, self.store, now)

    def test_healthy_nothing_happens(self):
        self.assertEqual(self.run_at(T0), [])
        self.assertEqual(self.store.data["health"]["status"], "good")
        self.assertEqual(self.env.notes, [])

    def test_no_check_before_next_at(self):
        self.run_at(T0)
        self.env.ok = 0
        self.run_at(T0 + 60)
        self.assertEqual(self.store.data["health"]["status"], "good", "рано, второй раз не проверяли")

    def test_first_bad_is_rechecked_soon_not_reported(self):
        self.env.ok = 2
        self.run_at(T0)
        self.assertEqual(self.store.data["health"]["status"], "suspect")
        self.assertEqual(self.store.data["health"]["next_at"], T0 + D.RECHECK_AFTER)
        self.assertEqual(self.env.notes, [])
        self.assertNotIn("pending", self.store.data)

    def test_second_bad_suggests_once_and_notifies_once(self):
        self.env.ok = 2
        self.run_at(T0)
        ev = self.run_at(T0 + D.RECHECK_AFTER)
        self.assertEqual(ev, ["suggest"])
        self.assertIn("pending", self.store.data)
        self.assertEqual(self.env.picks, [], "без переключателя сам не подбирает")
        self.run_at(T0 + D.RECHECK_AFTER + D.HEALTH_EVERY)
        self.assertEqual(self.env.notes.count("dpi-degraded"), 1, "уведомление не повторяется")

    def test_auto_with_admin_picks_and_sets_pause(self):
        self.store.data = {"settings": {"auto_pick": True}}
        self.env.admin = True
        self.env.ok = 1
        self.run_at(T0)
        ev = self.run_at(T0 + D.RECHECK_AFTER)
        self.assertEqual(ev, ["auto"])
        self.assertEqual(len(self.env.picks), 1)
        self.assertEqual(self.store.data["last_attempt"], T0 + D.RECHECK_AFTER)
        # через два часа всё ещё плохо, но сутки не прошли: только предложение
        ev = self.run_at(T0 + D.RECHECK_AFTER + D.HEALTH_EVERY)
        self.assertEqual(len(self.env.picks), 1)
        self.assertNotIn("auto", ev)

    def test_auto_without_admin_never_picks(self):
        self.store.data = {"settings": {"auto_pick": True}}
        self.env.admin = False
        self.env.ok = 1
        self.run_at(T0)
        self.run_at(T0 + D.RECHECK_AFTER)
        self.assertEqual(self.env.picks, [])
        self.assertIn("pending", self.store.data)

    def test_recovery_clears_pending(self):
        self.env.ok = 1
        self.run_at(T0)
        self.run_at(T0 + D.RECHECK_AFTER)
        self.env.ok = 12
        self.run_at(T0 + D.RECHECK_AFTER + D.HEALTH_EVERY)
        self.assertNotIn("pending", self.store.data)

    def test_offline_is_not_blamed(self):
        self.env.ok = 0
        for i in range(3):
            self.run_at(T0 + i * D.HEALTH_EVERY)
        self.assertNotIn("pending", self.store.data)
        self.assertEqual(self.env.notes, [])

    def test_service_not_running_skips_probe(self):
        self.env.running = False
        self.env.ok = 0
        self.run_at(T0)
        self.assertEqual(self.store.data["health"]["status"], "no-service")

    def test_update_checked_once_a_day_and_notified_once(self):
        self.env.tag = "1.1.0"
        self.run_at(T0)
        self.assertTrue(self.store.data["update"]["outdated"])
        self.assertEqual(self.env.notes.count("dpi-update"), 1)
        self.run_at(T0 + 3600)
        self.run_at(T0 + 7200)
        self.assertEqual(self.env.latest_calls, 1, "в сеть не чаще раза в сутки")
        self.run_at(T0 + D.DAY + 1)
        self.assertEqual(self.env.latest_calls, 2)
        self.assertEqual(self.env.notes.count("dpi-update"), 1, "о той же версии молчим")

    def test_update_failure_does_not_crash(self):
        def boom():
            raise OSError("нет сети")
        self.env.latest = boom
        self.run_at(T0)
        self.assertFalse(self.store.data["update"]["outdated"])


class Probe(unittest.TestCase):
    class Opener:
        def __init__(self, behaviour):
            self.behaviour = behaviour

        def open(self, req, timeout=0):
            what = self.behaviour(req.full_url)
            if what == "http":
                raise urllib.error.HTTPError(req.full_url, 403, "no", {}, None)
            if what == "reset":
                raise ConnectionResetError()
            if what == "timeout":
                raise TimeoutError()

            class R:
                def close(self):
                    pass
            return R()

    def test_counts_reachable_including_http_errors(self):
        targets = [("a", "https://a"), ("b", "https://b"), ("c", "https://c"), ("d", "https://d")]
        beh = {"https://a": "ok", "https://b": "http", "https://c": "reset", "https://d": "timeout"}
        ok, total = D.probe("x", opener=self.Opener(lambda u: beh[u]), targets=targets)
        self.assertEqual((ok, total), (2, 4))

    def test_no_targets(self):
        self.assertEqual(D.probe("x", opener=self.Opener(lambda u: "ok"), targets=[]), (0, 0))


class Fixture(unittest.TestCase):
    """Подмена zapret: поддельная папка, без админских действий."""

    def setUp(self):
        S.reset_store()
        self.root = tempfile.mkdtemp(prefix="zpp-dpi-z-")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "lists"))
        os.makedirs(os.path.join(self.root, "utils"))
        os.makedirs(os.path.join(self.root, "bin"))
        with open(os.path.join(self.root, "service.bat"), "w") as f:
            f.write("set LOCAL_VERSION=1.0.0\n")
        with open(os.path.join(self.root, "general.bat"), "w", encoding="utf-8") as f:
            f.write('start "z" /min "%BIN%winws.exe" --wf-tcp=80,443\r\n')
        with open(os.path.join(self.root, "general (ALT).bat"), "w", encoding="utf-8") as f:
            f.write('start "z" /min "%BIN%winws.exe" --wf-tcp=80,443,%GameFilterTCP%\r\n')
        self.saved = {n: getattr(zapret, n) for n in
                      ("_run_elevated", "current_strategy", "MANAGED_DIR")}
        zapret.MANAGED_DIR = self.root
        self.addCleanup(self.restore)

    def restore(self):
        for n, v in self.saved.items():
            setattr(zapret, n, v)


class GameFilterOneAction(Fixture):
    def test_mode_written_and_service_reinstalled_with_same_strategy(self):
        seen = []
        zapret._run_elevated = lambda body, wait=90: seen.append(body) or (True, "OK: служба поставлена")
        zapret.current_strategy = lambda: "general (ALT)"
        saved = D._service_values
        D._service_values = lambda: ("", "general (ALT)")
        self.addCleanup(setattr, D, "_service_values", saved)
        ok, msg = D.apply_game_filter(self.root, "tcp", True)
        self.assertTrue(ok, msg)
        self.assertEqual(zapret.game_filter(self.root), "tcp")
        self.assertEqual(len(seen), 1, "права запрошены один раз")
        self.assertIn("1024-65535", seen[0], "в службу попал новый режим")
        self.assertIn("general (ALT)", seen[0])

    def test_without_reinstall_only_mark(self):
        zapret._run_elevated = lambda *a, **k: self.fail("права не нужны")
        ok, msg = D.apply_game_filter(self.root, "all", False)
        self.assertTrue(ok)
        self.assertEqual(zapret.game_filter(self.root), "all")

    def test_unknown_mode_does_not_reinstall(self):
        zapret._run_elevated = lambda *a, **k: self.fail("не должно доходить до прав")
        ok, msg = D.apply_game_filter(self.root, "bogus", True)
        self.assertFalse(ok)

    def test_reinstall_without_known_strategy_refused(self):
        zapret._run_elevated = lambda *a, **k: self.fail("не должно доходить до прав")
        zapret.current_strategy = lambda: ""
        saved = D._service_values
        D._service_values = lambda: ("", "")
        self.addCleanup(setattr, D, "_service_values", saved)
        ok, msg = D.reinstall_service(self.root)
        self.assertFalse(ok)


class HistoryHooks(Fixture):
    def test_install_service_records_history(self):
        zapret.current_strategy = lambda: "general"
        zapret._run_elevated = lambda body, wait=90: (True, "OK: служба поставлена")
        ok, _ = zapret.install_service(self.root, "general (ALT).bat")
        self.assertTrue(ok)
        row = D.history_read()[0]
        self.assertEqual((row["strategy"], row["previous"], row["source"]),
                         ("general (ALT)", "general", "install"))

    def test_autopick_records_result_and_source(self):
        zapret.current_strategy = lambda: "general"
        zapret._run_elevated = lambda body, wait=90: (
            True, "OK: выбрана general (ALT) (30 из 36 проверок, загрузка 20 из 24)")
        ok, msg = zapret.autopick(self.root, source="auto")
        self.assertTrue(ok, msg)
        row = D.history_read()[0]
        self.assertEqual((row["strategy"], row["score"], row["total"], row["source"]),
                         ("general (ALT)", 30, 36, "auto"))

    def test_autopick_failure_records_and_keeps_previous(self):
        zapret.current_strategy = lambda: "general"
        zapret._run_elevated = lambda body, wait=90: (False, "ОШИБКА: ничего не открылось")
        ok, msg = zapret.autopick(self.root)
        self.assertFalse(ok)
        row = D.history_read()[0]
        self.assertFalse(row["ok"])
        self.assertEqual(row["strategy"], "general")
        self.assertEqual(row["source"], "manual")
        self.assertGreater(D.load_state()["last_attempt"], 0, "после неудачи автоподбор на паузе")


if __name__ == "__main__":
    unittest.main()

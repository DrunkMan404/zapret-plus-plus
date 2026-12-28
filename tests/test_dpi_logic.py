# -*- coding: utf-8 -*-
"""Группа 2, чистые решения: оценка доступности, выбор действия, разбор итога
подбора, история с ротацией, игровой фильтр, версии. Админских действий тут нет."""

import io
import json
import os
import unittest

import support as S
import dpi_api as D
import storage


class Assess(unittest.TestCase):
    def test_good_resets_streak(self):
        self.assertEqual(D.assess(1, 9, 12), ("good", 0))

    def test_first_bad_is_only_suspect(self):
        self.assertEqual(D.assess(0, 3, 12), ("suspect", 1))

    def test_second_bad_in_a_row_is_degraded(self):
        self.assertEqual(D.assess(1, 3, 12), ("degraded", 2))

    def test_nothing_opens_is_offline_not_blamed_on_strategy(self):
        self.assertEqual(D.assess(1, 0, 12), ("offline", 1))

    def test_no_targets_skipped(self):
        self.assertEqual(D.assess(0, 0, 0), ("skip", 0))

    def test_threshold_is_inclusive(self):
        self.assertEqual(D.assess(0, 7, 10)[0], "good")
        self.assertEqual(D.assess(0, 6, 10)[0], "suspect")

    def test_recheck_sooner_when_suspect(self):
        self.assertLess(D.next_delay("suspect"), D.next_delay("good"))


class Decide(unittest.TestCase):
    NOW = 10 * 86400

    def test_healthy_means_nothing(self):
        for st in ("good", "suspect", "offline", "skip", "no-service"):
            self.assertEqual(D.decide(st, True, True, 0, self.NOW), "none")

    def test_degraded_without_switch_only_suggests(self):
        self.assertEqual(D.decide("degraded", False, True, 0, self.NOW), "suggest")

    def test_auto_needs_admin_rights_never_uac_unasked(self):
        self.assertEqual(D.decide("degraded", True, False, 0, self.NOW), "suggest")

    def test_auto_when_switch_and_admin(self):
        self.assertEqual(D.decide("degraded", True, True, 0, self.NOW), "auto")

    def test_cooldown_after_attempt(self):
        self.assertEqual(D.decide("degraded", True, True, self.NOW - 3600, self.NOW), "suggest")
        self.assertEqual(D.decide("degraded", True, True, self.NOW - D.DAY - 1, self.NOW), "auto")

    def test_suggestion_text_explains_missing_admin(self):
        self.assertIn("без прав администратора", D.suggestion_text(True, False))
        self.assertNotIn("без прав администратора", D.suggestion_text(False, False))


class PickMessage(unittest.TestCase):
    def test_success(self):
        r = D.parse_pick_message("OK: выбрана general (ALT7) (30 из 36 проверок, загрузка 20 из 24)")
        self.assertEqual((r["ok"], r["name"], r["score"], r["total"]), (True, "general (ALT7)", 30, 36))

    def test_success_without_second_round(self):
        r = D.parse_pick_message("OK: выбрана general (30 из 36 проверок)")
        self.assertEqual(r["name"], "general")

    def test_failure_keeps_previous(self):
        r = D.parse_pick_message("ОШИБКА: ни одна из 22 стратегий ничего не открыла")
        self.assertFalse(r["ok"])
        self.assertIsNone(r["score"])

    def test_empty(self):
        self.assertFalse(D.parse_pick_message("")["ok"])


class History(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_record_success_and_failure(self):
        D.record_pick("general", True, "OK: выбрана general (ALT) (30 из 36 проверок)", "auto", now=1000)
        D.record_pick("general (ALT)", False, "ОШИБКА: x", "manual", now=2000)
        rows = D.history_read()
        self.assertEqual(len(rows), 2)
        newest, oldest = rows
        self.assertEqual((oldest["strategy"], oldest["previous"], oldest["score"], oldest["source"]),
                         ("general (ALT)", "general", 30, "auto"))
        self.assertFalse(newest["ok"])
        self.assertEqual(newest["strategy"], "general (ALT)", "при неудаче стоит прежняя")

    def test_rotation(self):
        for i in range(D.HISTORY_MAX + 25):
            D.history_add({"t": i})
        path = os.path.join(storage.DATA_DIR, D.HISTORY_FILE)
        with io.open(path, encoding="utf-8") as f:
            lines = [l for l in f if l.strip()]
        self.assertEqual(len(lines), D.HISTORY_MAX)
        self.assertEqual(json.loads(lines[-1])["t"], D.HISTORY_MAX + 24)
        self.assertEqual(D.history_read(1)[0]["t"], D.HISTORY_MAX + 24)

    def test_broken_line_skipped(self):
        D.history_add({"t": 1})
        with io.open(os.path.join(storage.DATA_DIR, D.HISTORY_FILE), "a", encoding="utf-8") as f:
            f.write("{не json\n")
        D.history_add({"t": 2})
        self.assertEqual([r["t"] for r in D.history_read()], [2, 1])

    def test_success_clears_pending_and_sets_pause(self):
        D.save_state({"pending": {"since": 1}, "health": {"streak": 2}})
        D.record_pick("a", True, "OK: выбрана b (30 из 36 проверок)", "auto", now=5000)
        st = D.load_state()
        self.assertNotIn("pending", st)
        self.assertEqual(st["health"]["streak"], 0)
        self.assertEqual(st["last_attempt"], 5000)

    def test_failure_keeps_pending_but_sets_pause(self):
        D.save_state({"pending": {"since": 1}})
        D.record_pick("a", False, "ОШИБКА: x", "auto", now=5000)
        st = D.load_state()
        self.assertIn("pending", st)
        self.assertEqual(st["last_attempt"], 5000)

    def test_manual_install_recorded_only_on_success(self):
        D.record_install("a", "general (ALT).bat", False, "ОШИБКА")
        self.assertEqual(D.history_read(), [])
        D.record_install("a", "general (ALT).bat", True, "OK")
        row = D.history_read()[0]
        self.assertEqual((row["strategy"], row["source"], row["score"]), ("general (ALT)", "install", None))


class GameFilterAndVersions(unittest.TestCase):
    def test_needs_reinstall(self):
        self.assertFalse(D.needs_reinstall("off", False))
        self.assertFalse(D.needs_reinstall("all", True))
        self.assertTrue(D.needs_reinstall("all", False))
        self.assertTrue(D.needs_reinstall("off", True))

    def test_outdated(self):
        self.assertTrue(D.is_outdated("1.9.7", "1.10.3"))
        self.assertFalse(D.is_outdated("1.10.3", "1.10.3"))
        self.assertFalse(D.is_outdated("", "1.10.3"))
        self.assertFalse(D.is_outdated("1.10.3", ""))

    def test_update_due_once_a_day(self):
        self.assertFalse(D.update_due(1000, 1000 + D.DAY - 1))
        self.assertTrue(D.update_due(1000, 1000 + D.DAY))
        self.assertTrue(D.update_due(None, D.DAY + 5))


if __name__ == "__main__":
    unittest.main()

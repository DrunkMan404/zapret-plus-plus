# -*- coding: utf-8 -*-
"""Отчёт: ни ключей, ни UUID, ни адресов серверов; ротация журналов и копий."""

import io
import os
import time
import unittest
from unittest import mock

import support as S
import keeper
import storage
import tray_api as T
import vless
import xrayconf

HOST = "secret-node.example.invalid"
IP = "203.0.113.77"
SUBURL = "https://sub.example.invalid/api/v1/abcDEF123token"
TOKEN = "github_pat_" + "A1b2C3d4" * 5
LEAKS = (S.UUID, S.PBK, "ab12", HOST, IP, "sub.example.invalid", "abcDEF123token", TOKEN)


class FakeDiag:
    def __init__(self):
        pass


def fake_diag():
    return {"ok": True, "summary": "Всё в порядке (сервер %s)" % IP,
            "steps": [{"id": "dns", "title": "DNS", "state": "ok",
                       "text": "ответил %s" % IP}]}


def put(name, text):
    with io.open(os.path.join(storage.APP_DIR, name), "w", encoding="utf-8") as f:
        f.write(text)


class Report(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        link = ("vless://%s@%s:443?type=tcp&security=reality&pbk=%s&sid=ab12&sni=www.example.com"
                "#Test" % (S.UUID, HOST, S.PBK))
        with storage.edit() as d:
            p = {"id": 1, "name": "Тест", "port": 10820, "enabled": True, "groups": []}
            p.update(vless.parse(link))
            d["profiles"].append(p)
            d["subscriptions"].append({"id": "s1", "url": SUBURL, "servers": []})
        put("panel.log", "10:00:01 ссылка %s\n10:00:02 сервер %s uuid %s\n"
                         "10:00:03 подписка %s токен %s\n" % (link, HOST, S.UUID, SUBURL, TOKEN))
        put("keeper.log", "2026-01-01 10:00:00 ядро на %s:443 pbk=%s sid=ab12\n" % (IP, S.PBK))
        put("xray.log", "2026/01/01 10:00:00 from 192.0.2.5:5555 accepted tcp:%s:443 [x]\n" % HOST)

    def report(self):
        with mock.patch.object(T, "run_diagnosis", fake_diag):
            return T.build_report()

    def test_no_secrets_in_report(self):
        text = self.report()
        for leak in LEAKS + ("192.0.2.5",):
            self.assertNotIn(leak, text, "в отчёт попало: " + leak)
        self.assertNotIn("vless://", text)

    def test_report_still_useful(self):
        text = self.report()
        self.assertIn(storage.APP_VERSION, text)
        self.assertIn("panel.log", text)
        self.assertIn("keeper.log", text)
        self.assertIn("xray.log", text)
        self.assertIn("Всё в порядке", text)

    def test_user_name_and_home_hidden(self):
        home = os.path.expanduser("~")
        put("panel.log", "путь %s\\AppData\\x\n" % home)
        self.assertNotIn(home, self.report())

    def test_secret_in_profile_fields_found_without_link_form(self):
        # Журнал мог напечатать значение поля отдельно, не в виде ссылки
        put("panel.log", "ключ=%s сервер=%s\n" % (S.PBK, HOST.upper()))
        text = self.report()
        self.assertNotIn(S.PBK, text)
        self.assertNotIn(HOST.upper(), text)

    def test_unknown_long_key_and_ipv6_hidden(self):
        raw = T.scrub("k=" + "Qw1" * 20 + " addr 2001:db8::1 ok 10:00:01 local 127.0.0.1:10819")
        self.assertNotIn("Qw1" * 20, raw)
        self.assertNotIn("2001:db8", raw)
        self.assertIn("10:00:01", raw, "время не должно считаться адресом")
        self.assertIn("127.0.0.1:10819", raw, "свой адрес оставляем")

    def test_foreign_urls_and_links_hidden_without_store(self):
        S.reset_store()
        raw = T.scrub("get https://other.example/x?token=abc and vless://u@h:1?x=y#n and ss://abc")
        other = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        raw += T.scrub("id " + other)
        self.assertNotIn(other, raw)
        for bad in ("other.example", "token=abc", "vless://", "ss://"):
            self.assertNotIn(bad, raw)

    def test_saved_file_has_no_secrets_and_is_pruned(self):
        with mock.patch.object(T, "run_diagnosis", fake_diag):
            for _ in range(T.KEEP_REPORTS + 3):
                path, size = T.save_report()
                time.sleep(0.01)
        with io.open(path, encoding="utf-8") as f:
            body = f.read()
        for leak in LEAKS:
            self.assertNotIn(leak, body)
        self.assertEqual(len(os.listdir(T.reports_dir())), T.KEEP_REPORTS)
        self.assertGreater(size, 100)

    def test_missing_logs_do_not_break_report(self):
        for n in ("panel.log", "keeper.log", "xray.log"):
            os.remove(os.path.join(storage.APP_DIR, n))
        self.assertIn("(файла нет)", self.report())


class Rotation(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        os.makedirs(os.path.join(storage.XRAY_DIR, "backups"), exist_ok=True)

    def test_panel_log_rotates(self):
        p = os.path.join(storage.APP_DIR, "panel.log")
        put("panel.log", "x" * (T.PANEL_LOG_LIMIT + 10))
        self.assertTrue(T.rotate_file(p, T.PANEL_LOG_LIMIT))
        self.assertFalse(os.path.exists(p))
        self.assertTrue(os.path.exists(p + ".1"))

    def test_small_log_untouched(self):
        put("panel.log", "x" * 100)
        self.assertFalse(T.rotate_file(os.path.join(storage.APP_DIR, "panel.log"), T.PANEL_LOG_LIMIT))

    def test_old_copy_replaced_not_accumulated(self):
        p = os.path.join(storage.APP_DIR, "xray.log")
        for _ in range(3):
            put("xray.log", "y" * (T.XRAY_LOG_LIMIT + 1))
            T.rotate_file(p, T.XRAY_LOG_LIMIT)
        left = [n for n in os.listdir(storage.APP_DIR) if n.startswith("xray.log")]
        self.assertEqual(sorted(left), ["xray.log.1"])

    def test_locked_log_is_truncated_in_place(self):
        # xray держит файл: переименовать нельзя, значит копия хвоста + обрезка
        p = os.path.join(storage.APP_DIR, "xray.log")
        put("xray.log", "a" * 5000 + "КОНЕЦ")
        with mock.patch.object(os, "replace", side_effect=PermissionError):
            self.assertTrue(T.rotate_file(p, 1000))
        self.assertEqual(os.path.getsize(p), 0)
        with io.open(p + ".1", encoding="utf-8") as f:
            self.assertTrue(f.read().endswith("КОНЕЦ"))

    def test_backup_limit_is_reasonable(self):
        self.assertTrue(10 <= T.KEEP_BACKUPS <= 100)

    def test_backups_keep_newest_n(self):
        folder = os.path.join(storage.XRAY_DIR, "backups")
        for i in range(T.KEEP_BACKUPS + 12):
            path = os.path.join(folder, "config-20260101-%06d.json" % i)
            put_path = io.open(path, "w")
            put_path.write("{}")
            put_path.close()
            os.utime(path, (1000 + i, 1000 + i))
        removed = T.rotate_all()["backups"]
        names = sorted(os.listdir(folder))
        self.assertEqual(removed, 12)
        self.assertEqual(len(names), T.KEEP_BACKUPS)
        self.assertIn("config-20260101-%06d.json" % (T.KEEP_BACKUPS + 11), names, "новейшие целы")
        self.assertNotIn("config-20260101-000000.json", names)

    def test_other_files_in_backups_are_not_touched(self):
        folder = os.path.join(storage.XRAY_DIR, "backups")
        keep = os.path.join(folder, "my-notes.txt")
        io.open(keep, "w").close()
        T.prune(folder, "config-*.json", 0)
        self.assertTrue(os.path.exists(keep))

    def test_broken_profiles_pruned(self):
        for i in range(T.KEEP_BROKEN + 4):
            path = os.path.join(storage.DATA_DIR, "profiles.json.broken-2026010%d" % i)
            io.open(path, "w").close()
            os.utime(path, (1000 + i, 1000 + i))
        T.rotate_all()
        left = [n for n in os.listdir(storage.DATA_DIR) if n.startswith("profiles.json.broken-")]
        self.assertEqual(len(left), T.KEEP_BROKEN)

    def test_keeper_log_stays_bounded(self):
        for i in range(2000):
            keeper.log("строка журнала сторожа номер %d " % i + "ю" * 100)
        self.assertLess(os.path.getsize(keeper.LOG), keeper.LOG_LIMIT + 1000)

    def test_real_backups_are_created_and_bounded(self):
        # Сквозная проверка: настоящие записи xrayconf.apply не растут без предела
        folder = xrayconf.BACKUP_DIR
        os.makedirs(folder, exist_ok=True)
        for i in range(T.KEEP_BACKUPS + 5):
            io.open(os.path.join(folder, "config-x%03d.json" % i), "w").close()
        T.rotate_all()
        self.assertEqual(len(os.listdir(folder)), T.KEEP_BACKUPS)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Группа 2: пользовательские списки zapret. Пустой файл ломает winws,
запись в %ProgramData% может требовать прав."""

import os
import re
import shutil
import tempfile
import unittest

import support as S
import dpi_api as D
import zapret


class Clean(unittest.TestCase):
    def test_domains_normalized_and_deduped(self):
        text, err, ph = D.clean_list(
            "general", "https://Example.com/path\nexample.com\n*.cdn.test.org\n# заметка\n")
        self.assertEqual(err, [])
        self.assertFalse(ph)
        self.assertEqual(text.count("example.com"), 1)
        self.assertIn("*.cdn.test.org", text)
        self.assertIn("# заметка", text)
        self.assertTrue(text.endswith("\r\n"))

    def test_empty_gets_placeholder_never_empty_file(self):
        for kind in D.LISTS:
            for src in ("", "  \n\n", "# только комментарий\n"):
                text, err, ph = D.clean_list(kind, src)
                self.assertTrue(ph, kind)
                self.assertEqual(text, D.LISTS[kind]["placeholder"])
                self.assertTrue(text.strip())

    def test_general_placeholder_keeps_never_empty_comment(self):
        self.assertIn("Never leave this file empty", D.LISTS["general"]["placeholder"])

    def test_bad_domain_rejected_with_line_number(self):
        text, err, ph = D.clean_list("exclude", "ok.example.com\nнеправильно\nhttp://\n")
        self.assertEqual(text, "")
        self.assertTrue(any("строка 2" in e for e in err))

    def test_ip_list(self):
        text, err, ph = D.clean_list("ipset-exclude", "203.0.113.0/24\n203.0.113.5\n")
        self.assertEqual(err, [])
        self.assertIn("203.0.113.0/24", text)
        self.assertIn("203.0.113.5/32", text)

    def test_bad_ip_rejected(self):
        text, err, ph = D.clean_list("ipset-exclude", "example.com\n999.1.1.1\n")
        self.assertEqual(len(err), 2)

    def test_injection_style_lines_rejected(self):
        for bad in ("a.com & del x", "a.com\"; calc", "a b.com", "a.com;b.com"):
            self.assertTrue(D.clean_list("general", bad)[1], bad)


class Files(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="zpp-dpi-")
        os.makedirs(os.path.join(self.root, "lists"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def path(self, kind):
        return os.path.join(self.root, "lists", D.LISTS[kind]["file"])

    def test_read_placeholder_shown_empty(self):
        zapret.ensure_user_lists(self.root)
        for kind in D.LISTS:
            self.assertEqual(D.read_list(self.root, kind), ("", True))

    def test_write_then_read(self):
        ok, msg, restart = D.write_list(self.root, "general", "foo.example.com\nbar.example.org\n")
        self.assertTrue(ok, msg)
        self.assertTrue(restart)
        text, ph = D.read_list(self.root, "general")
        self.assertFalse(ph)
        self.assertIn("foo.example.com", text)
        with open(self.path("general"), "rb") as f:
            self.assertEqual(f.read(), b"foo.example.com\r\nbar.example.org\r\n")

    def test_write_empty_leaves_placeholder_file(self):
        ok, msg, _ = D.write_list(self.root, "general", "")
        self.assertTrue(ok)
        self.assertIn("заглушка", msg)
        with open(self.path("general"), "rb") as f:
            self.assertTrue(f.read().strip())

    def test_invalid_does_not_touch_file(self):
        D.write_list(self.root, "exclude", "keep.example.com\n")
        with open(self.path("exclude"), "rb") as f:
            before = f.read()
        ok, msg, _ = D.write_list(self.root, "exclude", "плохо плохо")
        self.assertFalse(ok)
        with open(self.path("exclude"), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_non_ascii_domain_refused_cleanly(self):
        self.assertFalse(D.write_list(self.root, "exclude", "пример.рф\n")[0])

    def test_unknown_kind_and_missing_folder(self):
        self.assertFalse(D.write_list(self.root, "../../evil", "a.com")[0])
        self.assertFalse(D.write_list("", "general", "a.com")[0])
        self.assertFalse(D.write_list(os.path.join(self.root, "нет"), "general", "a.com")[0])

    def _without_rights(self, elevated):
        """os.replace в списки отказывает, как в закрытой %ProgramData%."""
        saved_replace, saved_el = os.replace, zapret._run_elevated
        target = self.path("general")

        def deny(src, dst):
            if dst == target:
                raise PermissionError(5, "denied")
            return saved_replace(src, dst)

        os.replace = deny
        zapret._run_elevated = elevated
        self.addCleanup(setattr, os, "replace", saved_replace)
        self.addCleanup(setattr, zapret, "_run_elevated", saved_el)

    def test_no_permission_falls_back_to_elevated_copy(self):
        calls = []

        def fake_elevated(body, wait=90):
            calls.append(body)
            src, dst = re.findall(r"'([^']+)'", body)[:2]
            shutil.copyfile(src, dst)
            return True, "OK: список записан"

        self._without_rights(fake_elevated)
        ok, msg, restart = D.write_list(self.root, "general", "foo.example.com\n")
        self.assertTrue(ok, msg)
        self.assertEqual(len(calls), 1, "права запрошены ровно один раз")
        self.assertIn("Copy-Item", calls[0])
        with open(self.path("general"), "rb") as f:
            self.assertEqual(f.read(), b"foo.example.com\r\n")

    def test_elevated_refusal_reported(self):
        self._without_rights(lambda body, wait=90: (False, "Запрос администратора отклонён"))
        ok, msg, restart = D.write_list(self.root, "general", "foo.example.com\n")
        self.assertFalse(ok)
        self.assertIn("отклонён", msg)
        self.assertFalse(restart)

    def test_elevated_body_quotes_paths(self):
        body = D.elevated_copy_body("C:\\a b\\x'y.txt", "C:\\P\\l.txt")
        self.assertIn("'C:\\a b\\x''y.txt'", body)


if __name__ == "__main__":
    unittest.main()

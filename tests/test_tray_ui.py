# -*- coding: utf-8 -*-
"""Окно Группы 1: разметка, id, запросы с ключом, подключение скриптов."""

import io
import os
import re
import shutil
import subprocess
import unittest

import support as S

STATIC = os.path.join(S.APP, "static")


def read(name):
    with io.open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


class TrayUi(unittest.TestCase):
    def test_script_connected_after_app(self):
        html = read("index.html")
        self.assertIn("/static/tray.js", html)
        self.assertLess(html.index("/static/app.js"), html.index("/static/tray.js"))

    def test_ids_exist(self):
        html = read("index.html")
        ids = set(re.findall(r'getElementById\("([^"]+)"\)', read("tray.js")))
        self.assertTrue(ids)
        self.assertEqual([i for i in sorted(ids) if 'id="%s"' % i not in html], [])

    def test_requests_only_through_api(self):
        js = read("tray.js")
        self.assertNotIn("fetch(", js, "POST без ключа сервер отвергнет, ходим через api()")
        for path in ("/api/tray/status", "/api/tray/login", "/api/tray/diagnose", "/api/tray/report"):
            self.assertIn(path, js)

    def test_styles_in_own_block(self):
        css = read("style.css")
        self.assertIn("Группа 1", css)
        self.assertIn(".g1-check", css)

    def test_syntax(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("нет node")
        r = subprocess.run([node, "--check", os.path.join(STATIC, "tray.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_server_wiring_is_minimal(self):
        with io.open(os.path.join(S.APP, "server.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("tray_api.GET_PATHS", src)
        self.assertIn("tray_api.POST_PATHS", src)
        self.assertNotIn("/api/tray/", src, "сами методы живут в tray_api.py")


if __name__ == "__main__":
    unittest.main()

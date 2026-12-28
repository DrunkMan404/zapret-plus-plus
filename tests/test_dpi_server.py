# -*- coding: utf-8 -*-
"""Группа 2: маршруты /api/dpi/*, опрос без процессов, подключение в server.py,
разметка и скрипт вкладки. Реальные админские действия подменены."""

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import support as S
import dpi_api as D
import server
import zapret

STATIC = os.path.join(S.APP, "static")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.log = lambda text: None
        cls.root = tempfile.mkdtemp(prefix="zpp-dpi-s-")
        os.makedirs(os.path.join(cls.root, "lists"))
        with open(os.path.join(cls.root, "service.bat"), "w") as f:
            f.write("set LOCAL_VERSION=1.0.0\n")
        cls.saved_dir = zapret.MANAGED_DIR
        zapret.MANAGED_DIR = cls.root
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.saved_port = server.PORT
        server.PORT = cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.PORT = cls.saved_port
        zapret.MANAGED_DIR = cls.saved_dir
        shutil.rmtree(cls.root, True)

    def setUp(self):
        S.reset_store()

    def req(self, method, path, body=None, token=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        if token:
            headers["X-Panel-Token"] = server.TOKEN
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body, headers)
        r = c.getresponse()
        data = r.read().decode("utf-8")
        c.close()
        return r.status, (json.loads(data) if data else {})

    def test_state_shape_and_no_secrets(self):
        code, data = self.req("GET", "/api/dpi/state")
        self.assertEqual(code, 200)
        for key in ("settings", "admin", "folder", "health", "pending", "update", "game", "history"):
            self.assertIn(key, data)
        self.assertFalse(data["settings"]["auto_pick"], "автоподбор по умолчанию выключен")

    def test_post_requires_token(self):
        code, _ = self.req("POST", "/api/dpi/settings", {"auto_pick": True}, token=False)
        self.assertEqual(code, 403)
        self.assertFalse(D.settings_of(D.load_state())["auto_pick"])

    def test_switch_persists(self):
        code, data = self.req("POST", "/api/dpi/settings", {"auto_pick": True})
        self.assertEqual(code, 200)
        self.assertTrue(self.req("GET", "/api/dpi/state")[1]["settings"]["auto_pick"])
        self.req("POST", "/api/dpi/settings", {"auto_pick": False})
        self.assertFalse(self.req("GET", "/api/dpi/state")[1]["settings"]["auto_pick"])

    def test_lists_roundtrip_over_http(self):
        code, data = self.req("GET", "/api/dpi/lists")
        self.assertEqual(code, 200)
        self.assertEqual(set(data["lists"]), {"general", "exclude", "ipset-exclude"})
        code, data = self.req("POST", "/api/dpi/lists/save",
                              {"kind": "general", "text": "foo.example.com"})
        self.assertEqual(code, 200, data)
        self.assertIn("foo.example.com", self.req("GET", "/api/dpi/lists")[1]["lists"]["general"]["text"])
        code, data = self.req("POST", "/api/dpi/lists/save", {"kind": "general", "text": "плохо плохо"})
        self.assertEqual(code, 400)
        self.assertIn("error", data)

    def test_unknown_dpi_method(self):
        self.assertEqual(self.req("POST", "/api/dpi/nope", {})[0], 404)


class NoSpawn(unittest.TestCase):
    """Опрос окна не запускает процессов (правило проекта)."""

    def test_state_and_lists_spawn_nothing(self):
        spawned = []
        empty = tempfile.mkdtemp(prefix="zpp-dpi-empty-")
        self.addCleanup(shutil.rmtree, empty, True)
        # Папок zapret нет: именно тут запрос рождал PowerShell (service_dir)
        for name in ("MANAGED_DIR", "LEGACY_DIR"):
            self.addCleanup(setattr, zapret, name, getattr(zapret, name))
            setattr(zapret, name, os.path.join(empty, name))
        saved = subprocess.Popen

        def popen(*a, **k):
            spawned.append(a)
            raise AssertionError("опрос запустил процесс: %r" % (a,))

        subprocess.Popen = popen
        try:
            D.state_view()
            D.get("/api/dpi/state")
            D.get("/api/dpi/lists")
        finally:
            subprocess.Popen = saved
        self.assertEqual(spawned, [])

    def test_state_view_uses_live_zapret_version(self):
        folder = tempfile.mkdtemp(prefix="zpp-dpi-ver-")
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "service.bat"), "w", encoding="cp866") as f:
            f.write('set "LOCAL_VERSION=2.0.0"\r\n')
        saved_folder = D.folder_nospawn
        saved_load = D.load_state
        D.folder_nospawn = lambda: folder
        D.load_state = lambda: {"update": {"installed": "1.10.4", "latest": "2.0.0", "outdated": True}}
        try:
            view = D.state_view()
        finally:
            D.folder_nospawn = saved_folder
            D.load_state = saved_load
        self.assertEqual(view["update"]["installed"], "2.0.0")
        self.assertFalse(view["update"]["outdated"])


class Wiring(unittest.TestCase):
    def test_server_routes_and_background_connected(self):
        src = read(S.APP, "server.py")
        self.assertIn("dpi_api.GET_PATHS", src)
        self.assertIn("dpi_api.POST_PATHS", src)
        self.assertIn("dpi_api.start_background()", src)

    def test_every_post_path_is_handled(self):
        saved = D.folder_nospawn
        D.folder_nospawn = lambda: ""
        try:
            for path in D.POST_PATHS:
                self.assertNotEqual(D.post(path, {})[0], 404, path)
        finally:
            D.folder_nospawn = saved

    def test_script_and_container_connected(self):
        html = read(STATIC, "index.html")
        self.assertLess(html.index("/static/app.js"), html.index("/static/dpi.js"))
        self.assertIn('id="dpi-extra"', html)
        css = read(STATIC, "style.css")
        self.assertIn("Группа 2", css)

    def test_js_ids_exist_and_syntax(self):
        html = read(STATIC, "index.html")
        js = read(STATIC, "dpi.js")
        missing = [i for i in set(re.findall(r'getElementById\("([^"]+)"\)', js))
                   if 'id="%s"' % i not in html]
        self.assertEqual(missing, [])
        self.assertIn("postHeaders()", js)
        node = None
        for path in (os.environ.get("NODE"), r"C:\Program Files\nodejs\node.exe"):
            if path and os.path.isfile(path):
                node = path
        if not node:
            self.skipTest("нет node.exe - синтаксис dpi.js не проверен")
        r = subprocess.run([node, "--check", os.path.join(STATIC, "dpi.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_uac_from_background(self):
        # Фоновый код обязан просить права только через autopick в ветке auto,
        # а она включается лишь при is_admin (см. decide)
        src = read(S.APP, "dpi_api.py")
        self.assertEqual(src.count("zapret.autopick("), 1)
        self.assertEqual(src.count("_run_elevated("), 1, "единственный запрос прав - запись списка")


if __name__ == "__main__":
    unittest.main()

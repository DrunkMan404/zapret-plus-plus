# -*- coding: utf-8 -*-
"""Маршруты /api/tray/* по настоящему HTTP: ключ, тип тела, ответы."""

import http.client
import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

import support as S
import checks
import install
import server
import storage
import tray_api as T
import regtools


class TrayHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.log = lambda text: None
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.saved_port = server.PORT
        server.PORT = cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.run_store = {}
        cls.patches = [
            mock.patch.object(regtools, "run_value", lambda n: cls.run_store.get(n, "")),
            mock.patch.object(regtools, "set_run_value", lambda n, v: cls.run_store.__setitem__(n, v)),
            mock.patch.object(regtools, "del_run_value", lambda n: cls.run_store.pop(n, None)),
            mock.patch.object(T, "_reveal", lambda p: None),
            mock.patch.object(T, "run_diagnosis", lambda env=None: {
                "ok": True, "summary": "Всё в порядке", "steps": []}),
        ]
        for p in cls.patches:
            p.start()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.PORT = cls.saved_port

    def setUp(self):
        S.reset_store()

    def req(self, method, path, body=None, token=True, ctype="application/json"):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            headers["Content-Type"] = ctype
            body = json.dumps(body)
        if token:
            headers["X-Panel-Token"] = server.TOKEN
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = json.loads(r.read().decode("utf-8"))
        c.close()
        return r.status, data

    def test_status(self):
        code, data = self.req("GET", "/api/tray/status")
        self.assertEqual(code, 200)
        self.assertTrue(data["login"])

    def test_posts_need_token_and_json(self):
        for path in T.POST_PATHS:
            self.assertEqual(self.req("POST", path, {}, token=False)[0], 403, path)
            self.assertEqual(self.req("POST", path, {}, ctype="text/plain")[0], 403, path)

    def test_login_toggle_roundtrip(self):
        code, data = self.req("POST", "/api/tray/login", {"on": False})
        self.assertEqual((code, data["login"]), (200, False))
        self.assertNotIn(T.RUN_NAME, self.run_store)
        code, data = self.req("POST", "/api/tray/login", {"on": True})
        self.assertTrue(data["registered"])

    def test_diagnose(self):
        code, data = self.req("POST", "/api/tray/diagnose", {})
        self.assertEqual((code, data["summary"]), (200, "Всё в порядке"))

    def test_report_written_and_path_returned(self):
        code, data = self.req("POST", "/api/tray/report", {"reveal": True})
        self.assertEqual(code, 200)
        self.assertTrue(os.path.isfile(data["path"]))
        self.assertTrue(data["path"].startswith(storage.DATA_DIR))

    def test_busy_diagnosis_returns_409(self):
        T._diag_lock.acquire()
        try:
            self.assertEqual(self.req("POST", "/api/tray/diagnose", {})[0], 409)
        finally:
            T._diag_lock.release()


if __name__ == "__main__":
    unittest.main()

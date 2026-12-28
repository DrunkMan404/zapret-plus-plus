# -*- coding: utf-8 -*-
"""Контракт HTTP панели: кто может ею управлять и что она отдаёт.

Поднимает настоящий Handler на свободном порту, данные во временной папке.
Всё, что смотрит в систему (процессы, реестр, порты), подменено - ответы
не зависят от машины.
"""

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

import support as S
import checks
import install
import server
import storage
import xrayconf
import catalog


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patched = {
            (install, "legacy_status"): lambda: {},
            (checks, "xray_running"): lambda: False,
            (checks, "port_open"): lambda *a, **k: False,
            (checks, "system_proxy"): lambda: {},
        }
        cls.saved = {k: getattr(*k) for k in cls.patched}
        for (mod, name), fn in cls.patched.items():
            setattr(mod, name, fn)
        server.log = lambda text: None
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
        for (mod, name), fn in cls.saved.items():
            setattr(mod, name, fn)

    def setUp(self):
        S.reset_store()

    def req(self, method, path, body=None, host=None, origin=None,
            ctype="application/json", token=True):
        headers = {"Host": host or "127.0.0.1:%d" % self.port}
        if origin:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = ctype
            body = body if isinstance(body, str) else json.dumps(body)
        if token is True:
            headers["X-Panel-Token"] = server.TOKEN
        elif token:
            headers["X-Panel-Token"] = token
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        raw = r.read().decode("utf-8")
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def add(self, **kw):
        return self.req("POST", "/api/profiles/add", {"links": S.VLESS_REALITY}, **kw)

    def count(self):
        return len(storage.load()["profiles"])

    # --- кто может управлять ---

    def test_window_request_works(self):
        status, data = self.add(origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["added"], ["Test Reality"])
        self.assertEqual(self.count(), 1)

    def test_roblox_auto_from_catalog(self):
        self.assertEqual(self.add()[0], 200)
        pid = storage.load()["profiles"][0]["id"]
        request = {"id": pid, "key": "roblox"}
        status, response = self.req("POST", "/api/services/add", request)
        self.assertEqual(status, 200, response)
        domains = set(catalog.by_key("roblox")["domains"])
        self.assertTrue({"roblox.com", "rbxcdn.net", "arkoselabs.com", "funcaptcha.com",
                         "simulprod.com", "robloxdev.com", "rbx.gg"} <= domains)
        data = storage.load()
        group = next(g for g in data["profiles"][0]["groups"] if g["name"] == "Roblox")
        self.assertFalse(group.get("pin"))
        self.assertEqual(set(group["domains"]), domains)
        rules = xrayconf.build(data)["routing"]["rules"]
        routed = {d for r in rules if r.get("outboundTag") == pid for d in r.get("domain", [])}
        self.assertTrue({"domain:" + d for d in domains} <= routed)
        self.assertEqual(self.req("POST", "/api/services/add", request)[1]["added"], [])

    def test_localhost_name_allowed(self):
        status, _ = self.add(host="localhost:%d" % self.port,
                             origin="http://localhost:%d" % self.port)
        self.assertEqual(status, 200)

    def test_foreign_origin_refused(self):
        status, data = self.add(origin="https://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(self.count(), 0, "чужой сайт добавил свою ссылку")

    def test_text_plain_refused(self):
        # «простой» запрос, который браузер шлёт чужому сайту без спроса
        status, _ = self.req("POST", "/api/profiles/add",
                             json.dumps({"links": S.VLESS_REALITY}), ctype="text/plain")
        self.assertEqual(status, 403)
        self.assertEqual(self.count(), 0)

    def test_missing_or_wrong_token_refused_with_reload(self):
        for token in (None, "wrong-token"):
            status, data = self.add(token=token)
            self.assertEqual(status, 403)
            self.assertTrue(data.get("reload"), "окно должно само перезагрузиться")
        self.assertEqual(self.count(), 0)

    def test_dns_rebinding_host_refused(self):
        for path in ("/", "/api/state", "/static/app.js"):
            status, _ = self.req("GET", path, host="evil.example:%d" % self.port)
            self.assertEqual(status, 403, path)
        status, _ = self.add(host="evil.example:%d" % self.port)
        self.assertEqual(status, 403)
        self.assertEqual(self.count(), 0)

    def test_uninstall_refused_without_token(self):
        called = []
        orig = install.uninstall
        install.uninstall = lambda *a: called.append(a) or (True, "")
        try:
            status, _ = self.req("POST", "/api/uninstall", "{}", ctype="text/plain",
                                 token=None)
        finally:
            install.uninstall = orig
        self.assertEqual(status, 403)
        self.assertEqual(called, [])

    def test_beacon_token_in_query(self):
        status, _ = self.req("POST", "/api/bye?t=" + server.TOKEN, "{}", token=None)
        self.assertEqual(status, 200)
        server.bye_at[0] = 0.0
        status, _ = self.req("POST", "/api/bye?t=wrong", "{}", token=None)
        self.assertEqual(status, 403)

    def test_non_object_body(self):
        status, _ = self.req("POST", "/api/profiles/delete", "[1,2]")
        self.assertEqual(status, 400)

    # --- что отдаёт ---

    def test_page_carries_token(self):
        status, html = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn('content="%s"' % server.TOKEN, html)
        self.assertNotIn("__PANEL_TOKEN__", html)

    def test_state_has_no_secrets(self):
        self.req("POST", "/api/profiles/add",
                 {"links": "\n".join([S.VLESS_REALITY, S.TROJAN, S.SS_SIP002])})
        self.assertEqual(self.count(), 3)
        status, raw = self.req("GET", "/api/state")
        self.assertEqual(status, 200)
        text = json.dumps(raw, ensure_ascii=False)
        for secret in S.SECRETS:
            self.assertNotIn(secret, text, "секрет %r ушёл в окно" % secret)
        for p in raw["profiles"]:
            for key in ("link", "uuid", "password", "public_key", "short_id"):
                self.assertNotIn(key, p)
            self.assertIn("host", p)
            self.assertIn("server_port", p)

    def test_relink_still_works_without_link_in_window(self):
        self.add()
        pid = storage.load()["profiles"][0]["id"]
        status, data = self.req("POST", "/api/profiles/relink",
                                {"id": pid, "link": S.VLESS_XHTTP})
        self.assertEqual(status, 200, data)
        p = storage.load()["profiles"][0]
        self.assertEqual(p["network"], "xhttp")
        self.assertEqual(p["port"], 10820)

    # --- шапка, мастер, трей (system_api) ---

    def test_state_carries_honest_core_status(self):
        status, raw = self.req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn(raw["core"]["state"], ("ours", "foreign", "down", "off"))
        self.assertIn("holds_port", raw["core"])

    def test_system_routes_over_http(self):
        status, data = self.req("GET", "/api/system/status")
        self.assertEqual(status, 200)
        self.assertIn("line", data)
        status, data = self.req("GET", "/api/wizard")
        self.assertEqual((status, data["needed"]), (200, True))
        self.add()
        status, data = self.req("GET", "/api/wizard")
        self.assertFalse(data["needed"])

    def test_system_posts_need_token(self):
        for path in ("/api/wizard/run", "/api/system/quit", "/api/system/notify-test"):
            status, _ = self.req("POST", path, {"text": "x"}, token=None)
            self.assertEqual(status, 403, path)
            status, _ = self.req("POST", path, "{}", ctype="text/plain")
            self.assertEqual(status, 403, path)

    def test_wizard_rejects_empty_input(self):
        status, data = self.req("POST", "/api/wizard/run", {"text": ""})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

    def test_already_running_reads_version(self):
        self.assertEqual(server.already_running(), "ours")


if __name__ == "__main__":
    unittest.main()

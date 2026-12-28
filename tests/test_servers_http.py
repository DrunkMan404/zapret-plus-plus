# -*- coding: utf-8 -*-
"""Серверы и подписки через настоящий HTTP: маршрут, защита, state, закрепление,
уведомление о нарушенном закреплении, опрос без процессов."""

import http.client
import json
import subprocess
import threading
import unittest
from http.server import ThreadingHTTPServer

import support as S
import checks
import install
import server
import servers_api
import storage
import system_api
from test_servers_pin import link
from test_xrayconf import base, profile, sub

A1 = link("203.0.113.10", "Alpha")
B1 = link("203.0.113.11", "Beta")


def seed(pin=None, pin_fp=None, links=(A1, B1)):
    g = {"id": "g1", "name": "Банк", "color": "sky", "domains": ["bank.example"]}
    if pin:
        g["pin"] = pin
    if pin_fp:
        g["pin_fp"] = pin_fp
    storage.save(base([profile("p1", 10820, sub_id="s1", groups=[g])],
                      [sub("s1", list(links))]))


class Http(unittest.TestCase):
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
        servers_api._checks.clear()
        servers_api._log = lambda text: None

    def req(self, path, body=None, token=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        method = "GET"
        if body is not None:
            method = "POST"
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        if token:
            headers["X-Panel-Token"] = server.TOKEN
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        raw = r.read().decode("utf-8")
        c.close()
        return r.status, json.loads(raw)

    def test_state_has_ext_without_secrets(self):
        seed("Beta", "203.0.113.11:443")
        status, st = self.req("/api/state")
        self.assertEqual(status, 200)
        ext = st["servers_ext"]
        self.assertEqual([x["fp"] for x in ext["pools"]["p1"]],
                         ["203.0.113.10:443", "203.0.113.11:443"])
        self.assertEqual(ext["pin_broken"], {})
        sub_ = st["subscriptions"][0]
        self.assertEqual((sub_["backups"], sub_["source"]), (0, ""))
        text = json.dumps(st)
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)

    def test_pin_via_http_stores_fingerprint(self):
        seed()
        status, out = self.req("/api/groups/pin",
                               {"id": "p1", "group": "g1", "server": "Beta"})
        self.assertEqual(status, 200, out)
        g = storage.load()["profiles"][0]["groups"][0]
        self.assertEqual((g["pin"], g["pin_fp"]), ("Beta", "203.0.113.11:443"))
        status, out = self.req("/api/groups/pin",
                               {"id": "p1", "group": "g1", "server": "Нет такого"})
        self.assertEqual(status, 400)
        self.assertEqual(storage.load()["profiles"][0]["groups"][0]["pin"], "Beta")

    def test_broken_pin_visible_in_state(self):
        seed("Beta", "203.0.113.11:443", links=(A1, link("203.0.113.99", "Beta")))
        _, st = self.req("/api/state")
        broken = st["servers_ext"]["pin_broken"]["p1"]["g1"]
        self.assertEqual(broken["state"], "moved")
        self.assertIn("нарушено", broken["text"])

    def test_routes_need_token(self):
        seed()
        status, _ = self.req("/api/servers/check", {"sub": "s1"}, token=False)
        self.assertEqual(status, 403)
        status, _ = self.req("/api/servers/import", {"text": "a.example", "profile": "p1"},
                             token=False)
        self.assertEqual(status, 403)
        self.assertEqual(storage.load()["profiles"][0]["groups"][0]["domains"], ["bank.example"])

    def test_check_via_http(self):
        seed()
        orig = servers_api.tcp_delay
        servers_api.tcp_delay = lambda host, port, timeout=0: 5 if host.endswith(".10") else None
        try:
            status, out = self.req("/api/servers/check", {"sub": "s1"})
        finally:
            servers_api.tcp_delay = orig
        self.assertEqual(status, 200, out)
        self.assertEqual([r["name"] for r in out["check"]["rows"]], ["Alpha", "Beta"])
        _, st = self.req("/api/state")
        self.assertIn("sub:s1", st["servers_ext"]["checks"])

    def test_backup_and_extra_via_http(self):
        seed()
        status, _ = self.req("/api/servers/backups", {"id": "s1", "url": "https://backup-mirror.test/x"})
        self.assertEqual(status, 200)
        _, st = self.req("/api/state")
        self.assertEqual(st["subscriptions"][0]["backups"], 1)
        # backup-ссылка в окно не уходит
        self.assertNotIn("backup-mirror", json.dumps(st))
        status, out = self.req("/api/servers/backups", {"id": "s1", "url": "ftp://x"})
        self.assertEqual(status, 400)
        self.assertEqual(storage.load()["subscriptions"][0]["backup_urls"], ["https://backup-mirror.test/x"])

    def test_remove_sub_forgets_extra(self):
        data = base([dict(profile("p1", 10820, sub_id="s1"), extra_sub_ids=["s2"])],
                    [sub("s1", [A1]), sub("s2", [B1])])
        storage.save(data)
        status, _ = self.req("/api/sub/remove", {"id": "s2"})
        self.assertEqual(status, 200)
        self.assertEqual(storage.load()["profiles"][0]["extra_sub_ids"], [])

    def test_unknown_servers_path(self):
        status, _ = self.req("/api/servers/nope", {})
        self.assertEqual(status, 404)


class PollingSpawnsNothing(unittest.TestCase):
    def test_state_extra_and_pin_problems_do_not_spawn(self):
        seed("Beta", "203.0.113.11:443", links=(A1, link("203.0.113.99", "Beta")))
        orig = subprocess.Popen

        def popen(*a, **k):
            raise AssertionError("опрос запустил процесс")
        subprocess.Popen = popen
        try:
            servers_api.state_extra(storage.load())
            self.assertEqual(len(servers_api.pin_problems()), 1)
        finally:
            subprocess.Popen = orig


class FakeEnv(object):
    def __init__(self, problems):
        self.problems = problems

    def disabled(self): return True
    def held(self): return False
    def core_ok(self): return True
    def subscriptions(self): return []
    def update(self): return {}
    def pin_problems(self): return self.problems


class MemStore(object):
    def __init__(self): self.d = {}
    def load(self): return json.loads(json.dumps(self.d))
    def save(self, d): self.d = json.loads(json.dumps(d))


class PinNotification(unittest.TestCase):
    def test_said_once_and_again_after_fix(self):
        shown = []
        env = FakeEnv([("p1:g1:moved:x", "Группа «Банк»: закрепление нарушено: сервер «Beta» остался")])
        n = system_api.Notifier(env, MemStore(), lambda k, t, x: shown.append((k, x)))
        n.poll()
        n.poll()
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0][0], "pin-broken")
        self.assertIn("закрепление нарушено", shown[0][1])
        env.problems = []
        n.poll()                                    # починили - отметка снята
        env.problems = [("p1:g1:moved:x", "Группа «Банк»: закрепление нарушено: снова")]
        n.poll()
        self.assertEqual(len(shown), 2)

    def test_no_notification_for_plain_server_switch(self):
        shown = []
        n = system_api.Notifier(FakeEnv([]), MemStore(), lambda k, t, x: shown.append(k))
        n.poll()
        self.assertEqual(shown, [])

    def test_real_env_reads_storage(self):
        S.reset_store()
        seed("Beta", "203.0.113.11:443", links=(A1,))
        self.assertEqual(len(system_api.SystemEnv().pin_problems()), 1)
        seed("Beta", "203.0.113.11:443", links=(A1, link("203.0.113.12", "Gamma")))
        problems = system_api.SystemEnv().pin_problems()
        self.assertEqual(len(problems), 1)
        for secret in S.SECRETS:
            self.assertNotIn(secret, repr(problems))


if __name__ == "__main__":
    unittest.main()

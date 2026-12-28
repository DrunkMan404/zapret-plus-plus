# -*- coding: utf-8 -*-
"""Группа 5, сервер: сводка трафика и быстрое добавление сайта (app/ui_api.py)."""

import http.client
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support as S
import catalog
import install
import server
import storage
import ui_api
import xrayconf
from test_xrayconf import base, profile, sub


class FakeXray(BaseHTTPRequestHandler):
    """Служебный порт xray: /debug/vars со счётчиками."""
    payload = {}

    def do_GET(self):
        body = json.dumps(self.payload).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def stats(**tags):
    return {"stats": {"outbound": {t: {"uplink": u, "downlink": d} for t, (u, d) in tags.items()}}}


class Summarize(unittest.TestCase):
    def data(self):
        s = sub("s1", [S.VLESS_REALITY, S.VLESS_WS])
        d = base([profile("p1", 10820, sub_id="s1", groups=[
            {"id": "g1", "name": "Telegram", "color": "sky", "domains": ["t.me"]},
            {"id": "g2", "name": "YouTube", "color": "red", "domains": ["youtube.com"]}]),
            profile("p2", 10821, S.VLESS_REALITY, domains=["b.example"])], [s])
        d["profiles"][0]["name"] = "Семья"
        return d

    def test_servers_of_balancer_are_summed_into_profile(self):
        out = {"p1-srv-0": {"uplink": 10, "downlink": 100}, "p1-srv-1": {"uplink": 5, "downlink": 50},
               "p2": {"uplink": 1, "downlink": 2}, "direct": {"uplink": 7, "downlink": 8}}
        r = ui_api.summarize(self.data(), out)
        self.assertEqual([p["id"] for p in r["profiles"]], ["p1", "p2"])      # по убыванию
        p1 = r["profiles"][0]
        self.assertEqual((p1["up"], p1["down"], p1["total"]), (15, 150, 165))
        self.assertEqual(p1["name"], "Семья")
        self.assertEqual(p1["groups"], ["Telegram", "YouTube"])
        self.assertEqual(r["tunnel"], 168)
        self.assertEqual(r["direct"], 15)

    def test_direct_is_not_counted_as_tunnel(self):
        r = ui_api.summarize(self.data(), {"direct": {"uplink": 1000, "downlink": 9000}})
        self.assertEqual((r["tunnel"], r["direct"], r["profiles"]), (0, 10000, []))

    def test_unknown_and_broken_outbounds_are_ignored(self):
        out = {"block": {"uplink": 5, "downlink": 5}, "ghost-srv-1": {"uplink": 9, "downlink": 9},
               "p2": "мусор", "p1": {"uplink": "x", "downlink": -4}}
        r = ui_api.summarize(self.data(), out)
        self.assertEqual([(p["id"], p["total"]) for p in r["profiles"]], [("p1", 0)])

    def test_empty_stats(self):
        r = ui_api.summarize(self.data(), None)
        self.assertEqual((r["available"], r["profiles"], r["tunnel"]), (True, [], 0))

    def test_traffic_unavailable_without_xray(self):
        d = self.data()
        d["metrics_port"] = 1                       # сюда никто не слушает
        r = ui_api.traffic(d)
        self.assertFalse(r["available"])
        self.assertEqual(r["profiles"], [])

    def test_fetch_reads_outbound_counters(self):
        FakeXray.payload = stats(p1=(3, 4), direct=(1, 2))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeXray)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            got = ui_api.fetch_stats(httpd.server_address[1])
            self.assertEqual(got["p1"], {"uplink": 3, "downlink": 4})
            FakeXray.payload = {"observatory": {}}           # ядро без счётчиков
            self.assertIsNone(ui_api.fetch_stats(httpd.server_address[1]))
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_no_secrets_in_summary(self):
        text = json.dumps(ui_api.summarize(self.data(), {"p1": {"uplink": 1, "downlink": 1}}),
                          ensure_ascii=False)
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)


class Config(unittest.TestCase):
    """xrayconf: счётчики и служебный порт."""

    def test_stats_policy_and_metrics_for_any_profile(self):
        cfg = xrayconf.build(base([profile("p1", 10820, S.VLESS_REALITY)]))
        self.assertEqual(cfg["stats"], {})
        sysp = cfg["policy"]["system"]
        self.assertTrue(sysp["statsOutboundUplink"] and sysp["statsOutboundDownlink"])
        self.assertTrue(cfg["metrics"]["listen"].startswith("127.0.0.1:"))

    def test_nothing_without_profiles(self):
        cfg = xrayconf.build(base([]))
        for key in ("stats", "policy", "metrics"):
            self.assertNotIn(key, cfg)


class Clean(unittest.TestCase):
    def test_domain_from_whatever_was_pasted(self):
        for text, want in (("example.com", "example.com"),
                           ("https://www.Example.com/a/b?x=1", "example.com"),
                           ("  http://sub.example.com:8080/  ", "sub.example.com"),
                           ("user@example.com", "example.com"),
                           ("t.me/channel", "t.me")):
            self.assertEqual(ui_api.clean_domain(text), want, text)

    def test_not_a_domain(self):
        for text in ("", "   ", "localhost", "просто слова", "a b.com", "192.168.0.1",
                     "vless://u@h:443", "geosite:telegram", "javascript:alert(1)", "x" * 300 + ".com"):
            self.assertEqual(ui_api.clean_domain(text), "", text)


def diag(need, verdict="вердикт", direct="000", tunnel="200"):
    calls = []

    def fn(url, port):
        calls.append((url, port))
        return {"url": url, "domain": url, "direct": direct, "tunnel": tunnel,
                "need": need, "verdict": verdict}
    fn.calls = calls
    return fn


class QuickAdd(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        with storage.edit() as d:
            p = profile("p1", 10820, S.VLESS_REALITY, domains=["t.me"])
            p["groups"][0].update(name="Telegram", color="sky")
            d["profiles"].append(p)

    def groups(self):
        return {g["name"]: g["domains"] for g in storage.load()["profiles"][0]["groups"]}

    def all_domains(self):
        return sum(self.groups().values(), [])

    def test_needed_site_is_added_and_probed_through_profile_port(self):
        f = diag(True)
        code, r = ui_api.quickadd({"url": "https://www.example.net/x"}, f)
        self.assertEqual(code, 200)
        self.assertTrue(r["added"])
        self.assertEqual(f.calls, [("example.net", 10820)])
        self.assertEqual(r["group"], catalog.OTHER_NAME)         # в каталоге такого нет
        self.assertFalse(r["catalog"])
        self.assertIn("example.net", self.groups()[catalog.OTHER_NAME])

    def test_catalog_service_subdomain_joins_service_group(self):
        svc = next(s for s in catalog.SERVICES if any(not d.startswith("geo") for d in s["domains"]))
        host = "x." + next(d for d in svc["domains"] if not d.startswith("geo"))
        code, r = ui_api.quickadd({"url": host}, diag(True))
        self.assertEqual(r["group"], svc["name"])
        self.assertTrue(r["catalog"])
        self.assertIn(host, self.groups()[svc["name"]])

    def test_unneeded_site_is_not_added_without_force(self):
        code, r = ui_api.quickadd({"url": "example.org"}, diag(False, "туннель не нужен", "200", "200"))
        self.assertEqual((code, r["added"], r["need"]), (200, False, False))
        self.assertEqual(r["group"], catalog.OTHER_NAME)
        self.assertNotIn("example.org", self.all_domains())

    def test_undo_last_domain_restores_pin_after_group_id_is_reused(self):
        with storage.edit() as d:
            g = storage.group_by_name(d["profiles"][0], "Telegram")
            g.update(domains=["t.me"], pin="Node", pin_fp="node.example:443")
            gid = g["id"]
        code, receipt = ui_api.domain_action("remove", {"id":"p1", "source":gid, "domain":"t.me"})
        self.assertEqual(code, 200)
        with storage.edit() as d:
            storage.add_domain(d["profiles"][0], "other.example", "New group")
        self.assertEqual(ui_api.domain_action("undo", receipt)[0], 200)
        g = storage.group_by_name(storage.load()["profiles"][0], "Telegram")
        self.assertEqual((g["domains"], g["pin_fp"]), (["t.me"], "node.example:443"))
        self.assertEqual(ui_api.domain_action("undo", receipt)[0], 409)

    def test_transfer_consumes_only_the_expected_source(self):
        with storage.edit() as d:
            p = d["profiles"][0]
            source = storage.group_by_name(p, "Telegram")
            target, _ = storage.add_domain(p, "work.example", "Work")
            move = {"id":p["id"], "domain":"t.me", "source":source["id"], "target":target["id"]}
        self.assertEqual(ui_api.domain_action("transfer", move)[0], 200)
        self.assertEqual(ui_api.domain_action("transfer", move)[0], 409)
        self.assertIn("t.me", self.groups()["Work"])

    def test_preview_group_can_change_before_force(self):
        _, preview = ui_api.quickadd({"url": "example.org", "group": "Telegram"}, diag(False))
        self.assertEqual((preview["group"], preview["auto_group"]), ("Telegram", catalog.OTHER_NAME))
        _, saved = ui_api.quickadd({"url": "example.org", "group": "Work", "force": True}, diag(False))
        self.assertEqual(saved["group"], "Work")
        self.assertNotIn("example.org", self.groups()["Telegram"])

    def test_force_adds_unneeded_site(self):
        code, r = ui_api.quickadd({"url": "example.org", "force": True}, diag(False))
        self.assertTrue(r["added"])
        self.assertIn("example.org", self.all_domains())

    def test_already_present_is_not_probed_or_duplicated(self):
        f = diag(True)
        code, r = ui_api.quickadd({"url": "t.me"}, f)
        self.assertEqual((r["already"], r["added"], r["group"]), (True, False, "Telegram"))
        self.assertEqual(f.calls, [])
        self.assertEqual(self.groups()["Telegram"].count("t.me"), 1)

    def test_custom_group_survives_duplicate_create_and_quick_add(self):
        for name in ("My sites", "my sites"):
            self.assertEqual(ui_api.handle("POST", "/api/ui/group", {"group": name})[0], 200)
        _, result = ui_api.quickadd({"url": "example.com", "group": "My sites"}, diag(True))
        self.assertTrue(result["added"])
        self.assertEqual(self.groups()["My sites"], ["example.com"])
        self.assertNotIn("my sites", self.groups())

    def test_bad_input_is_400_and_probes_nothing(self):
        f = diag(True)
        for text in ("", "не сайт", "10.0.0.1"):
            code, r = ui_api.quickadd({"url": text}, f)
            self.assertEqual(code, 400, text)
            self.assertIn("error", r)
        self.assertEqual(f.calls, [])

    def test_no_profile_is_400(self):
        S.reset_store()
        code, r = ui_api.quickadd({"url": "example.com"}, diag(True))
        self.assertEqual(code, 400)

    def test_diagnose_error_is_passed_on(self):
        code, r = ui_api.quickadd({"url": "example.com"}, lambda u, p: {"error": "Пустой адрес"})
        self.assertEqual((code, r["error"]), (400, "Пустой адрес"))

    def test_empty_profile_takes_first_domain(self):
        S.reset_store()
        with storage.edit() as d:
            d["profiles"].append(profile("p1", 10820, S.VLESS_REALITY, groups=[]))
        f = diag(True)
        code, r = ui_api.quickadd({"url": "example.com"}, f)
        self.assertTrue(r["added"])
        self.assertEqual(f.calls[0][1], 0)         # сравнить не с чем: порта для проверки нет


@unittest.skipIf(os.environ.get("ZPP_TEST_FAST"), "--fast")
class Http(unittest.TestCase):
    """Подключение к server.py: защита та же, что у остальных методов."""

    @classmethod
    def setUpClass(cls):
        cls.saved_legacy = install.legacy_status
        install.legacy_status = lambda: {}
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
        install.legacy_status = cls.saved_legacy

    def req(self, method, path, body=None, token=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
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

    def test_traffic_endpoint(self):
        S.reset_store()
        # Настоящее ядро на этом ПК держит порт metrics: без подмены тест видел бы его счётчики
        saved = ui_api.fetch_stats
        ui_api.fetch_stats = lambda port: None
        try:
            code, r = self.req("GET", "/api/ui/traffic")
        finally:
            ui_api.fetch_stats = saved
        self.assertEqual(code, 200)
        self.assertFalse(r["available"])

    def test_quickadd_endpoint_validates(self):
        S.reset_store()
        code, r = self.req("POST", "/api/ui/quickadd", {"url": "не сайт"})
        self.assertEqual(code, 400)

    def test_group_creation_is_available_over_http(self):
        S.reset_store()
        with storage.edit() as data:
            data["profiles"].append(profile("p1", 10820, S.VLESS_REALITY, groups=[]))
        for name in (" Rockstar Games ", "rockstar games"):
            code, response = self.req("POST", "/api/ui/group", {"group": name})
            self.assertEqual((code, response), (200, {"ok": True}))
        groups = storage.load()["profiles"][0]["groups"]
        self.assertEqual([(g["name"], g["domains"]) for g in groups], [("Rockstar Games", [])])

    def test_quickadd_needs_token(self):
        code, r = self.req("POST", "/api/ui/quickadd", {"url": "example.com"}, token=False)
        self.assertEqual(code, 403)


if __name__ == "__main__":
    unittest.main()

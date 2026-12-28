# -*- coding: utf-8 -*-
"""Вкладка «Маршруты»: неприменённые правки, живые/мёртвые серверы, экспорт и импорт групп."""

import http.client
import io
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support as S
import checks
import install
import routes_api
import server
import storage
import xrayconf
from test_xrayconf import base, profile, sub


def write_config(data):
    with io.open(xrayconf.CONFIG, "w", encoding="utf-8") as f:
        f.write(xrayconf.HEADER)
        json.dump(xrayconf.build(data), f)


def pool_data():
    s = sub("s1", [S.VLESS_REALITY, S.VLESS_WS, S.TROJAN])
    return base([profile("p1", 10820, sub_id="s1")], [s])


class FakeXray(BaseHTTPRequestHandler):
    """Отвечает как служебный порт xray: /debug/vars с блоком observatory."""
    observatory = {}

    def do_GET(self):
        body = json.dumps({"cmdline": [], "observatory": self.observatory}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def serve_fake(observatory):
    FakeXray.observatory = observatory
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeXray)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


DEAD = {"delay": 99999999, "outbound_tag": "x", "last_error_reason": "dead 203.0.113.1"}


def alive(ms):
    return {"alive": True, "delay": ms, "outbound_tag": "x"}


class Pending(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_no_config_is_pending(self):
        self.assertTrue(routes_api.pending(pool_data()))

    def test_written_config_is_not_pending(self):
        data = pool_data()
        write_config(data)
        self.assertFalse(routes_api.pending(data))

    def test_domain_edit_makes_it_pending(self):
        data = pool_data()
        write_config(data)
        data["profiles"][0]["groups"][0]["domains"].append("new.example")
        self.assertTrue(routes_api.pending(data))

    def test_rename_does_not_make_it_pending(self):
        # Имя профиля в конфиг не попадает - плашка «есть неприменённые» не нужна
        data = pool_data()
        write_config(data)
        data["profiles"][0]["name"] = "Другое имя"
        self.assertFalse(routes_api.pending(data))

    def test_reorder_within_one_rule_is_not_pending(self):
        data = pool_data()
        domains = data["profiles"][0]["groups"][0]["domains"]
        domains.extend(["b.example", "c.example"])
        write_config(data)
        domains.reverse()
        self.assertFalse(routes_api.pending(data))

    def test_broken_config_is_pending(self):
        data = pool_data()
        with io.open(xrayconf.CONFIG, "w", encoding="utf-8") as f:
            f.write("{ oops")
        self.assertTrue(routes_api.pending(data))


class Servers(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.httpd = None

    def tearDown(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    def data_with_fake(self, observatory):
        self.httpd = serve_fake(observatory)
        data = pool_data()
        data["metrics_port"] = self.httpd.server_address[1]
        write_config(data)
        return data

    def test_current_is_fastest_alive_and_dead_marked(self):
        data = self.data_with_fake({"p1-srv-0": DEAD, "p1-srv-1": alive(240),
                                    "p1-srv-2": alive(80)})
        st = routes_api.status(data)
        self.assertTrue(st["available"])
        p = st["profiles"]["p1"]
        names = [s["name"] for s in data["subscriptions"][0]["servers"]]
        self.assertEqual(p["current"], {"name": names[2], "delay": 80})
        self.assertEqual([s["alive"] for s in p["servers"]], [False, True, True])
        self.assertEqual((p["dead"], p["total"]), (1, 3))
        self.assertIsNone(p["servers"][0]["delay"])

    def test_all_dead_has_no_current(self):
        data = self.data_with_fake({"p1-srv-%d" % n: DEAD for n in range(3)})
        p = routes_api.status(data)["profiles"]["p1"]
        self.assertIsNone(p["current"])
        self.assertEqual(p["dead"], 3)

    def test_not_probed_yet_is_unknown_not_dead(self):
        data = self.data_with_fake({"p1-srv-0": alive(100)})
        p = routes_api.status(data)["profiles"]["p1"]
        self.assertEqual([s["alive"] for s in p["servers"]], [True, None, None])
        self.assertEqual(p["dead"], 0)

    def test_no_error_text_or_secrets_in_status(self):
        data = self.data_with_fake({"p1-srv-0": DEAD})
        text = json.dumps(routes_api.status(data), ensure_ascii=False)
        self.assertNotIn("203.0.113.1", text)
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)

    def test_unreachable_metrics_is_unavailable(self):
        data = pool_data()
        data["metrics_port"] = 1          # сюда никто не слушает
        write_config(data)
        st = routes_api.status(data)
        self.assertFalse(st["available"])
        self.assertEqual(st["profiles"], {})
        self.assertFalse(st["pending"])

    def test_pending_hides_server_names(self):
        # Неприменённый конфиг: номера серверов в работающем xray могут быть чужими
        data = self.data_with_fake({"p1-srv-0": alive(50)})
        data["profiles"][0]["groups"][0]["domains"].append("new.example")
        st = routes_api.status(data)
        self.assertTrue(st["pending"])
        self.assertFalse(st["available"])
        self.assertEqual(st["profiles"], {})

    def test_single_server_profile_has_no_pool_block(self):
        data = base([profile("p1", 10820, S.VLESS_REALITY)])
        write_config(data)
        self.httpd = serve_fake({})
        data["metrics_port"] = self.httpd.server_address[1]
        self.assertEqual(routes_api.status(data)["profiles"], {})


class ExportImport(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        groups = [{"id": "g1", "name": "Видео", "color": "rose",
                   "domains": ["video.example", "geosite:youtube"], "pin": "Секретный сервер"},
                  {"id": "g2", "name": "Банк", "color": "blue", "domains": ["bank.example"]}]
        self.profile = profile("p1", 10820, S.VLESS_REALITY, groups=groups)

    def valid(self, **over):
        doc = {"format": "zapretpp-groups", "version": 1,
               "groups": [{"name": "Игры", "color": "green", "domains": ["game.example"]}]}
        doc.update(over)
        return doc

    def test_export_has_only_names_colors_domains(self):
        doc = routes_api.export_groups(self.profile)
        text = json.dumps(doc, ensure_ascii=False)
        for secret in S.SECRETS + ("203.0.113.10", "vless://", "Секретный сервер", "link", "pin"):
            self.assertNotIn(secret, text)
        self.assertEqual(doc["format"], "zapretpp-groups")
        self.assertEqual(doc["groups"][0]["domains"], ["video.example", "geosite:youtube"])
        self.assertEqual(routes_api.validate_import(doc), [])

    def test_roundtrip_into_empty_profile(self):
        doc = routes_api.export_groups(self.profile)
        data = base([profile("p2", 10821, S.VLESS_WS, groups=[])])
        code, out = routes_api.import_groups(data, "p2", doc)
        self.assertEqual(code, 200, out)
        self.assertEqual(out["added"], 3)
        got = {g["name"]: g for g in data["profiles"][0]["groups"]}
        self.assertEqual(got["Видео"]["domains"], ["video.example", "geosite:youtube"])
        self.assertEqual(got["Видео"]["color"], "rose")
        self.assertNotIn("pin", got["Видео"])

    def test_import_merges_and_skips_existing(self):
        data = base([self.profile])
        doc = self.valid(groups=[{"name": "видео", "domains": ["video.example", "new.example"]}])
        code, out = routes_api.import_groups(data, "p1", doc)
        self.assertEqual((code, out["added"], out["skipped"]), (200, 1, 1))
        video = [g for g in data["profiles"][0]["groups"] if g["name"] == "Видео"][0]
        self.assertEqual(video["domains"], ["video.example", "geosite:youtube", "new.example"])

    def test_invalid_documents_are_refused(self):
        cases = {
            "не объект": [1, 2],
            "чужой формат": self.valid(format="other"),
            "версия": self.valid(version=2),
            "лишний ключ верхнего уровня": self.valid(link="vless://x"),
            "нет groups": {"format": "zapretpp-groups", "version": 1},
            "лишний ключ группы": self.valid(groups=[
                {"name": "A", "domains": ["a.example"], "uuid": S.UUID}]),
            "ссылка вместо домена": self.valid(groups=[
                {"name": "A", "domains": [S.VLESS_REALITY]}]),
            "url вместо домена": self.valid(groups=[
                {"name": "A", "domains": ["https://a.example/x"]}]),
            "домен не строка": self.valid(groups=[{"name": "A", "domains": [5]}]),
            "regexp не разрешён": self.valid(groups=[{"name": "A", "domains": ["regexp:.*"]}]),
            "цвет-инъекция": self.valid(groups=[
                {"name": "A", "color": "x\" onclick=\"", "domains": ["a.example"]}]),
            "пустое имя": self.valid(groups=[{"name": " ", "domains": ["a.example"]}]),
            "ссылка в имени": self.valid(groups=[
                {"name": "vless://abc", "domains": ["a.example"]}]),
            "слишком много групп": self.valid(groups=[
                {"name": "g%d" % i, "domains": []} for i in range(301)]),
        }
        for label, doc in cases.items():
            data = base([self.profile])
            before = json.dumps(data, sort_keys=True)
            code, out = routes_api.import_groups(data, "p1", doc)
            self.assertEqual(code, 400, label)
            self.assertIn("error", out, label)
            self.assertEqual(json.dumps(data, sort_keys=True), before,
                             "%s: данные изменились при отказе" % label)

    def test_import_error_does_not_leak_secret_value(self):
        errors = routes_api.validate_import(self.valid(groups=[
            {"name": "A", "domains": ["vless://" + S.UUID + "@h:1"]}]))
        self.assertNotIn(S.UUID, " ".join(errors))
        self.assertIn("<ссылка>", " ".join(errors))
        # длинное значение в сообщении обрезается
        long = "a" * 500 + "!"
        errors = routes_api.validate_import(self.valid(groups=[
            {"name": "A", "domains": [long]}]))
        self.assertTrue(all(len(e) < 200 for e in errors))

    def test_unknown_profile(self):
        data = base([self.profile])
        code, _ = routes_api.import_groups(data, "nope", self.valid())
        self.assertEqual(code, 404)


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

    def add_profile(self):
        self.req("POST", "/api/profiles/add", {"links": S.VLESS_REALITY})
        pid = storage.load()["profiles"][0]["id"]
        self.req("POST", "/api/domains/add", {"id": pid, "domains": "a.example\nb.example"})
        return pid

    def test_status_endpoint(self):
        self.add_profile()
        status, out = self.req("GET", "/api/routes/status")
        self.assertEqual(status, 200)
        self.assertTrue(out["pending"])             # config.json ещё не писали
        self.assertFalse(out["available"])

    def test_export_import_over_http(self):
        pid = self.add_profile()
        status, doc = self.req("POST", "/api/routes/export", {"id": pid})
        self.assertEqual(status, 200)
        self.assertEqual(doc["groups"][0]["domains"], ["a.example", "b.example"])
        self.req("POST", "/api/domains/delete", {"id": pid, "domain": "a.example"})
        status, out = self.req("POST", "/api/routes/import", {"id": pid, "data": doc})
        self.assertEqual((status, out["added"], out["skipped"]), (200, 1, 1), out)
        self.assertIn("a.example", storage.profile_domains(storage.load()["profiles"][0]))

    def test_bad_import_is_400_and_changes_nothing(self):
        pid = self.add_profile()
        before = storage.load()["profiles"][0]["groups"]
        status, out = self.req("POST", "/api/routes/import",
                               {"id": pid, "data": {"format": "zapretpp-groups", "version": 1,
                                                    "groups": [{"name": "X", "domains": ["a b"]}]}})
        self.assertEqual(status, 400)
        self.assertIn("error", out)
        self.assertEqual(storage.load()["profiles"][0]["groups"], before)

    def test_routes_posts_need_token(self):
        pid = self.add_profile()
        status, _ = self.req("POST", "/api/routes/import",
                             {"id": pid, "data": {}}, token=False)
        self.assertEqual(status, 403)
        status, _ = self.req("POST", "/api/routes/export", {"id": pid}, token=False)
        self.assertEqual(status, 403)

    def test_unknown_route_is_404(self):
        status, _ = self.req("GET", "/api/routes/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()

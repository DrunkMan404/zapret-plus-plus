# -*- coding: utf-8 -*-
"""Шифрование ключей в profiles.json (DPAPI): app/dpapi.py, storage, safety_api."""

import copy
import json
import os
import subprocess
import sys
import unittest

import support as S  # noqa: F401  - первым

import dpapi
import safety_api
import storage
import vless
import routes_api

WIN = os.name == "nt"


def sample():
    p = vless.parse(S.VLESS_REALITY)
    p.update({"id": "p1", "port": 10820, "groups": [{"id": "g1", "name": "A", "color": "blue",
                                                       "domains": ["example.com"]}]})
    sub_server = vless.parse(S.VLESS_XHTTP)
    return {"profiles": [p],
            "subscriptions": [{"id": "s1", "url": "https://sub.example.com/token123",
                               "servers": [sub_server]}]}


def raw_text():
    with open(storage.STORE, encoding="utf-8") as f:
        return f.read()


def raw_of(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def seed():
    S.reset_store()
    with storage.edit() as data:
        data.update(sample())


@unittest.skipUnless(WIN, "DPAPI только в Windows")
class DpapiTest(unittest.TestCase):
    def test_roundtrip_and_unicode(self):
        for text in ("a", "vless://x@y?pbk=Z#Имя ✓", "x" * 5000):
            self.assertTrue(len(text) > 0)
            sealed = dpapi.protect(text)
            self.assertTrue(dpapi.is_sealed(sealed))
            if len(text) > 8:
                self.assertNotIn(text[:8], sealed)
            self.assertEqual(dpapi.unprotect(sealed), text)

    def test_two_encryptions_differ(self):
        self.assertNotEqual(dpapi.protect("same"), dpapi.protect("same"))

    def test_foreign_or_broken_values_rejected(self):
        with self.assertRaises(dpapi.DpapiError):
            dpapi.unprotect("plain text")
        with self.assertRaises(dpapi.DpapiError):
            dpapi.unprotect(dpapi.PREFIX + "!!!not base64!!!")
        with self.assertRaises(dpapi.DpapiError):
            dpapi.unprotect(dpapi.PREFIX + "QUJD")          # base64 есть, шифра нет


@unittest.skipUnless(WIN, "DPAPI только в Windows")
class StorageSealTest(unittest.TestCase):
    def setUp(self):
        seed()

    def tearDown(self):
        safety_api._remove_flag()
        S.reset_store()

    def test_default_is_plain_and_unchanged(self):
        self.assertEqual(storage.secrets_mode(), "")
        self.assertIn(S.UUID, raw_text())

    def test_enable_encrypts_every_secret_slot(self):
        code, out = safety_api.enable_secrets()
        self.assertEqual(code, 200, out)
        text = raw_text()
        for secret in (S.UUID, S.PBK, "ab12", "cd34", "token123", "vless://"):
            self.assertNotIn(secret, text)
        # структура читаема: порт, домены, имена
        self.assertIn("example.com", text)
        data = json.loads(text)
        self.assertEqual(data["profiles"][0]["port"], 10820)
        # а приложение видит те же данные, что и до шифрования
        loaded = storage.load()
        self.assertEqual(loaded["profiles"][0]["uuid"], S.UUID)
        self.assertEqual(loaded["subscriptions"][0]["url"], "https://sub.example.com/token123")
        self.assertEqual(loaded["subscriptions"][0]["servers"][0]["public_key"], S.PBK)

    def test_backup_is_encrypted_too(self):
        safety_api.enable_secrets()
        for secret in (S.UUID, S.PBK):
            self.assertNotIn(secret, raw_of(storage.BACKUP))

    def test_edit_after_enable_keeps_encryption(self):
        safety_api.enable_secrets()
        with storage.edit() as data:
            data["profiles"][0]["name"] = "Новое имя"
        self.assertNotIn(S.UUID, raw_text())
        self.assertEqual(storage.load()["profiles"][0]["name"], "Новое имя")
        self.assertEqual(storage.load()["profiles"][0]["uuid"], S.UUID)

    def test_old_plain_file_reads_while_mode_on(self):
        """Прозрачное чтение: открытый файл (старый или правленный руками) читается
        при включённом режиме и при следующей записи шифруется."""
        safety_api.enable_secrets()
        plain = sample()
        plain.update({k: v for k, v in storage.DEFAULTS.items() if k not in plain})
        with open(storage.STORE, "w", encoding="utf-8") as f:
            json.dump(plain, f)
        self.assertEqual(storage.load()["profiles"][0]["uuid"], S.UUID)
        with storage.edit():
            pass
        self.assertNotIn(S.UUID, raw_text())

    def test_disable_returns_plain_and_cleans_backup(self):
        safety_api.enable_secrets()
        code, out = safety_api.disable_secrets()
        self.assertEqual(code, 200, out)
        self.assertEqual(storage.secrets_mode(), "")
        self.assertIn(S.UUID, raw_text())
        self.assertIn(S.UUID, raw_of(storage.BACKUP))
        self.assertNotIn("dpapi:", raw_text())

    def test_enable_twice_is_harmless(self):
        safety_api.enable_secrets()
        code, out = safety_api.enable_secrets()
        self.assertEqual(code, 200)
        self.assertEqual(storage.load()["profiles"][0]["uuid"], S.UUID)

    def test_pre_copy_exists_and_cleanup_removes_it(self):
        safety_api.enable_secrets()
        self.assertTrue(os.path.isfile(safety_api.PRE_COPY))
        self.assertIn(S.UUID, raw_of(safety_api.PRE_COPY))      # это и есть путь назад
        st = safety_api.status()
        self.assertIn("profiles.json.pre-dpapi", st["secrets"]["leftovers"])
        safety_api.cleanup_copy()
        self.assertFalse(os.path.isfile(safety_api.PRE_COPY))

    def test_failed_verification_restores_original(self):
        """Если после записи данные не совпали, файл возвращается из копии."""
        original = raw_text()
        real_load = storage.load
        calls = {"n": 0}

        def lying_load():
            data = real_load()
            calls["n"] += 1
            if calls["n"] >= 3:                  # проверка после двух проходов
                data["profiles"][0]["uuid"] = "подмена"
            return data

        storage.load = lying_load
        try:
            code, out = safety_api.enable_secrets()
        finally:
            storage.load = real_load
        self.assertEqual(code, 500)
        self.assertIn("всё возвращено", out["error"])
        self.assertEqual(storage.secrets_mode(), "")
        self.assertEqual(json.loads(raw_text()), json.loads(original))
        self.assertEqual(real_load()["profiles"][0]["uuid"], S.UUID)

    def test_foreign_ciphertext_is_error_not_recovery(self):
        """Файл из другой учётки не должен молча заменяться копией или чистым листом."""
        safety_api.enable_secrets()
        data = json.loads(raw_text())
        data["profiles"][0]["uuid"] = dpapi.PREFIX + "QUJD"
        with open(storage.STORE, "w", encoding="utf-8") as f:
            json.dump(data, f)
        before = raw_text()
        with self.assertRaises(storage.SecretsError):
            storage.load()
        self.assertEqual(raw_text(), before)
        self.assertFalse([n for n in os.listdir(S.TMP) if ".broken-" in n])

    def test_status_counts(self):
        st = safety_api.status()["secrets"]
        self.assertGreater(st["plain"], 0)
        self.assertEqual(st["sealed"], 0)
        safety_api.enable_secrets()
        st = safety_api.status()["secrets"]
        self.assertGreater(st["sealed"], 0)
        self.assertEqual(st["plain"], 0)
        self.assertEqual(st["mode"], "dpapi")

    def test_unseal_does_not_touch_other_strings(self):
        data = sample()
        data["profiles"][0]["name"] = dpapi.PREFIX + "QUJD"     # не секретное поле
        copy_of = copy.deepcopy(data)
        storage.unseal(data)
        self.assertEqual(data, copy_of)


@unittest.skipUnless(WIN, "DPAPI только в Windows")
class OtherProcessAndExportTest(unittest.TestCase):
    def setUp(self):
        seed()
        safety_api.enable_secrets()

    def tearDown(self):
        safety_api._remove_flag()
        S.reset_store()

    def test_keeper_like_process_reads_and_writes(self):
        """Сторож - отдельный процесс той же учётки: читает через storage.load()."""
        code = (
            "import sys; sys.path.insert(0, %r); import storage;"
            "d = storage.load(); print(d['profiles'][0]['uuid']);"
            "d['profiles'][0]['name'] = 'from-other-process'; storage.save(d)" % S.APP)
        env = dict(os.environ, ZAPRETPP_DATA=S.TMP, PYTHONUTF8="1")
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                           env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), S.UUID)
        # и записанное тем процессом осталось зашифрованным: режим общий (файл secrets.mode)
        self.assertNotIn(S.UUID, raw_text())
        self.assertEqual(storage.load()["profiles"][0]["name"], "from-other-process")

    def test_export_has_no_keys_and_no_ciphertext(self):
        out = json.dumps(routes_api.export_groups(storage.load()["profiles"][0]))
        for bad in (S.UUID, S.PBK, "dpapi:", "vless://"):
            self.assertNotIn(bad, out)

    def test_public_profile_has_no_secrets(self):
        pub = json.dumps(vless.public(storage.load()["profiles"][0]))
        for bad in (S.UUID, S.PBK, "dpapi:"):
            self.assertNotIn(bad, pub)


class ApiShapeTest(unittest.TestCase):
    def test_paths_registered(self):
        self.assertIn("/api/safety/status", safety_api.GET_PATHS)
        for p in ("enable", "disable", "cleanup"):
            self.assertIn("/api/safety/secrets/" + p, safety_api.POST_PATHS)
        self.assertEqual(safety_api.post("/api/safety/nope", {})[0], 404)

    def test_server_wires_safety_paths(self):
        with open(os.path.join(S.APP, "server.py"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("safety_api.GET_PATHS", text)
        self.assertIn("safety_api.POST_PATHS", text)


# ---------- через настоящий HTTP-сервер и статика ----------
import http.client
import re
import shutil
import threading
from http.server import ThreadingHTTPServer

import checks
import install
import server


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patched = {(install, "legacy_status"): lambda: {},
                       (checks, "xray_running"): lambda: False,
                       (checks, "port_open"): lambda *a, **k: False,
                       (checks, "system_proxy"): lambda: {}}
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

    def req(self, method, path, body=None, token=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        if token:
            headers["X-Panel-Token"] = server.TOKEN
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        raw = r.read().decode("utf-8")
        c.close()
        return r.status, json.loads(raw)

    def test_status_ok_and_post_needs_token(self):
        seed()
        code, out = self.req("GET", "/api/safety/status")
        self.assertEqual(code, 200)
        self.assertIn("secrets", out)
        self.assertNotIn(S.UUID, json.dumps(out))
        code, _ = self.req("POST", "/api/safety/secrets/enable", {}, token=False)
        self.assertEqual(code, 403)
        self.assertEqual(storage.secrets_mode(), "")

    @unittest.skipUnless(WIN, "DPAPI только в Windows")
    def test_enable_disable_over_http_and_state_stays_clean(self):
        seed()
        code, out = self.req("POST", "/api/safety/secrets/enable", {})
        self.assertEqual(code, 200, out)
        code, state = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        text = json.dumps(state)
        for bad in (S.UUID, S.PBK, "dpapi:"):
            self.assertNotIn(bad, text)
        code, out = self.req("POST", "/api/safety/secrets/disable", {})
        self.assertEqual(code, 200, out)
        S.reset_store()


class StaticTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(S.APP, "static", "safety.js"), encoding="utf-8") as f:
            self.js = f.read()
        with open(os.path.join(S.APP, "static", "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_connected_after_app_js(self):
        self.assertLess(self.html.index("/static/app.js"), self.html.index("/static/safety.js"))

    def test_no_raw_fetch_no_innerhtml(self):
        self.assertNotIn("fetch(", self.js, "запросы - через api()")
        self.assertNotIn("innerHTML", self.js, "текст с сервера - только textContent")

    def test_syntax_with_node(self):
        node = shutil.which("node") or os.path.join(
            os.environ.get("ProgramFiles", r"C:\Program Files"), "nodejs", "node.exe")
        if not os.path.isfile(node):
            self.skipTest("нет node.exe - синтаксис safety.js не проверен")
        r = subprocess.run([node, "--check", os.path.join(S.APP, "static", "safety.js")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_style_block_marked(self):
        with open(os.path.join(S.APP, "static", "style.css"), encoding="utf-8") as f:
            self.assertIn("Группа 4", f.read())

    def test_paths_used_by_js_exist_on_server(self):
        for path in re.findall(r'"(/api/safety/[a-z/-]+)"', self.js):
            self.assertIn(path, safety_api.GET_PATHS + safety_api.POST_PATHS)


if __name__ == "__main__":
    unittest.main()

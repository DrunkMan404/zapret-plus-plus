# -*- coding: utf-8 -*-
"""Статика: синтаксис, разметка, секреты в git."""

import io
import os
import py_compile
import re
import subprocess
import unittest

import support as S

STATIC = os.path.join(S.APP, "static")


def read(*parts):
    with io.open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class Syntax(unittest.TestCase):
    def test_all_modules_compile(self):
        for root in (S.APP, os.path.join(S.ROOT, "tests")):
            for name in os.listdir(root):
                if name.endswith(".py"):
                    path = os.path.join(root, name)
                    try:
                        py_compile.compile(path, cfile=os.path.join(S.TMP, "x.pyc"),
                                           doraise=True)
                    except py_compile.PyCompileError as e:
                        self.fail("%s не компилируется: %s" % (name, e.msg))

    def test_js_syntax_with_node(self):
        node = None
        for path in (os.environ.get("NODE"), r"C:\Program Files\nodejs\node.exe"):
            if path and os.path.isfile(path):
                node = path
        if not node:
            self.skipTest("нет node.exe - синтаксис app.js не проверен")
        for name in ("app.js", "system.js"):
            r = subprocess.run([node, "--check", os.path.join(STATIC, name)],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace")
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))


class Markup(unittest.TestCase):
    def test_system_script_connected_after_app(self):
        html = read(STATIC, "index.html")
        self.assertLess(html.index("/static/app.js"), html.index("/static/system.js"),
                        "system.js пользуется функциями app.js, грузить его надо после")
        js = read(STATIC, "system.js")
        self.assertEqual(js.count("fetch("), 1, "новые запросы - через api()")
        self.assertIn("postHeaders()", js)

    def test_uninstall_is_one_dialog_without_happ(self):
        app = read(STATIC, "app.js")
        system = read(STATIC, "system.js")
        self.assertNotIn("async function askUninstall", app, "диалог удаления - в system.js")
        self.assertIn("async function askUninstall", system)
        self.assertEqual(system.count("confirm("), 1, "в system.js confirm() только у выхода")
        self.assertNotIn("включай Happ", read(S.APP, "install.py"))
        for opt in ('option("un-zapret"', 'option("un-files"'):
            self.assertIn(opt, system)

    def test_ids_used_in_js_exist(self):
        html = read(STATIC, "index.html")
        js = read(STATIC, "app.js") + read(STATIC, "system.js")
        missing = [i for i in sorted(set(re.findall(r'getElementById\("([^"]+)"\)', js)))
                   if 'id="%s"' % i not in html]
        self.assertEqual(missing, [], "в index.html нет элементов с такими id")

    def test_token_placeholder_and_reader(self):
        # Без метки сервер не вставит ключ, и ни одна кнопка не сработает
        html = read(STATIC, "index.html")
        self.assertIn('<meta name="panel-token" content="__PANEL_TOKEN__">', html)
        js = read(STATIC, "app.js")
        self.assertIn('meta[name="panel-token"]', js)
        self.assertIn('"X-Panel-Token"', js)

    def test_every_post_carries_token(self):
        # Каждый POST из окна обязан идти через postHeaders(), иначе сервер
        # его отвергнет - а кнопка «молча не работает»
        js = read(STATIC, "app.js")
        posts = js.count('method: "POST"')
        with_token = len(re.findall(r'method: "POST",\s*headers: postHeaders\(\)', js))
        self.assertEqual(posts, with_token, "есть POST без ключа")
        self.assertIn('sendBeacon("/api/bye?t="', js)

    def test_window_never_prefills_secret_link(self):
        self.assertNotIn("profile.link", read(STATIC, "app.js"))


class Takeover(unittest.TestCase):
    def test_already_running_treats_different_exe_as_foreign(self):
        import json
        import socket
        import urllib.request
        import server
        import storage

        class _DummyResp:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps({
                    "version": storage.APP_VERSION,
                    "panel_exe": r"C:\other\ZapretPlusPlus-other.exe",
                }).encode("utf-8")

        class _DummySock:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        saved_conn = socket.create_connection
        saved_open = urllib.request.urlopen
        socket.create_connection = lambda *a, **k: _DummySock()
        urllib.request.urlopen = lambda *a, **k: _DummyResp()
        try:
            self.assertEqual(server.already_running(), "foreign")
        finally:
            socket.create_connection = saved_conn
            urllib.request.urlopen = saved_open

    def test_replace_core_rejects_bad_zip_without_stopping_core(self):
        import zipfile
        import install

        bad_zip = os.path.join(S.TMP, "bad-xray-core.zip")
        with zipfile.ZipFile(bad_zip, "w") as z:
            z.writestr("xray.exe", b"not-a-valid-exe")
        stopped = []
        saved_stop = install.stop_xray
        install.stop_xray = lambda: stopped.append(1) or (1, False)
        try:
            ok, msg = install.replace_core(bad_zip, "v99.0.0")
        finally:
            install.stop_xray = saved_stop
        self.assertFalse(ok)
        self.assertIn("пока не поддерживается приложением", msg)
        self.assertEqual(stopped, [], "при несовместимом архиве ядро не должно останавливаться")


class GitSecrets(unittest.TestCase):
    def tracked(self):
        try:
            r = subprocess.run(["git", "ls-files"], cwd=S.ROOT, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
        except OSError:
            self.skipTest("нет git")
        if r.returncode != 0:
            self.skipTest("не git-репозиторий")
        return [l for l in r.stdout.splitlines() if l]

    def test_no_private_files(self):
        bad = [f for f in self.tracked()
               if re.search(r"(^|/)(profiles\.json(\.|$)|update-token\.txt$|update\.key$|"
                            r"config\.json$)|\.log$", f)]
        self.assertEqual(bad, [], "в git попали личные файлы")

    def test_no_real_links_in_tracked_files(self):
        # Настоящая ссылка - это vless:// с UUID. В тестах UUID из единиц.
        pattern = re.compile(r"(vless|trojan)://([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,})@",
                             re.I)
        found = []
        for f in self.tracked():
            path = os.path.join(S.ROOT, f)
            if not os.path.isfile(path) or os.path.getsize(path) > 2_000_000:
                continue
            try:
                text = io.open(path, encoding="utf-8").read()
            except (UnicodeDecodeError, OSError):
                continue
            for m in pattern.finditer(text):
                if m.group(2) != S.UUID:
                    found.append(f)
        self.assertEqual(found, [], "похоже на настоящую ссылку с UUID")


if __name__ == "__main__":
    unittest.main()

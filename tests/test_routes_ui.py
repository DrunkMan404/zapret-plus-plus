# -*- coding: utf-8 -*-
"""Окно, вкладка «Маршруты»: чистая логика на node, обёртка ошибок, подпись кнопки, сообщения."""

import io
import os
import re
import subprocess
import unittest

import support as S

STATIC = os.path.join(S.APP, "static")
HERE = os.path.dirname(os.path.abspath(__file__))


def read(*parts):
    with io.open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def find_node():
    for path in (os.environ.get("NODE"), r"C:\Program Files\nodejs\node.exe"):
        if path and os.path.isfile(path):
            return path
    return None


# Функции, внутри которых await api() не теряет ошибку: свой try, guarded() из
# routes.js или кнопки-помощники, ловящие сами (sButton, zButton).
SAFE_HEADS = ("guarded(", "sButton(", "zButton(")


def unguarded_api_calls(js):
    """Номера строк `await api(` вне try/catch и вне защищённых обёрток."""
    bad = []
    for m in re.finditer(r"await api\(", js):
        depth, i, heads = 0, m.start() - 1, []
        while i >= 0:
            c = js[i]
            if c == "}":
                depth += 1
            elif c == "{":
                if depth == 0:
                    heads.append(js[max(0, i - 200):i])
                else:
                    depth -= 1
            i -= 1
        ok = any(re.search(r"try\s*$", h) or any(w in h for w in SAFE_HEADS) for h in heads)
        if not ok:
            bad.append(js.count("\n", 0, m.start()) + 1)
    return bad


class Logic(unittest.TestCase):
    def test_pure_logic_on_node(self):
        node = find_node()
        if not node:
            self.skipTest("нет node.exe - логика routes.js не проверена")
        r = subprocess.run([node, os.path.join(HERE, "routes_logic.js"),
                            os.path.join(STATIC, "routes.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_routes_js_syntax(self):
        node = find_node()
        if not node:
            self.skipTest("нет node.exe - синтаксис routes.js не проверен")
        r = subprocess.run([node, "--check", os.path.join(STATIC, "routes.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)


class Errors(unittest.TestCase):
    def test_api_errors_are_never_lost(self):
        # Раньше rename/delete профиля, домена, группы и добавление сервиса падали
        # молча: без try/catch ошибка уходила в консоль, человек видел «ничего не вышло».
        # Чинить так: обернуть обработчик в guarded(...) из routes.js.
        for name in ("app.js", "routes.js"):
            js = read(STATIC, name)
            # reload() зовут только из обработчиков, которые сами ловят ошибки
            allowed = self.reload_lines(js)
            bad = [n for n in unguarded_api_calls(js) if n not in allowed]
            self.assertEqual(bad, [], "%s: await api() без try/catch/guarded, строки %s" % (name, bad))

    @staticmethod
    def reload_lines(js):
        """Строки внутри самой reload(): её ловят вызывающие."""
        m = re.search(r"async function reload\(\) \{\n(.*?)\n\}\n", js, re.S)
        if not m:
            return set()
        start = js.count("\n", 0, m.start()) + 1
        return set(range(start, start + m.group(0).count("\n") + 1))

    def test_checker_catches_bare_call(self):
        # сам проверяльщик: голый await api() он обязан найти
        self.assertEqual(unguarded_api_calls('x.onclick = async function () {\n await api("/a");\n};'), [2])
        self.assertEqual(unguarded_api_calls('x.onclick = guarded(async function () {\n await api("/a");\n});'), [])
        self.assertEqual(unguarded_api_calls('async function f() {\n try {\n await api("/a");\n } catch (e) {}\n}'), [])

    def test_api_explains_network_failure(self):
        js = read(STATIC, "app.js")
        self.assertIn("Нет связи с панелью", js)


class Apply(unittest.TestCase):
    def test_no_press_apply_messages_left(self):
        # Применение теперь само (плашка в routes.js): просьб «нажми Применить» быть не должно
        pattern = re.compile(r"(нажми|нажмите|не забудь нажать|Подтверди)[^\"'\n]*Применить", re.I)
        for name in ("app.js", "routes.js"):
            self.assertIsNone(pattern.search(read(STATIC, name)), name)
        text = read(S.APP, "server.py")
        self.assertNotIn("Нажми «Применить»", text, "server.py: сообщение с просьбой нажать «Применить»")

    def test_apply_button_label_never_changes(self):
        for name in ("app.js", "routes.js"):
            self.assertNotIn("Применить и перезапустить", read(STATIC, name))
        html = read(STATIC, "index.html")
        self.assertRegex(html, r'<button id="btn-apply"[^>]*>Применить</button>')
        js = read(STATIC, "routes.js")
        body = re.search(r"async function routesApplyNow\(\) \{.*?\n\}\n", js, re.S).group(0)
        self.assertNotIn("textContent", body, "подпись кнопки «Применить» должна быть всегда одинаковой")
        app = read(STATIC, "app.js")
        click = re.search(r'getElementById\("btn-apply"\)\.addEventListener.*?\}\);', app, re.S).group(0)
        self.assertNotIn("textContent", click)

    def test_banner_and_delay(self):
        js = read(STATIC, "routes.js")
        self.assertIn("Есть неприменённые изменения", js)
        delay = int(re.search(r"ROUTES_APPLY_DELAY = (\d+)", js).group(1))
        self.assertTrue(3000 <= delay <= 5000, "самоприменение должно быть через 3-5 секунд")
        self.assertIn("Отменить", js)

    def test_every_edit_goes_through_api_hook(self):
        app = read(STATIC, "app.js")
        self.assertIn("routesAfterApi(path)", app)


class Markup(unittest.TestCase):
    def test_script_order_and_ids(self):
        html = read(STATIC, "index.html")
        self.assertLess(html.index("/static/routes.js"), html.index("/static/app.js"),
                        "routes.js грузится первым: app.js зовёт его функции при первой отрисовке")
        js = read(STATIC, "routes.js")
        missing = [i for i in sorted(set(re.findall(r'getElementById\("([^"]+)"\)', js)))
                   if 'id="%s"' % i not in html and i != "routes-pending-left"]
        self.assertEqual(missing, [], "в index.html нет элементов с такими id")

    def test_routes_js_posts_only_through_api(self):
        # Ключ панели добавляет api(); свой fetch POST остался бы без него
        js = read(STATIC, "routes.js")
        self.assertNotIn("fetch(", js)
        self.assertNotIn("XMLHttpRequest", js)

    def test_routes_css_block_present(self):
        css = read(STATIC, "style.css")
        self.assertIn("/* ---------- Маршруты: A ---------- */", css)
        self.assertLess(css.index("Маршруты: A"), len(css))

    def test_no_secrets_in_routes_js(self):
        js = read(STATIC, "routes.js")
        self.assertNotIn("profile.link", js)
        for token in ("vless://", "trojan://", "ss://"):
            self.assertNotIn(token, js)


if __name__ == "__main__":
    unittest.main()

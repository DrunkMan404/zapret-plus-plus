# -*- coding: utf-8 -*-
"""Группа 5, окно: ui.js, i18n.js, стили узкого окна, перевод, клавиатура."""

import io
import json
import os
import re
import subprocess
import unittest

import support as S
from test_routes_ui import find_node, unguarded_api_calls

STATIC = os.path.join(S.APP, "static")
HERE = os.path.dirname(os.path.abspath(__file__))
CYR = re.compile(r"[А-Яа-яЁё]")


def read(*parts):
    with io.open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def run_node(*args):
    node = find_node()
    if not node:
        raise unittest.SkipTest("нет node.exe - окно Группы 5 не проверено")
    return subprocess.run([node] + list(args), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def js_literals(text):
    """Строки в двойных кавычках с кириллицей (комментарии построчно отброшены)."""
    lines = [l for l in text.splitlines() if not l.lstrip().startswith(("//", "/*", "*", "#"))]
    text = chr(10).join(lines)
    text = re.sub(r'"\s*\+\s*[\r\n]\s*"', "", text)      # склейка "..." + "..." - одна строка
    text = re.sub(r"\s//\s.*$", "", text, flags=re.M)
    return [m.group(1) for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"', text) if CYR.search(m.group(1))]


def html_texts(html):
    html = re.sub(r"<(script|style)[\s\S]*?</\1>", "", html)
    out = [" ".join(m.group(1).split()) for m in re.finditer(r">([^<>]*)<", html) if CYR.search(m.group(1))]
    out += [m.group(2) for m in re.finditer(r'(placeholder|title|aria-label)="([^"]*)"', html) if CYR.search(m.group(2))]
    return out


def untranslated(strings):
    """Какие из строк zppTranslate оставляет русскими (проверка на node)."""
    node = find_node()
    if not node:
        raise unittest.SkipTest("нет node.exe - перевод не проверен")
    script = ("const I=require(process.argv[1]);const s=JSON.parse(process.argv[2]);"
              "console.log(JSON.stringify(s.filter(x=>I.zppTranslate(x,'en')===x)));")
    r = subprocess.run([node, "-e", script, os.path.join(STATIC, "i18n.js"), json.dumps(strings)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class Scripts(unittest.TestCase):
    def test_connection_order(self):
        html = read(STATIC, "index.html")
        order = [html.index("/static/%s.js" % n) for n in ("app", "system", "i18n", "ui")]
        self.assertEqual(order, sorted(order), "app -> system -> i18n -> ui: ui.js пользуется ими всеми")

    def test_syntax(self):
        for name in ("ui.js", "i18n.js"):
            r = run_node("--check", os.path.join(STATIC, name))
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))

    def test_pure_logic_on_node(self):
        r = run_node(os.path.join(HERE, "ui_logic.js"), STATIC)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_requests_only_through_api_and_guarded(self):
        js = read(STATIC, "ui.js")
        self.assertEqual(js.count("fetch("), 0, "новые запросы - только через api() (там ключ панели)")
        self.assertEqual(unguarded_api_calls(js), [], "await api() без try/catch")

    def test_ids_exist(self):
        html = read(STATIC, "index.html")
        js = read(STATIC, "ui.js")
        made = set(re.findall(r'\.id = "([^"]+)"', js))
        used = set(re.findall(r'getElementById\("([^"]+)"\)', js))
        missing = [i for i in sorted(used) if 'id="%s"' % i not in html and i not in made]
        self.assertEqual(missing, [], "getElementById без элемента в index.html и без .id = в ui.js")

    def test_server_only_wires_the_module(self):
        text = read(S.APP, "server.py")
        for name in ("def quickadd", "def traffic", "def summarize"):
            self.assertNotIn(name, text, "логика Группы 5 - в app/ui_api.py")
        self.assertIn("ui_api.handle", text)

    def test_ui_js_does_not_redefine_foreign_functions(self):
        # ui.js только вызывает чужое (api, el, say, reload, showTab), не подменяет
        js = read(STATIC, "ui.js")
        for name in ("api", "el", "say", "reload", "showTab", "routesRefresh"):
            self.assertIsNone(re.search(r"^\s*(async )?function %s\(" % name, js, re.M), name)


class Keyboard(unittest.TestCase):
    def test_tabs_are_a_real_tablist(self):
        js = read(STATIC, "ui.js")
        for needle in ('"tablist"', '"tab"', '"tabpanel"', "aria-selected", "uiNextTab(", "tabs[j].focus()"):
            self.assertIn(needle, js)

    def test_dialogs_enter_and_focus(self):
        js = read(STATIC, "ui.js")
        self.assertIn('"DIALOG"', js)
        self.assertIn('e.key !== "Enter"', js)
        self.assertIn("button.primary", js)

    def test_quick_add_enter_and_escape(self):
        js = read(STATIC, "ui.js")
        self.assertIn('e.key === "Enter"', js)
        self.assertIn('e.key === "Escape"', js)

    def test_focus_ring_and_skip_link_styles(self):
        css = read(STATIC, "style.css")
        self.assertIn(":focus-visible", css)
        self.assertIn(".skip:focus", css)
        self.assertIn('a.id = "skip-link"', read(STATIC, "ui.js"))


class Narrow(unittest.TestCase):
    def css(self):
        return read(STATIC, "style.css")

    def test_block_is_last_and_labelled(self):
        css = self.css()
        marks = [m.group(0) for m in re.finditer(r"/\* -{5,} [^*]+ -{5,} \*/", css)]
        self.assertEqual(marks[-1], "/* ---------- Группа 5: интерфейс и удобство ---------- */")

    def test_wide_minimums_are_cancelled_on_narrow_screens(self):
        css = self.css()
        head, group5 = css.split("/* ---------- Группа 5", 1)
        narrow = "".join(re.findall(r"@media \(max-width: 720px\) \{(.*?)\n\}", group5, re.S))
        for m in re.finditer(r"([^{}]+)\{[^{}]*min-width:\s*(\d+)px", head):
            if int(m.group(2)) < 200 or "@media" in m.group(1):
                continue
            sel = m.group(1).strip().split("\n")[-1].strip()
            self.assertIn("min-width: 0", narrow,
                          "селектор %r с min-width %spx вылезет за край узкого окна" % (sel, m.group(2)))
            break

    def test_header_not_sticky_on_phone(self):
        group5 = self.css().split("/* ---------- Группа 5", 1)[1]
        self.assertRegex(group5, r"@media \(max-width: 720px\) \{\s*\.topbar \{ position: static; \}")

    def test_tabs_scroll_instead_of_overflow(self):
        group5 = self.css().split("/* ---------- Группа 5", 1)[1]
        self.assertIn(".tabs-inner { overflow-x: auto;", group5)


class Translation(unittest.TestCase):
    def test_every_markup_text_has_translation(self):
        missing = untranslated(sorted(set(html_texts(read(STATIC, "index.html")))))
        self.assertEqual(missing, [], "эти тексты index.html без перевода в i18n.js")

    def test_ui_js_literals_are_translated(self):
        # всё, что ui.js пишет в окно сам (кроме склеек): в словаре
        lits = [x for x in js_literals(read(STATIC, "ui.js"))
                if not x.endswith(" ") and "«" not in x and not x.startswith("Язык интерфейса")
                and not x.startswith("Interface")]
        self.assertEqual(untranslated(sorted(set(lits))), [], "строки ui.js без перевода")

    def test_server_messages_of_this_group_are_translated(self):
        msgs = [x for x in re.findall(r'"error": "([^"]+)"', read(S.APP, "ui_api.py")) if "%" not in x]
        msgs += re.findall(r'verdict = "([^"]+)"', read(S.APP, "checks.py"))
        self.assertTrue(msgs, "ничего не нашлось - сломан сам тест")
        self.assertEqual(untranslated(sorted(set(msgs))), [], "сообщения сервера без перевода")

    def test_dictionary_has_no_duplicate_keys(self):
        src = read(STATIC, "i18n.js")
        body = src[src.index("const ZPP_EN"):src.index("const ZPP_RULES")]
        keys = re.findall(r'"((?:[^"\\]|\\.)+)":\s*"', body)
        dups = sorted({k for k in keys if keys.count(k) > 1})
        self.assertEqual(dups, [], "повторяющиеся ключи словаря")

    def test_switcher_and_persistence(self):
        js = read(STATIC, "ui.js")
        self.assertIn("btn-lang", js)
        self.assertIn('"zpp-lang"', js)
        self.assertIn("MutationObserver", js)          # перевод и того, что рисуется позже
        self.assertIn("window[name] = function", js)   # confirm()/alert() тоже
        self.assertIn("orig(zppTranslate(msg, uiLang))", js)

    def test_translation_is_off_by_default(self):
        # без выбора язык русский: ничего не должно переводиться само
        js = read(STATIC, "ui.js")
        self.assertIn("uiPickLang(localStorage.getItem(UI_LANG_KEY))", js)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Окно серверов и подписок (servers.js): разметка, обработка ошибок, чистая логика на node."""

import io
import json
import os
import re
import subprocess
import unittest

import support as S
from test_routes_ui import find_node, unguarded_api_calls

STATIC = os.path.join(S.APP, "static")


def read(name):
    with io.open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const ctx = {};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const out = {};
const pool = [{name: "A", fp: "1.1.1.1:443"}, {name: "B", fp: "2.2.2.2:443"}, {name: "B", fp: "3.3.3.3:443"}];
out.byFp = vm.runInContext("serversPinOptions", ctx)(pool, {pin: "B", pin_fp: "3.3.3.3:443"});
out.legacyUnique = vm.runInContext("serversPinOptions", ctx)(pool, {pin: "A"});
out.legacyAmbiguous = vm.runInContext("serversPinOptions", ctx)(pool, {pin: "B"});
out.gone = vm.runInContext("serversPinOptions", ctx)(pool, {pin: "Z", pin_fp: "9.9.9.9:443"});
out.none = vm.runInContext("serversPinOptions", ctx)(pool, {});
const shared = [{name: "Germany", fp: "4.4.4.4:443"}, {name: "Gemini", fp: "4.4.4.4:443"},
  {name: "United Arab Emirates", fp: "4.4.4.4:443"}];
out.shared = vm.runInContext("serversPinOptions", ctx)(shared, {pin: "Germany", pin_fp: shared[0].fp});
out.sharedRenamed = vm.runInContext("serversPinOptions", ctx)(shared,
  {pin: "Old name", pin_fp: shared[0].fp});
ctx.state = {servers_ext: {pools: {p1: shared}}};
ctx.el = function (tag, cls, label) {
  return {label, options: [], appendChild(option) { this.options.push(option); },
    addEventListener(event, handler) { this[event] = handler; }};
};
ctx.guarded = (handler) => handler;
ctx.api = async (path, body) => { out.pinRequest = {path, body}; return {}; };
ctx.say = ctx.reload = () => {};
const select = vm.runInContext("serversPinSelect", ctx)({id: "p1"},
  {id: "g1", pin: "Germany", pin_fp: shared[0].fp});
select.value = select.options.find((option) => option.label === "Только Gemini").value;
const hint = vm.runInContext("serversPinHint", ctx);
out.hintBroken = hint({pin: "B"}, {text: "закрепление нарушено: сервера нет"});
out.hintOk = hint({pin: "B"}, undefined);
out.hintNone = hint({}, undefined);
const rv = vm.runInContext("serversRowView", ctx);
out.rowOk = rv({ok: true, ms: 42}, {mbps: 9.5});
out.rowDead = rv({ok: false}, undefined);
out.rowUnknown = rv({ok: null, note: "UDP"}, undefined);
out.summary = vm.runInContext("serversImportSummary", ctx)({domains: 3, servers: 2,
  servers_by_protocol: {vmess: 2}, sub_urls: 1, skipped: {"ссылки tuic://": 2}, ignored_rules: 1});
out.summaryEmpty = vm.runInContext("serversImportSummary", ctx)({skipped: {}});
select.change().then(() => console.log(JSON.stringify(out))).catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
"""


class Markup(unittest.TestCase):
    def test_script_connected_after_app(self):
        html = read("index.html")
        self.assertLess(html.index("/static/app.js"), html.index("/static/servers.js"))
        self.assertIn('id="servers-import"', html)

    def test_only_api_helper_for_requests(self):
        js = read("servers.js")
        self.assertEqual(js.count("fetch("), 0, "запросы - только через api()")

    def test_api_errors_are_never_lost(self):
        js = read("servers.js")
        bad = unguarded_api_calls(js)
        self.assertEqual(bad, [], "servers.js: await api() без try/guarded/sButton, строки %s" % bad)

    def test_app_calls_hooks_safely(self):
        app = read("app.js")
        for name in ("serversPinSelect", "serversPinNote", "serversDecorateSub",
                     "serversRenderImport"):
            self.assertIn('typeof %s === "function"' % name, app, name)

    def test_old_pin_by_name_ui_is_gone(self):
        # Закрепление сохраняется с именем и отпечатком host:port.
        self.assertNotIn("pinSel.value }", read("app.js"))
        self.assertIn("pin_fp", read("servers.js"))

    def test_style_block_present(self):
        self.assertIn("Группа 3", read("style.css"))


class Logic(unittest.TestCase):
    def run_harness(self):
        node = find_node()
        if not node:
            self.skipTest("нет node.exe - логика servers.js не проверена")
        path = os.path.join(S.TMP, "servers-harness.js")
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(HARNESS)
        r = subprocess.run([node, path, os.path.join(STATIC, "servers.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_syntax(self):
        node = find_node()
        if not node:
            self.skipTest("нет node.exe - синтаксис servers.js не проверен")
        r = subprocess.run([node, "--check", os.path.join(STATIC, "servers.js")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_pin_options(self):
        out = self.run_harness()
        sel = [o["value"] for o in out["byFp"]["options"] if o["selected"]]
        self.assertEqual(sel, ["2"], "одноимённые различаются по адресу")
        self.assertFalse(out["byFp"]["gone"])
        labels = [o["label"] for o in out["byFp"]["options"]]
        self.assertIn("Только B (3.3.3.3:443)", labels)
        self.assertEqual(labels[0], "Только A")
        self.assertEqual([o["value"] for o in out["legacyUnique"]["options"] if o["selected"]],
                         ["0"])
        # старое закрепление по неоднозначному имени - не выбираем наугад
        self.assertEqual([o for o in out["legacyAmbiguous"]["options"] if o["selected"]], [])
        self.assertTrue(out["legacyAmbiguous"]["gone"])
        self.assertTrue(out["gone"]["gone"])
        self.assertFalse(out["none"]["gone"])

    def test_pin_hint(self):
        out = self.run_harness()
        self.assertTrue(out["hintBroken"]["bad"])
        self.assertTrue(out["hintBroken"]["text"].startswith("⚠ Закрепление нарушено"))
        self.assertIn("заблокирован", out["hintBroken"]["text"])
        self.assertFalse(out["hintOk"]["bad"])
        self.assertIsNone(out["hintNone"])

    def test_servers_sharing_an_endpoint_can_be_selected_individually(self):
        out = self.run_harness()
        self.assertEqual(out["pinRequest"], {"path": "/api/groups/pin", "body": {
            "id": "p1", "group": "g1", "server": "Gemini", "fp": "4.4.4.4:443",
            "confirm_unpin": False}})
        for key in ("shared", "sharedRenamed"):
            options = out[key]["options"]
            self.assertEqual(len({o["value"] for o in options}), 3)
            self.assertEqual([o["name"] for o in options if o["selected"]], ["Germany"])
            self.assertFalse(out[key]["gone"])

    def test_row_view(self):
        out = self.run_harness()
        self.assertEqual((out["rowOk"]["cls"], out["rowOk"]["text"], out["rowOk"]["speed"]),
                         ("ok", "42 мс", "9.5 Мбит/с"))
        self.assertEqual((out["rowDead"]["cls"], out["rowDead"]["text"]), ("bad", "недоступен"))
        self.assertEqual((out["rowUnknown"]["cls"], out["rowUnknown"]["text"]), ("unk", "UDP"))

    def test_import_summary(self):
        out = self.run_harness()
        self.assertIn("доменов: 3", out["summary"])
        self.assertIn("серверов: 2 (vmess 2)", out["summary"])
        self.assertIn("Пропущено: ссылки tuic:// 2", out["summary"])
        self.assertEqual(out["summaryEmpty"], "Ничего подходящего не найдено")


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Обновление: контрольные суммы (digest + SHA256SUMS) и откат неудачной версии."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer

import support as S  # noqa: F401  - первым

import storage
import updater
import safety_api

MZ = b"MZ" + b"\x00" * 64


def sha(data):
    return hashlib.sha256(data).hexdigest()


class PublicUpdatesTest(unittest.TestCase):
    def test_legacy_token_is_not_sent(self):
        result = subprocess.CompletedProcess([], 0, stdout='{"tag_name":"v1.0.0"}\n200')
        with mock.patch.object(os, "environ", dict(os.environ, ZAPRETPP_GH_TOKEN="unused-local-value")), \
                mock.patch.object(updater, "_routes", return_value=[None]), \
                mock.patch.object(subprocess, "run", return_value=result) as run:
            info, _ = updater._check()
        self.assertEqual(info["latest"], "1.0.0")
        self.assertNotIn("unused-local-value", str(run.call_args))
        self.assertNotIn("Authorization", str(run.call_args))
        self.assertNotIn("key", info)


class SumsTest(unittest.TestCase):
    def test_parse_sums(self):
        h1, h2 = "a" * 64, "B" * 64
        text = "%s  ZapretPlusPlus-1.0-full.exe\n%s *dir\\ZapretPlusPlus-1.0-lite.exe\nмусор\n" % (h1, h2)
        self.assertEqual(updater.parse_sums(text), {
            "ZapretPlusPlus-1.0-full.exe": h1,
            "ZapretPlusPlus-1.0-lite.exe": h2.lower()})
        self.assertEqual(updater.parse_sums(""), {})
        self.assertEqual(updater.parse_sums("abc  file.exe"), {})      # сумма не 64 знака

    def test_pick_sums(self):
        assets = [{"name": "ZapretPlusPlus-1-full.exe"}, {"name": "SHA256SUMS"}]
        self.assertEqual(updater._pick_sums(assets)["name"], "SHA256SUMS")
        self.assertEqual(updater._pick_sums([{"name": "sha256sums.TXT"}])["name"], "sha256sums.TXT")
        self.assertIsNone(updater._pick_sums([{"name": "ZapretPlusPlus-1-full.exe"}]))
        # файл сумм не принимают за сборку
        self.assertIsNone(updater._pick([{"name": "SHA256SUMS"}]))


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="zpp-ver-")
        self.path = os.path.join(self.dir, "f.exe")
        with open(self.path, "wb") as f:
            f.write(MZ)
        self.h = sha(MZ)
        self.name = "ZapretPlusPlus-9.9.9-full.exe"

    def asset(self, digest=None):
        a = {"name": self.name}
        if digest:
            a["digest"] = "sha256:" + digest
        return a

    def test_old_release_without_sums_still_works(self):
        self.assertEqual(updater._verify(self.path, self.asset(self.h)), "")
        self.assertEqual(updater._verify(self.path, self.asset()), "")     # совсем без сумм

    def test_not_a_program(self):
        with open(self.path, "wb") as f:
            f.write(b"<html>")
        self.assertIn("не программа", updater._verify(self.path, self.asset()))

    def test_digest_mismatch(self):
        self.assertIn("не совпала", updater._verify(self.path, self.asset("0" * 64)))

    def test_sums_file_match_and_mismatch(self):
        self.assertEqual(updater._verify(self.path, self.asset(), {self.name: self.h}), "")
        bad = updater._verify(self.path, self.asset(), {self.name: "1" * 64})
        self.assertIn("SHA256SUMS", bad)

    def test_sums_file_wins_even_if_digest_ok(self):
        """Подмена файла при верном digest (digest тоже от GitHub) ловится файлом сумм."""
        bad = updater._verify(self.path, self.asset(self.h), {self.name: "1" * 64})
        self.assertTrue(bad)

    def test_sums_without_our_file_is_refusal(self):
        bad = updater._verify(self.path, self.asset(self.h), {"other.exe": self.h})
        self.assertIn("нет строки", bad)


# ---------- apply(): порядок запуска, страж, сбой запуска ----------

class FakeProc:
    pid = 4242


class ApplyFlowTest(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.dir = tempfile.mkdtemp(prefix="zpp-apply-")
        self.exe = os.path.join(self.dir, "panel.exe")
        with open(self.exe, "wb") as f:
            f.write(MZ + b"OLD")
        self.new = MZ + b"NEW"
        self.popen = []
        self.saved = {k: getattr(updater, k) for k in ("check", "_download", "_remove")}
        self.saved_exe = storage.EXE_PATH
        self.saved_sub = updater.subprocess.Popen
        storage.EXE_PATH = self.exe
        sys.frozen = True
        updater.check = lambda force=False: {"available": True, "latest": "9.9.9"}
        with updater._lock:
            updater._state["asset"] = {"name": "x.exe", "size": len(self.new), "url": "u",
                                       "browser_download_url": "u"}

        def download(asset, part, title):
            with open(part, "wb") as f:
                f.write(self.new)
            return True, ""
        updater._download = download

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(updater, k, v)
        storage.EXE_PATH = self.saved_exe
        updater.subprocess.Popen = self.saved_sub
        del sys.frozen

    def test_guard_started_after_new_version(self):
        def popen(args, **kw):
            self.popen.append(args)
            return FakeProc()
        updater.subprocess.Popen = popen
        ok, msg = updater.apply()
        self.assertTrue(ok, msg)
        self.assertEqual(self.popen[0], [self.exe])                       # новая версия
        self.assertEqual(self.popen[1][1:], [updater.GUARD_FLAG, updater.PENDING])
        self.assertEqual(self.popen[1][0], self.exe + ".old")             # страж - прежний файл
        with open(updater.PENDING, encoding="utf-8") as f:
            pending = json.load(f)
        self.assertEqual(pending["new_pid"], FakeProc.pid)
        self.assertEqual(pending["version"], "9.9.9")
        with open(self.exe, "rb") as f:
            self.assertEqual(f.read(), self.new)
        with open(self.exe + ".old", "rb") as f:
            self.assertEqual(f.read(), MZ + b"OLD")

    def test_new_exe_that_cannot_start_is_rolled_back_at_once(self):
        def popen(args, **kw):
            raise OSError("не запускается")
        updater.subprocess.Popen = popen
        ok, msg = updater.apply()
        self.assertFalse(ok)
        self.assertIn("оставлена прежняя", msg)
        with open(self.exe, "rb") as f:
            self.assertEqual(f.read(), MZ + b"OLD")
        self.assertFalse(os.path.exists(self.exe + ".old"))
        self.assertIn("не запускается", updater.last_failure()["reason"])

    def _refused(self, fetch):
        calls = []
        updater.subprocess.Popen = lambda *a, **k: calls.append(a)
        saved = updater._fetch_sums
        updater._fetch_sums = fetch
        with updater._lock:
            updater._state["asset"]["_sums"] = {"name": "SHA256SUMS", "url": "u",
                                                "browser_download_url": "u"}
        try:
            ok, msg = updater.apply()
        finally:
            updater._fetch_sums = saved
        self.assertFalse(ok)
        self.assertEqual(calls, [], "новая версия запускаться не должна")
        with open(self.exe, "rb") as f:
            self.assertEqual(f.read(), MZ + b"OLD")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "x.exe.part")))
        return msg

    def test_sums_declared_but_unreachable_refuses(self):
        msg = self._refused(lambda a: ({}, "файл сумм SHA256SUMS не скачался"))
        self.assertIn("не скачался", msg)

    def test_sums_mismatch_refuses(self):
        msg = self._refused(lambda a: ({"x.exe": "1" * 64}, ""))
        self.assertIn("SHA256SUMS", msg)

    def test_sums_match_installs(self):
        updater.subprocess.Popen = lambda *a, **k: FakeProc()
        saved = updater._fetch_sums
        updater._fetch_sums = lambda a: ({"x.exe": sha(self.new)}, "")
        with updater._lock:
            updater._state["asset"]["_sums"] = {"name": "SHA256SUMS"}
        try:
            ok, msg = updater.apply()
        finally:
            updater._fetch_sums = saved
        self.assertTrue(ok, msg)


# ---------- страж ----------

class _State(BaseHTTPRequestHandler):
    version = "9.9.9"

    def do_GET(self):
        body = json.dumps({"version": self.version}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def serve(version):
    handler = type("H", (_State,), {"version": version})
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class GuardTest(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.dir = tempfile.mkdtemp(prefix="zpp-guard-")
        self.exe = os.path.join(self.dir, "panel.exe")
        self.old = self.exe + ".old"
        with open(self.exe, "wb") as f:
            f.write(b"NEW-not-a-program")
        with open(self.old, "wb") as f:
            f.write(b"OLD-not-a-program")        # Popen его не запустит: OSError ловится
        self.pending = {"target": self.exe, "old": self.old, "exe": self.exe,
                        "version": "9.9.9", "from_version": "1.0.0", "old_pid": 0,
                        "new_pid": 0, "port": 1, "timeout": 0.5, "started": time.time()}
        self.pfile = updater.PENDING
        with open(self.pfile, "w", encoding="utf-8") as f:
            json.dump(self.pending, f)
        self.grace = updater.GUARD_GRACE
        updater.ROLLBACK_PAUSE = updater.DEAD_RECHECK = 0
        updater.GUARD_POLL = 0.1

    def tearDown(self):
        updater.GUARD_GRACE = self.grace

    def content(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_success_when_new_version_answers(self):
        srv = serve("9.9.9")
        try:
            self.pending["port"] = srv.server_address[1]
            with open(self.pfile, "w", encoding="utf-8") as f:
                json.dump(self.pending, f)
            self.assertEqual(updater.guard_main([self.pfile]), 0)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(self.content(self.exe), b"NEW-not-a-program")      # ничего не откатили
        self.assertFalse(os.path.exists(updater.PENDING))
        self.assertEqual(updater.last_failure(), {})

    def test_success_clears_old_failure(self):
        updater._write_json(updater.FAILED, {"version": "9.9.8", "reason": "x"})
        self.test_success_when_new_version_answers()
        self.assertEqual(updater.last_failure(), {})

    def test_timeout_restores_old_and_records_reason(self):
        self.assertEqual(updater.guard_main([self.pfile]), 1)       # порт 1: никто не отвечает
        self.assertEqual(self.content(self.exe), b"OLD-not-a-program")
        self.assertFalse(os.path.exists(self.old))
        fail = updater.last_failure()
        self.assertIn("не отозвалась", fail["reason"])
        self.assertTrue(fail["restored"])
        self.assertEqual(fail["version"], "9.9.9")
        self.assertFalse(os.path.exists(updater.PENDING))
        with open(updater.GUARD_LOG, encoding="utf-8") as f:
            self.assertIn("откат", f.read())

    def test_wrong_version_on_port_counts_as_no_answer(self):
        srv = serve("1.0.0")                                        # отвечает прежняя
        try:
            self.pending["port"] = srv.server_address[1]
            with open(self.pfile, "w", encoding="utf-8") as f:
                json.dump(self.pending, f)
            self.assertEqual(updater.guard_main([self.pfile]), 1)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(self.content(self.exe), b"OLD-not-a-program")

    def test_dead_new_process_rolls_back_before_timeout(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        updater.GUARD_GRACE = 0
        self.pending.update({"new_pid": p.pid, "timeout": 120})
        with open(self.pfile, "w", encoding="utf-8") as f:
            json.dump(self.pending, f)
        started = time.time()
        self.assertEqual(updater.guard_main([self.pfile]), 1)
        self.assertLess(time.time() - started, 30)
        self.assertIn("закрылась", updater.last_failure()["reason"])
        self.assertEqual(self.content(self.exe), b"OLD-not-a-program")

    def test_other_name_case_removes_new_file_keeps_old(self):
        new = os.path.join(self.dir, "ZapretPlusPlus-9.9.9-full.exe")
        with open(new, "wb") as f:
            f.write(b"NEW")
        cur = os.path.join(self.dir, "ZapretPlusPlus-1.0.0-full.exe")
        with open(cur, "wb") as f:
            f.write(b"CUR")
        self.pending.update({"target": new, "old": cur, "exe": cur})
        with open(self.pfile, "w", encoding="utf-8") as f:
            json.dump(self.pending, f)
        self.assertEqual(updater.guard_main([self.pfile]), 1)
        self.assertFalse(os.path.exists(new))
        self.assertEqual(self.content(cur), b"CUR")

    def test_rollback_kills_the_new_process(self):
        victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        try:
            self.pending["new_pid"] = victim.pid
            with open(self.pfile, "w", encoding="utf-8") as f:
                json.dump(self.pending, f)
            updater.GUARD_GRACE = 999            # смерть процесса не причина: ждём срока
            self.assertEqual(updater.guard_main([self.pfile]), 1)
            victim.wait(timeout=20)
            self.assertIsNotNone(victim.poll(), "новая версия должна быть остановлена")
        finally:
            if victim.poll() is None:
                victim.kill()

    def test_broken_pending_file_is_harmless(self):
        with open(self.pfile, "w", encoding="utf-8") as f:
            f.write("{не json")
        self.assertEqual(updater.guard_main([self.pfile]), 2)
        self.assertEqual(updater.guard_main([]), 2)

    def test_failure_visible_in_status_and_dismissable(self):
        updater._write_json(updater.FAILED, {"version": "9.9.9", "reason": "r", "at": "t"})
        self.assertEqual(safety_api.status()["update_failure"]["version"], "9.9.9")
        self.assertEqual(safety_api.post("/api/safety/update-failure/dismiss", {})[0], 200)
        self.assertEqual(safety_api.status()["update_failure"], {})

    def test_server_dispatches_guard_flag(self):
        with open(os.path.join(S.APP, "server.py"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("updater.GUARD_FLAG in sys.argv", text)


if __name__ == "__main__":
    unittest.main()

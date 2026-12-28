# -*- coding: utf-8 -*-
"""Шапка, значок в трее, уведомления, мастер первого запуска.

Без трея и прав администратора: логика вынесена в чистые функции и классы
(tray.menu_items, system_api.Notifier, wizard_run с подменённым env), а
сеть проверяется поддельным SOCKS5 на localhost.
"""

import io
import os
import socket
import threading
import time
import unittest

import support as S
import checks
import install
import storage
import subs
import system_api as A
import tray
import vless


# ---------- значок: меню, подсказка, пиксели ----------

class TrayLogic(unittest.TestCase):
    def test_menu_has_four_actions_and_status(self):
        items = tray.menu_items({"disabled": False, "text": "Всё хорошо"})
        cmds = [i[0] for i in items if i]
        self.assertEqual(cmds, [tray.CMD_OPEN, tray.CMD_TOGGLE, tray.CMD_STATUS, tray.CMD_QUIT])
        status = [i for i in items if i and i[0] == tray.CMD_STATUS][0]
        self.assertEqual(status[1], "Всё хорошо")
        self.assertFalse(status[2], "строка статуса не должна нажиматься")

    def test_toggle_label_follows_state(self):
        on = [i for i in tray.menu_items({"disabled": False}) if i and i[0] == tray.CMD_TOGGLE][0]
        off = [i for i in tray.menu_items({"disabled": True}) if i and i[0] == tray.CMD_TOGGLE][0]
        self.assertEqual(on[1], "Отключить")
        self.assertEqual(off[1], "Включить")

    def test_tooltip_fits_shell_limit(self):
        self.assertLessEqual(len(tray.tooltip({"text": "я" * 500})), 127)

    def test_icon_pixels_differ_by_state_and_have_size(self):
        ok, bad = tray.icon_pixels("ok"), tray.icon_pixels("bad")
        self.assertEqual(len(ok), 32 * 32 * 4)
        self.assertNotEqual(ok, bad)
        self.assertEqual(ok[3], 0, "угол должен быть прозрачным")

    def test_tray_does_not_start_without_windows(self):
        if os.name == "nt":
            self.skipTest("это Windows")
        self.assertFalse(tray.Tray(lambda: {}, lambda c: None).start())


# ---------- честный статус ядра ----------

class CoreStatus(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.saved = (install.core_holds_port, install.port_owner, checks.xray_running)

    def tearDown(self):
        install.core_holds_port, install.port_owner, checks.xray_running = self.saved
        with A._lat_lock:
            A._lat.update({"ms": None, "ok": None, "ip": "", "at": 0.0})

    def set(self, holds, owner, running):
        install.core_holds_port = lambda: holds
        install.port_owner = lambda: owner
        checks.xray_running = lambda: running

    def test_our_core_holds_port(self):
        self.set(True, (10, "x"), True)
        info = A.header()
        self.assertEqual(info["state"], "ours")
        self.assertTrue(info["ok"])

    def test_foreign_core_is_not_counted(self):
        # Ядро Happ слушает наш порт, xray.exe в списке процессов есть
        self.set(False, (77, r"C:\Happ\xray.exe"), True)
        info = A.header()
        self.assertEqual(info["state"], "foreign")
        self.assertFalse(info["ok"])
        self.assertIn("xray.exe", info["label"])

    def test_xray_running_but_not_listening(self):
        self.set(False, (0, ""), True)
        self.assertEqual(A.header()["state"], "down")
        self.assertIn("не слушает", A.header()["label"])

    def test_short_read_failure_is_not_a_crash(self):
        # Путь процесса на миг не прочитался: порт при этом отвечает - «ядро отключилось» не показываем
        self.set(True, (10, "x"), True)
        self.assertEqual(A.header()["state"], "ours")
        saved = checks.port_open
        try:
            checks.port_open = lambda port, timeout=1.0: True
            self.set(False, (0, ""), True)
            self.assertEqual(A.header()["state"], "ours")
            checks.port_open = lambda port, timeout=1.0: False
            self.assertEqual(A.header()["state"], "down", "порт молчит - это настоящее падение")
        finally:
            checks.port_open = saved

    def test_nothing_running(self):
        self.set(False, (0, ""), False)
        self.assertEqual(A.header()["label"], "ядро не запущено")

    def test_disabled_is_not_a_failure_state(self):
        with storage.edit() as d:
            d["disabled"] = True
        self.set(False, (0, ""), False)
        self.assertEqual(A.header()["state"], "off")

    def test_latency_shown_only_for_our_fresh_core(self):
        self.set(True, (10, "x"), True)
        with A._lat_lock:
            A._lat.update({"ms": 123, "ok": True, "at": time.time()})
        self.assertEqual(A.header()["latency_ms"], 123)
        self.assertIn("123 мс", A.status_line())
        with A._lat_lock:
            A._lat["at"] = time.time() - 10000          # замер протух
        self.assertIsNone(A.header()["latency_ms"])
        self.set(False, (77, "y.exe"), True)
        with A._lat_lock:
            A._lat["at"] = time.time()
        self.assertIsNone(A.header()["latency_ms"], "чужое ядро - задержку не показываем")

    def test_tunnel_dead_is_visible(self):
        self.set(True, (10, "x"), True)
        with A._lat_lock:
            A._lat.update({"ms": None, "ok": False, "at": time.time()})
        self.assertIn("туннель не отвечает", A.status_line())


# ---------- SOCKS5 + HTTP поддельным сервером ----------

class FakeSocks(threading.Thread):
    """SOCKS5, который вместо настоящего соединения сам отвечает на GET."""

    def __init__(self, reply=b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n203.0.113.9\n",
                 refuse=False):
        threading.Thread.__init__(self, daemon=True)
        self.reply, self.refuse = reply, refuse
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.asked = []

    def run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                conn.recv(3)
                conn.sendall(b"\x05\x00")
                head = conn.recv(4)
                n = conn.recv(1)[0]
                self.asked.append(conn.recv(n).decode())
                conn.recv(2)
                if self.refuse:
                    conn.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                    continue
                conn.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
                conn.recv(4096)
                conn.sendall(self.reply)
            except Exception:
                pass
            finally:
                conn.close()

    def close(self):
        self.sock.close()


class SocksProbe(unittest.TestCase):
    def test_http_get_through_socks(self):
        srv = FakeSocks()
        srv.start()
        try:
            status, body, ms = A.http_get(srv.port, "http://api.example.com/x", 3)
            self.assertEqual(status, 200)
            self.assertEqual(body.strip(), b"203.0.113.9")
            self.assertEqual(srv.asked, ["api.example.com"])
            self.assertGreaterEqual(ms, 0)
        finally:
            srv.close()

    def test_socks_refusal_raises(self):
        srv = FakeSocks(refuse=True)
        srv.start()
        try:
            with self.assertRaises(OSError):
                A.http_get(srv.port, "http://a.example.com/", 3)
        finally:
            srv.close()

    def test_sample_once_records_latency_and_ip(self):
        S.reset_store()
        srv = FakeSocks()
        srv.start()
        try:
            with storage.edit() as d:
                p = A.new_profile(d, "T")
                p["port"] = srv.port
            ok, ms, ip = A.sample_once()
            self.assertTrue(ok)
            self.assertEqual(ip, "203.0.113.9")
            self.assertEqual(A.exit_ip(), "203.0.113.9")
        finally:
            srv.close()

    def test_sample_without_profile_is_unknown_not_failure(self):
        S.reset_store()
        A.sample_once()
        self.assertIsNone(A._lat["ok"])


# ---------- уведомления ----------

class MemStore:
    def __init__(self):
        self.data = {}

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


class FakeEnv:
    def __init__(self):
        self.is_disabled = False
        self.is_held = False
        self.core = True
        self.subs = []
        self.upd = {}
        self.srv = {}
        self.ip = ""

    def disabled(self): return self.is_disabled
    def held(self): return self.is_held
    def core_ok(self): return self.core
    def subscriptions(self): return self.subs
    def update(self): return self.upd
    def servers(self): return self.srv
    def exit_ip(self): return self.ip


class Notifications(unittest.TestCase):
    def setUp(self):
        self.env = FakeEnv()
        self.store = MemStore()
        self.sent = []
        self.n = A.Notifier(self.env, self.store, lambda *a: self.sent.append(a))

    def kinds(self):
        return [s[0] for s in self.sent]

    def test_core_fell_after_confirmation_not_on_first_miss(self):
        self.n.poll()
        self.env.core = False
        self.n.poll()
        self.assertEqual(self.kinds(), [], "одна пропущенная проверка - ещё не авария")
        self.n.poll()
        self.assertEqual(self.kinds(), ["core-down"])
        self.n.poll()
        self.assertEqual(self.kinds(), ["core-down"], "повторять нельзя")

    def test_core_stuck_then_back(self):
        self.n.poll()
        self.env.core = False
        for _ in range(A.Notifier(self.env, self.store, None).stuck):
            self.n.poll()
        self.assertEqual(self.kinds(), ["core-down", "core-stuck"])
        self.env.core = True
        self.n.poll()
        self.assertEqual(self.kinds()[-1], "core-up")

    def test_core_never_started(self):
        self.env.core = False
        for _ in range(self.n.stuck):
            self.n.poll()
        self.assertEqual(self.kinds(), ["core-stuck"])

    def test_disabled_and_restart_are_silent(self):
        self.n.poll()
        self.env.core = False
        self.env.is_disabled = True
        for _ in range(10):
            self.n.poll()
        self.env.is_disabled = False
        self.env.is_held = True
        for _ in range(10):
            self.n.poll()
        self.assertEqual(self.sent, [])

    def test_subscription_expiring_once_per_expiry_date(self):
        self.env.subs = [{"id": "s1", "title": "Моя", "days_left": 3, "expire": "01.01.2030"},
                         {"id": "s2", "title": "Далеко", "days_left": 40, "expire": "01.06.2030"},
                         {"id": "s4", "title": "Неделя", "days_left": 10, "expire": "02.06.2030"},
                         {"id": "s3", "title": "Безлимит", "days_left": None, "expire": None}]
        self.n.poll()
        self.n.poll()
        self.assertEqual(self.kinds(), ["sub-expiry"])
        self.assertIn("через 3 дн.", self.sent[0][2])
        self.assertIn("Моя", self.sent[0][2])
        # продлили: новая дата - новое предупреждение
        self.env.subs = [{"id": "s1", "title": "Моя", "days_left": 2, "expire": "04.01.2030"}]
        self.n.poll()
        self.assertEqual(self.kinds(), ["sub-expiry", "sub-expiry"])

    def test_subscription_texts(self):
        self.env.subs = [{"id": "a", "title": "A", "days_left": 0, "expire": "x"},
                         {"id": "b", "title": "B", "days_left": -2, "expire": "y"}]
        self.n.poll()
        texts = " | ".join(s[2] for s in self.sent)
        self.assertIn("кончается сегодня", texts)
        self.assertIn("закончилась", texts)

    def test_subscription_mark_survives_restart(self):
        self.env.subs = [{"id": "s1", "title": "M", "days_left": 1, "expire": "e"}]
        self.n.poll()
        again = A.Notifier(self.env, self.store, lambda *a: self.sent.append(a))
        again.poll()
        self.assertEqual(len(self.sent), 1)

    def test_new_version_once(self):
        self.env.upd = {"available": True, "latest": "9.9.9"}
        self.n.poll()
        self.n.poll()
        self.assertEqual(self.kinds(), ["update"])
        self.assertIn("9.9.9", self.sent[0][2])
        self.env.upd = {"available": True, "latest": "9.9.10"}
        self.n.poll()
        self.assertEqual(self.kinds(), ["update", "update"])
        self.env.upd = {"available": False, "latest": "9.9.10"}
        self.n.poll()
        self.assertEqual(len(self.sent), 2)

    def test_server_change_is_not_notified(self):
        # Смена сервера или выходного адреса - не повод для уведомления:
        # балансировщик переключается сам, и это происходило каждые секунды
        self.env.srv = {1: ("Германия", "203.0.113.1", 443)}
        self.env.ip = "203.0.113.50"
        self.n.poll()
        self.env.srv = {1: ("Германия", "203.0.113.2", 443)}
        self.env.ip = "203.0.113.51"
        self.n.poll()
        self.assertEqual(self.sent, [])

    def test_broken_env_does_not_kill_poll(self):
        def boom():
            raise RuntimeError("x")
        self.env.subscriptions = boom
        self.n.poll()          # не должно бросить

    def test_file_store_roundtrip_and_garbage(self):
        path = os.path.join(S.TMP, "seen.json")
        st = A.FileStore(path)
        self.assertEqual(st.load(), {})
        st.save({"version": "1"})
        self.assertEqual(st.load(), {"version": "1"})
        with io.open(path, "w") as f:
            f.write("{мусор")
        self.assertEqual(st.load(), {})


class DeliverAndWatchdog(unittest.TestCase):
    def test_deliver_keeps_recent_and_survives_without_tray(self):
        before = len(A._recent)
        A.deliver("test", "T", "текст")
        self.assertEqual(A._recent[-1]["text"], "текст")
        self.assertLessEqual(len(A._recent), max(before + 1, 20))

    def test_watchdog_stays_alive_while_tray_on(self):
        # Вкладку закрыли давно, но значок жив - сервер не должен выходить
        import server
        saved = (A.tray_on, server.time.sleep, server.last_seen[0],
                 server.started_at[0], server.bye_at[0], server.heal_proxy)
        calls = [0]
        stop = threading.Event()

        class Srv:
            def shutdown(self):
                stop.set()

        def fake_sleep(sec):
            calls[0] += 1
            if calls[0] > 30:
                raise SystemExit
        try:
            A.tray_on = lambda: True
            server.time.sleep = fake_sleep
            server.last_seen[0] = time.time() - 9999
            server.started_at[0] = time.time() - 9999
            server.bye_at[0] = time.time() - 9999
            server.heal_proxy = lambda *a, **k: False
            with self.assertRaises(SystemExit):
                server.watchdog(Srv())
            self.assertFalse(stop.is_set(), "сервер вышел при живом значке")
        finally:
            (A.tray_on, server.time.sleep, server.last_seen[0],
             server.started_at[0], server.bye_at[0], server.heal_proxy) = saved

    def test_watchdog_exits_without_tray(self):
        import server
        saved = (A.tray_on, server.time.sleep, server.last_seen[0],
                 server.started_at[0], server.bye_at[0], server.heal_proxy)
        stop = threading.Event()

        class Srv:
            def shutdown(self):
                stop.set()
        try:
            A.tray_on = lambda: False
            server.time.sleep = lambda s: None
            server.last_seen[0] = time.time() - 9999
            server.started_at[0] = time.time() - 9999
            server.bye_at[0] = 0.0
            server.heal_proxy = lambda *a, **k: False
            server.watchdog(Srv())
            stop.wait(2)
            self.assertTrue(stop.is_set(), "без значка старое поведение: выходим")
        finally:
            (A.tray_on, server.time.sleep, server.last_seen[0],
             server.started_at[0], server.bye_at[0], server.heal_proxy) = saved


# ---------- мастер первого запуска ----------

class WizardEnvFake:
    def __init__(self, sub_ok=True, apply_ok=True, core=True, yt=(True, 321, "ответ 200")):
        self.sub_ok, self.apply_ok, self.core, self.yt = sub_ok, apply_ok, core, yt
        self.probed = []

    def refresh_sub(self, sub):
        if not self.sub_ok:
            return False, "сервер подписки не ответил"
        sub["servers"] = [{"name": "S1"}]
        sub["title"] = "Тест"
        return True, "серверов: 1"

    def apply(self):
        return (True, "ядро перезапущено") if self.apply_ok else (False, "конфиг не прошёл проверку")

    def core_up(self, seconds=10.0):
        return self.core

    def youtube(self, port):
        self.probed.append(port)
        return self.yt


class Wizard(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_needed_only_on_clean_machine(self):
        self.assertTrue(A.wizard_needed())
        with storage.edit() as d:
            A.new_profile(d, "X")
        self.assertFalse(A.wizard_needed())

    def test_needed_false_when_only_subscription_exists(self):
        with storage.edit() as d:
            d["subscriptions"] = [{"id": "s1", "url": "https://x.example/s", "servers": []}]
        self.assertFalse(A.wizard_needed())

    def test_split_input(self):
        urls, links, other = A.split_input(
            "https://sub.example/a\n" + S.VLESS_REALITY + "\nмусор\n\n" + S.TROJAN)
        self.assertEqual(urls, ["https://sub.example/a"])
        self.assertEqual(len(links), 2)
        self.assertEqual(other, 1)

    def test_empty_input_asks_for_link(self):
        r = A.wizard_run("   ", WizardEnvFake())
        self.assertFalse(r["ok"])
        self.assertIn("ссылку", r["message"])

    def test_vless_link_end_to_end(self):
        env = WizardEnvFake()
        r = A.wizard_run(S.VLESS_REALITY, env)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["message"], "Готово, YouTube открывается")
        data = storage.load()
        self.assertEqual(len(data["profiles"]), 1)
        p = data["profiles"][0]
        self.assertTrue(storage.profile_domains(p), "без доменов в конфиг не попадёт ничего")
        self.assertTrue(any("youtube" in d for d in storage.profile_domains(p)))
        self.assertEqual(env.probed, [p["port"]])

    def test_subscription_creates_profile_bound_to_it(self):
        r = A.wizard_run("https://sub.example/token", WizardEnvFake())
        self.assertTrue(r["ok"], r)
        data = storage.load()
        self.assertEqual(len(data["subscriptions"]), 1)
        self.assertEqual(data["profiles"][0]["sub_id"], data["subscriptions"][0]["id"])

    def test_bad_subscription_reports_reason(self):
        r = A.wizard_run("https://sub.example/token", WizardEnvFake(sub_ok=False))
        self.assertFalse(r["ok"])
        self.assertEqual(storage.load()["profiles"], [])
        self.assertIn("не ответил", r["steps"][0]["text"])

    def test_unsupported_link_reported_without_echoing_it(self):
        r = A.wizard_run(S.TUIC, WizardEnvFake())
        # tuic не наш: split_input его не берёт вовсе
        self.assertFalse(r["ok"])

    def test_garbage_vless_not_echoed(self):
        secret = "vless://%s@:::bad" % S.UUID
        r = A.wizard_run(secret, WizardEnvFake())
        self.assertFalse(r["ok"])
        self.assertNotIn(S.UUID, repr(r))

    def test_youtube_failure_is_failure(self):
        r = A.wizard_run(S.VLESS_REALITY, WizardEnvFake(yt=(False, 0, "тайм-аут")))
        self.assertFalse(r["ok"])
        self.assertIn("не открылся", r["message"])
        self.assertIn("тайм-аут", r["message"])

    def test_core_failure_stops_before_probe(self):
        env = WizardEnvFake(apply_ok=False)
        r = A.wizard_run(S.VLESS_REALITY, env)
        self.assertFalse(r["ok"])
        self.assertEqual(env.probed, [], "проверять YouTube при мёртвом ядре незачем")

    def test_port_not_taken_is_failure(self):
        env = WizardEnvFake(core=False)
        r = A.wizard_run(S.VLESS_REALITY, env)
        self.assertFalse(r["ok"])
        self.assertEqual(env.probed, [])

    def test_no_secrets_in_result(self):
        r = A.wizard_run(S.VLESS_REALITY, WizardEnvFake())
        text = repr(r)
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)

    def test_second_run_while_busy_refused(self):
        A._wizard_lock.acquire()
        try:
            r = A.wizard_run(S.VLESS_REALITY, WizardEnvFake())
            self.assertFalse(r["ok"])
            self.assertIn("уже идёт", r["message"])
        finally:
            A._wizard_lock.release()


class WizardYoutubeProbe(unittest.TestCase):
    """Настоящий WizardEnv.youtube с подменённой сетью."""

    def run_probe(self, fake):
        saved = (A.http_get, A.time.sleep)
        A.http_get, A.time.sleep = fake, lambda s: None
        try:
            return A.WizardEnv().youtube(10801)
        finally:
            A.http_get, A.time.sleep = saved

    def test_ok_on_200_and_redirect(self):
        for code in (200, 302):
            ok, ms, _ = self.run_probe(lambda *a: (code, b"", 40))
            self.assertTrue(ok, code)

    def test_error_codes_are_failure(self):
        for code in (403, 451, 502):
            ok, _, note = self.run_probe(lambda *a, c=code: (c, b"", 40))
            self.assertFalse(ok, code)
            self.assertIn(str(code), note)

    def test_network_error_is_failure_after_retries(self):
        tries = []

        def boom(*a):
            tries.append(1)
            raise OSError("тайм-аут")
        ok, _, note = self.run_probe(boom)
        self.assertFalse(ok)
        self.assertEqual(len(tries), 3)
        self.assertIn("тайм-аут", note)


class Routes(unittest.TestCase):
    def test_routes_declared_and_answer(self):
        S.reset_store()
        code, body = A.get("/api/wizard")
        self.assertEqual((code, body["needed"]), (200, True))
        code, body = A.get("/api/system/status")
        self.assertEqual(code, 200)
        self.assertIn("core", body)
        self.assertIn("notifications", body)
        self.assertEqual(A.get("/api/nope")[0], 404)
        self.assertEqual(A.post("/api/nope", {})[0], 404)

    def test_quit_calls_back(self):
        hit = threading.Event()
        A._quit[0] = hit.set
        code, _ = A.post("/api/system/quit", {})
        self.assertEqual(code, 200)
        self.assertTrue(hit.wait(3))
        A._quit[0] = None
        self.assertEqual(A.post("/api/system/quit", {})[0], 400)


class ShortcutApi(unittest.TestCase):
    """Ярлык в «Пуске»: состояние и создание, без настоящего PowerShell."""

    def setUp(self):
        self.saved = (install.shortcut_target_now, install.shortcut_target,
                      install.make_shortcut)
        install.shortcut_target = lambda: r"C:\Apps\ZapretPlusPlus-1.3.3-full.exe"

    def tearDown(self):
        (install.shortcut_target_now, install.shortcut_target,
         install.make_shortcut) = self.saved

    def test_no_shortcut(self):
        install.shortcut_target_now = lambda: ""
        code, r = A.post("/api/system/shortcut", {"do": "status"})
        self.assertEqual(code, 200)
        self.assertFalse(r["exists"])

    def test_shortcut_points_here(self):
        install.shortcut_target_now = lambda: r"c:\apps\ZAPRETPLUSPLUS-1.3.3-full.exe"
        r = A.post("/api/system/shortcut", {"do": "status"})[1]
        self.assertTrue(r["exists"] and r["same"])

    def test_shortcut_points_elsewhere(self):
        install.shortcut_target_now = lambda: r"C:\Old\ZapretPlusPlus-1.2.6-full.exe"
        r = A.post("/api/system/shortcut", {"do": "status"})[1]
        self.assertTrue(r["exists"])
        self.assertFalse(r["same"], "ярлык на старый файл надо уметь перенаправить")

    def test_create_needs_frozen_exe(self):
        # Из исходников ярлык не создаём: он вёл бы на .vbs внутри репозитория
        import sys
        called = []
        install.make_shortcut = lambda: called.append(1) or "Ярлык в меню «Пуск» создан"
        was = getattr(sys, "frozen", None)
        try:
            sys.frozen = True
            code, r = A.post("/api/system/shortcut", {"do": "create"})
            self.assertEqual((code, called), (200, [1]))
            install.make_shortcut = lambda: "Ярлык не создан: нечего запускать"
            code, r = A.post("/api/system/shortcut", {"do": "create"})
            self.assertEqual(code, 400)
        finally:
            if was is None:
                del sys.frozen
            else:
                sys.frozen = was
        code, r = A.post("/api/system/shortcut", {"do": "create"})
        self.assertEqual(code, 400)

    def test_unknown_action(self):
        self.assertEqual(A.post("/api/system/shortcut", {"do": "x"})[0], 400)

    def test_window_has_button_and_visible_update_status(self):
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "static")
        html = open(os.path.join(base, "index.html"), encoding="utf-8").read()
        js = open(os.path.join(base, "app.js"), encoding="utf-8").read()
        self.assertIn('id="btn-shortcut"', html)
        self.assertIn("/api/system/shortcut", js)
        # Результат обновления прокручивает страницу к сообщению, иначе его не видно
        self.assertIn("function updateSay", js)
        self.assertNotIn('say(r.message + "…")', js)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Проверка всех серверов (задержка) и замер скорости выбранного."""

import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support as S
import servers_api as A
import subs
from test_servers_pin import link
from test_xrayconf import base, profile, sub


def pool_data(links=None, **extra):
    links = links or [link("203.0.113.10", "Alpha"), link("203.0.113.11", "Beta"),
                      link("203.0.113.12", "Gamma")]
    return base([profile("p1", 10820, sub_id="s1")], [sub("s1", links)], **extra)


class Check(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        A._checks.clear()
        A._log = lambda text: None

    def fake(self, table):
        return lambda host, port, timeout=0: table.get(host)

    def test_sorted_fast_first_dead_last(self):
        data = pool_data()
        code, out = A.run_check(data, {"profile": "p1"}, connect=self.fake(
            {"203.0.113.10": 300, "203.0.113.11": None, "203.0.113.12": 40}))
        self.assertEqual(code, 200, out)
        rows = out["check"]["rows"]
        self.assertEqual([r["name"] for r in rows], ["Gamma", "Alpha", "Beta"])
        self.assertEqual([r["ok"] for r in rows], [True, True, False])
        self.assertIn("недоступных: 1", out["message"])

    def test_hysteria2_is_not_called_dead(self):
        data = pool_data([link("203.0.113.10", "Alpha"), S.HYSTERIA2])
        rows = A.check_pool(subs.servers_for(data, data["profiles"][0]),
                            connect=self.fake({"203.0.113.10": 5}))
        h = [r for r in rows if r["protocol"] == "hysteria2"][0]
        self.assertIsNone(h["ok"])
        self.assertIn("UDP", h["note"])
        self.assertEqual(rows[-1], h)       # неизвестные после живых

    def test_result_cached_for_state_without_network(self):
        data = pool_data()
        A.run_check(data, {"sub": "s1"}, connect=self.fake({"203.0.113.10": 7}))
        ext = A.state_extra(data)
        self.assertIn("sub:s1", ext["checks"])
        self.assertEqual(ext["pools"]["p1"][0]["fp"], "203.0.113.10:443")

    def test_unknown_profile_and_empty(self):
        self.assertEqual(A.run_check(pool_data(), {"profile": "zz"})[0], 404)
        self.assertEqual(A.run_check(pool_data(), {"sub": "zz"})[0], 404)
        empty = pool_data([link("203.0.113.10", "A")])
        empty["subscriptions"][0]["servers"] = []
        self.assertEqual(A.run_check(empty, {"sub": "s1"})[0], 400)

    def test_real_tcp_delay_against_local_listener(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        try:
            self.assertIsNotNone(A.tcp_delay("127.0.0.1", port, 2))
        finally:
            srv.close()
        self.assertIsNone(A.tcp_delay("127.0.0.1", port, 0.5))   # порт закрыт
        self.assertIsNone(A.tcp_delay("127.0.0.1", "не порт", 0.5))

    def test_no_secrets_in_result(self):
        data = pool_data()
        _, out = A.run_check(data, {"profile": "p1"}, connect=self.fake({}))
        text = repr(out) + repr(A.state_extra(data))
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)


class Body(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/fail"):
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = b"x" * 400000
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def _pump(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    for x in (a, b):
        try:
            x.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        x.close()


def fake_socks(stop):
    """Минимальный SOCKS5: соединяет с тем адресом, который попросили."""
    lsn = socket.socket()
    lsn.bind(("127.0.0.1", 0))
    lsn.listen(5)

    def serve():
        while not stop.is_set():
            try:
                c, _ = lsn.accept()
            except OSError:
                return
            try:
                c.recv(3)
                c.sendall(b"\x05\x00")
                c.recv(4)
                n = c.recv(1)[0]
                host = c.recv(n).decode()
                port = int.from_bytes(c.recv(2), "big")
                up = socket.create_connection((host, port), timeout=3)
                c.sendall(b"\x05\x00\x00\x01" + b"\x00" * 6)
                threading.Thread(target=_pump, args=(c, up), daemon=True).start()
                threading.Thread(target=_pump, args=(up, c), daemon=True).start()
            except Exception:
                c.close()
    threading.Thread(target=serve, daemon=True).start()
    return lsn


class FakeProc(object):
    def __init__(self, log=None):
        self.log = log if log is not None else []

    def terminate(self):
        self.log.append("terminate")

    def wait(self, timeout=None):
        pass


class Speed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Body)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.stop = threading.Event()
        cls.socks = fake_socks(cls.stop)
        cls.url = "http://127.0.0.1:%d/" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.stop.set()
        cls.socks.close()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        S.reset_store()
        A._checks.clear()
        self.orig_wait = A._wait_port

    def tearDown(self):
        A._wait_port = self.orig_wait

    def test_download_speed_through_socks(self):
        r = A.download_speed(self.socks.getsockname()[1], self.url, seconds=3)
        self.assertEqual(r["bytes"], 400000)
        self.assertGreater(r["mbps"], 0)
        self.assertIn("ttfb_ms", r)

    def test_http_error_is_reported(self):
        with self.assertRaises(OSError) as cm:
            A.download_speed(self.socks.getsockname()[1], self.url + "fail", seconds=1)
        self.assertIn("503", str(cm.exception))

    def test_speed_math_uses_fake_clock(self):
        ticks = iter([0.0, 0.5, 0.5, 2.5, 2.5, 2.5, 2.5, 2.5])
        r = A.download_speed(self.socks.getsockname()[1], self.url, seconds=100,
                             clock=lambda: next(ticks, 2.5))
        # 400000 байт за 2 с = 1.6 Мбит/с
        self.assertEqual(r["mbps"], 1.6)

    def test_measure_server_spawns_and_always_cleans_up(self):
        started, log = [], []

        def spawn(path):
            started.append(path)
            return FakeProc(log)

        A._wait_port = lambda port, seconds=6: True
        code, out = A.run_speed(
            pool_data(), {"profile": "p1", "server": "Beta"}, spawn=spawn,
            download=lambda port: {"mbps": 12.3, "bytes": 1, "seconds": 2.0, "ttfb_ms": 80})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["speed"]["mbps"], 12.3)
        self.assertIn("12.3 Мбит/с", out["message"])
        self.assertEqual((len(started), log), (1, ["terminate"]))
        self.assertFalse(os.path.exists(started[0]), "временный конфиг остался на диске")
        self.assertEqual(out["fp"], "203.0.113.11:443")

    def test_cleanup_even_if_download_fails(self):
        log = []
        A._wait_port = lambda port, seconds=6: True

        def boom(port):
            raise OSError("обрыв")

        code, out = A.run_speed(pool_data(), {"profile": "p1", "server": "Alpha"},
                                spawn=lambda p: FakeProc(log), download=boom)
        self.assertEqual(code, 400)
        self.assertEqual(log, ["terminate"])

    def test_core_failed_to_start(self):
        A._wait_port = lambda port, seconds=6: False
        code, out = A.run_speed(pool_data(), {"profile": "p1", "server": "Alpha"},
                                spawn=lambda p: FakeProc())
        self.assertEqual(code, 400)
        self.assertIn("не поднялось", out["error"])

    def test_unknown_server_and_busy(self):
        self.assertEqual(A.run_speed(pool_data(), {"profile": "p1", "server": "Нет"})[0], 404)
        A._speed_lock.acquire()
        try:
            self.assertEqual(A.run_speed(pool_data(), {"profile": "p1", "server": "Alpha"})[0], 409)
        finally:
            A._speed_lock.release()

    def test_speed_config_has_one_server(self):
        data = pool_data()
        srv = subs.servers_for(data, data["profiles"][0])[0]
        cfg = A.speed_config(srv, 12345)
        self.assertEqual(len(cfg["outbounds"]), 1)
        self.assertEqual(cfg["inbounds"][0]["listen"], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()

"""Отказ реального VLESS. Вся сеть теста находится на loopback."""
import http.client
import json
import os
import socket
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import support as S
import xrayconf
from test_servers_pin import pinned


@unittest.skipIf(os.environ.get("ZPP_TEST_FAST"), "--fast")
@unittest.skipUnless(os.path.isfile(S.REAL_XRAY), "нет xray.exe")
class PinnedConnection(unittest.TestCase):
    def start_core(self, config, port):
        path = Path(S.TMP, "loopback-%d.json" % port)
        path.write_text(json.dumps(config), encoding="utf-8")
        proc = subprocess.Popen([S.REAL_XRAY, "run", "-config", str(path)], cwd=S.TMP,
                                env=dict(os.environ, XRAY_LOCATION_ASSET=S.REAL_XRAY_DIR),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        def stop():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(5)
        self.addCleanup(stop)
        for _ in range(100):
            if proc.poll() is not None:
                self.fail("Тестовое ядро завершилось при запуске")
            try:
                with socket.create_connection(("127.0.0.1", port), .2):
                    return stop
            except OSError:
                time.sleep(.03)
        self.fail("Тестовое ядро не открыло порт")

    def test_dead_pin_never_reaches_accessible_origin(self):
        hits = []
        class Origin(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"origin")
            def log_message(self, *args):
                pass
        origin = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
        self.addCleanup(origin.server_close)
        self.addCleanup(origin.shutdown)
        threading.Thread(target=origin.serve_forever, daemon=True).start()

        # Держим все порты одновременно при выборе, чтобы они были различны.
        sockets = [socket.socket() for _ in range(7)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        a, b, http_port, socks, group, profile, metrics = [s.getsockname()[1] for s in sockets]
        for sock in sockets:
            sock.close()
        for port in (a, b):
            stop = self.start_core({
                "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "vless",
                              "settings": {"decryption": "none", "clients": [{"id": S.UUID}]}}],
                "outbounds": [{"protocol": "freedom",
                               "settings": {"firewall": [{"action": "allow",
                                                          "ip": ["127.0.0.0/8", "::1/128"]}]}}]}, port)
        links = ["vless://%s@127.0.0.1:%d?encryption=none#%s" % (S.UUID, port, name)
                 for port, name in ((a, "spare"), (b, "pin"))]
        data = pinned(links, "pin", "127.0.0.1:%d" % b)
        data.update(http_port=http_port, socks_port=socks, metrics_port=metrics)
        data["profiles"][0]["port"] = profile
        data["profiles"][0]["groups"][0].update(domains=["localhost"], pin_http_port=group)
        config = xrayconf.build(data)
        config["observatory"]["probeUrl"] = "http://127.0.0.1:%d/health" % origin.server_port
        self.start_core(config, http_port)

        def request(port, host, path):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("GET", "http://%s:%d/%s" % (host, origin.server_port, path))
                response = conn.getresponse()
                return response.status == 200 and response.read() == b"origin"
            except (OSError, http.client.HTTPException):
                return False
            finally:
                conn.close()

        self.assertTrue(request(http_port, "localhost", "pinned-up"))
        self.assertTrue(request(group, "127.0.0.1", "group-up"))
        stop()  # гасим только выбранный сервер, запасной остаётся доступен
        self.assertFalse(request(http_port, "localhost", "domain-leak"))
        self.assertFalse(request(group, "127.0.0.1", "app-leak"))
        self.assertTrue(request(http_port, "127.0.0.1", "normal-direct"))
        self.assertNotIn("/domain-leak", hits)
        self.assertNotIn("/app-leak", hits)

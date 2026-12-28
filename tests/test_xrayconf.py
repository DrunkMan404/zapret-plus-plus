# -*- coding: utf-8 -*-
"""Сборка config.json (xrayconf.build) и, если есть ядро, xray -test."""

import io
import json
import os
import subprocess
import unittest

import support as S
import storage
import vless
import xrayconf


def profile(pid, port, link=None, domains=("example.org",), sub_id="", groups=None):
    p = vless.parse(link) if link else {"link": ""}
    p.update({"id": pid, "port": port, "enabled": True, "sub_id": sub_id})
    p["groups"] = groups if groups is not None else [
        {"id": "g1", "name": "Г", "color": "#fff", "domains": list(domains)}]
    return p


def base(profiles, subscriptions=(), **extra):
    data = dict(storage.DEFAULTS)
    data["profiles"] = list(profiles)
    data["subscriptions"] = list(subscriptions)
    data.update(extra)
    return data


def sub(sid, links):
    return {"id": sid, "url": "https://sub.example.com", "servers": [vless.parse(l) for l in links]}


class Build(unittest.TestCase):
    def test_direct_first_and_catch_all_last(self):
        cfg = xrayconf.build(base([profile("p1", 10820, S.VLESS_REALITY)]))
        self.assertEqual(cfg["outbounds"][0], {"tag": "direct", "protocol": "freedom"})
        last = cfg["routing"]["rules"][-1]
        self.assertEqual(last["outboundTag"], "direct")
        self.assertEqual(last["network"], "tcp,udp")
        self.assertEqual(cfg["log"]["access"], "none")

    def test_domains_and_geo(self):
        p = profile("p1", 10820, S.VLESS_REALITY,
                    domains=["youtube.com", "geosite:telegram", "geoip:telegram"])
        rules = xrayconf.build(base([p]))["routing"]["rules"]
        dom = [r for r in rules if "domain" in r][0]
        self.assertEqual(dom["domain"], ["domain:youtube.com", "geosite:telegram"])
        self.assertEqual(dom["outboundTag"], "p1")
        ip = [r for r in rules if r.get("ip") == ["geoip:telegram"]][0]
        self.assertEqual(ip["outboundTag"], "p1")

    def test_empty_and_disabled_profiles_take_nothing(self):
        empty = profile("p1", 10820, S.VLESS_REALITY, domains=[])
        off = profile("p2", 10821, S.VLESS_WS)
        off["enabled"] = False
        cfg = xrayconf.build(base([empty, off]))
        ports = [i["port"] for i in cfg["inbounds"]]
        self.assertEqual(ports, [10818, 10819])
        self.assertEqual([o["tag"] for o in cfg["outbounds"]], ["direct", "block"])

    def test_subscription_balancer_and_pin(self):
        s = sub("s1", [S.VLESS_REALITY, S.VLESS_XHTTP, S.TROJAN])
        pinned_name = s["servers"][1]["name"]
        groups = [
            {"id": "g1", "name": "Банк", "color": "#000", "domains": ["bank.example"],
             "pin": pinned_name},
            {"id": "g2", "name": "Всё", "color": "#111", "domains": ["video.example"]},
        ]
        p = profile("p1", 10820, sub_id="s1", groups=groups)
        cfg = xrayconf.build(base([p], [s]))
        tags = [o["tag"] for o in cfg["outbounds"]]
        self.assertEqual(tags, ["direct", "p1-srv-0", "p1-srv-1", "p1-srv-2", "block"])
        self.assertEqual(cfg["routing"]["balancers"],
                         [{"tag": "p1", "selector": ["p1-srv-"],
                           "strategy": {"type": "leastPing"}}])
        self.assertEqual(cfg["observatory"]["subjectSelector"], ["p1-srv-"])
        dom = [r for r in cfg["routing"]["rules"] if "domain" in r]
        # закреплённая группа раньше общей и прямо в свой сервер
        self.assertEqual(dom[0], {"type": "field", "domain": ["domain:bank.example"],
                                  "outboundTag": "p1-srv-1"})
        self.assertEqual(dom[1]["balancerTag"], "p1")

    def test_metrics_listener_and_stats(self):
        # Служебный вход для observatory и счётчиков трафика: только на 127.0.0.1.
        # Группа 5: счётчики нужны и профилю с одной ссылкой, observatory - только пулу.
        s = sub("s1", [S.VLESS_REALITY, S.VLESS_WS])
        cfg = xrayconf.build(base([profile("p1", 10820, sub_id="s1")], [s]))
        self.assertEqual(cfg["metrics"], {"tag": "metrics", "listen": "127.0.0.1:10816"})
        self.assertIn("observatory", cfg)
        single = xrayconf.build(base([profile("p1", 10820, S.VLESS_REALITY)]))
        self.assertEqual(single["metrics"]["listen"], "127.0.0.1:10816")
        self.assertEqual(single["stats"], {})
        self.assertTrue(single["policy"]["system"]["statsOutboundDownlink"])
        self.assertNotIn("observatory", single)
        empty = xrayconf.build(base([]))
        self.assertNotIn("metrics", empty)

    def test_metrics_port_is_reserved_and_configurable(self):
        data = base([profile("p1", 10816, S.VLESS_REALITY)])
        self.assertIn(10816, storage.busy_ports(data))
        s = sub("s1", [S.VLESS_REALITY, S.VLESS_WS])
        data = base([profile("p1", 10820, sub_id="s1")], [s], metrics_port=10999)
        self.assertEqual(xrayconf.build(data)["metrics"]["listen"], "127.0.0.1:10999")

    def test_pin_to_vanished_server_blocks(self):
        s = sub("s1", [S.VLESS_REALITY, S.VLESS_WS])
        groups = [{"id": "g1", "name": "Б", "color": "#0", "domains": ["a.example"],
                   "pin": "Сервер, которого нет"}]
        cfg = xrayconf.build(base([profile("p1", 10820, sub_id="s1", groups=groups)], [s]))
        dom = [r for r in cfg["routing"]["rules"] if "domain" in r]
        self.assertEqual(dom[0]["outboundTag"], "block")

    def test_calls_inbound(self):
        p = profile("p1", 10820, S.VLESS_REALITY, domains=["facetime.apple.com"])
        cfg = xrayconf.build(base([p], calls_tunnel=True))
        self.assertIn(10817, [i["port"] for i in cfg["inbounds"]])
        rule = [r for r in cfg["routing"]["rules"] if r.get("inboundTag") == ["calls-in"]][0]
        self.assertEqual(rule["outboundTag"], "p1")


@unittest.skipIf(os.environ.get("ZPP_TEST_FAST"), "--fast")
@unittest.skipUnless(os.path.isfile(S.REAL_XRAY), "нет xray.exe в %s" % S.REAL_XRAY_DIR)
class XrayAcceptsConfig(unittest.TestCase):
    """Настоящее ядро принимает конфиг со всеми видами серверов.

    Пишется только временный файл во временной папке; ядро и базы берутся
    из установленного приложения на чтение.
    """

    def test_xray_test(self):
        links = [S.VLESS_REALITY, S.VLESS_XHTTP, S.VLESS_SPLITHTTP, S.VLESS_HTTPUPGRADE,
                 S.VLESS_WS, S.VLESS_GRPC, S.TROJAN, S.SS_SIP002, S.SS_OLD]
        s = sub("s1", links)
        data = base([profile("p1", 10820, sub_id="s1"),
                     profile("p2", 10821, S.VLESS_XHTTP, domains=["b.example"])], [s])
        cfg = xrayconf.build(data)
        path = os.path.join(S.TMP, "xray-test-config.json")
        with io.open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        env = dict(os.environ, XRAY_LOCATION_ASSET=S.REAL_XRAY_DIR)
        r = subprocess.run([S.REAL_XRAY, "-test", "-format", "json", "-config", path],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "") + (r.stderr or "")
        self.assertIn("Configuration OK", out, out[-1500:])


if __name__ == "__main__":
    unittest.main()

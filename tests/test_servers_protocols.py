# -*- coding: utf-8 -*-
"""vmess и hysteria2: разбор ссылок, outbound, честный счётчик «пропущено»."""

import base64
import io
import json
import os
import subprocess
import unittest

import support as S
import subs
import vless
import xrayconf
from test_xrayconf import base, profile, sub


def vmess_json(**kw):
    j = {"v": "2", "ps": "VM ws", "add": "203.0.113.40", "port": "443", "id": S.UUID,
         "aid": "0", "scy": "auto", "net": "ws", "type": "none", "host": "w.example.com",
         "path": "/vm", "tls": "tls", "sni": "w.example.com", "alpn": "h2,http/1.1",
         "fp": "chrome"}
    j.update(kw)
    return "vmess://" + base64.b64encode(json.dumps(j).encode()).decode()


VMESS_WS = vmess_json()
HY2_FULL = ("hysteria2://pw%3Aword@203.0.113.41:8443?sni=h.example.com&obfs=salamander"
            "&obfs-password=obfspw&pinSHA256=" + ":".join(["AB"] * 32) + "#HY%202")


class Vmess(unittest.TestCase):
    def test_json_form(self):
        p = vless.parse(VMESS_WS)
        self.assertEqual((p["protocol"], p["host"], p["server_port"], p["network"],
                          p["security"], p["name"]),
                         ("vmess", "203.0.113.40", 443, "ws", "tls", "VM ws"))
        out = vless.to_outbound(p, "t")
        self.assertEqual(out["protocol"], "vmess")
        s = out["settings"]
        self.assertEqual((s["address"], s["port"], s["id"], s["security"]),
                         ("203.0.113.40", 443, S.UUID, "auto"))
        st = out["streamSettings"]
        self.assertEqual(st["security"], "tls")
        self.assertEqual(st["wsSettings"], {"path": "/vm", "headers": {"Host": "w.example.com"}})
        self.assertEqual(st["tlsSettings"]["serverName"], "w.example.com")

    def test_minimal_json_and_grpc(self):
        p = vless.parse(S.VMESS)
        self.assertEqual((p["network"], p["security"]), ("tcp", "none"))
        g = vless.parse(vmess_json(net="grpc", path="svc", type="multi"))
        st = vless.to_outbound(g, "t")["streamSettings"]
        self.assertEqual(st["grpcSettings"], {"serviceName": "svc", "multiMode": True})

    def test_uri_form(self):
        link = ("vmess://%s@203.0.113.44:443?type=ws&security=tls&sni=u.example.com"
                "&path=%%2Fu&host=u.example.com#URI" % S.UUID)
        p = vless.parse(link)
        self.assertEqual((p["protocol"], p["name"], p["network"]), ("vmess", "URI", "ws"))

    def test_unsupported_kinds_are_bad_not_silent(self):
        for bad in (vmess_json(net="kcp"), vmess_json(net="tcp", type="http"),
                    vmess_json(add=""), vmess_json(port="99999"),
                    "vmess://не-base64!!"):
            with self.assertRaises(vless.BadLink, msg=bad[:30]):
                vless.parse(bad)

    def test_secrets_hidden(self):
        shown = json.dumps(vless.public(vless.parse(VMESS_WS)))
        self.assertNotIn(S.UUID, shown)


class Hysteria2(unittest.TestCase):
    def test_full_link(self):
        p = vless.parse(HY2_FULL)
        self.assertEqual((p["protocol"], p["password"], p["server_port"], p["name"]),
                         ("hysteria2", "pw:word", 8443, "HY 2"))
        out = vless.to_outbound(p, "t")
        self.assertEqual(out["protocol"], "hysteria")
        st = out["streamSettings"]
        self.assertEqual(st["hysteriaSettings"], {"version": 2, "auth": "pw:word"})
        self.assertEqual(st["tlsSettings"]["pinnedPeerCertSha256"], "ab" * 32)
        self.assertEqual(st["finalmask"]["udp"][0]["settings"]["password"], "obfspw")

    def test_hy2_alias_and_defaults(self):
        p = vless.parse("hy2://pw@203.0.113.41#X")
        self.assertEqual((p["protocol"], p["server_port"], p["sni"], p["alpn"]),
                         ("hysteria2", 443, "203.0.113.41", "h3"))

    def test_insecure_without_pin_is_rejected_not_faked(self):
        with self.assertRaises(vless.BadLink) as cm:
            vless.parse("hysteria2://pw@203.0.113.41:443?insecure=1")
        self.assertIn("insecure", str(cm.exception))

    def test_malformed_pin_rejected(self):
        # кривой отпечаток ядро отвергло бы вместе со всем конфигом
        with self.assertRaises(vless.BadLink):
            vless.parse("hysteria2://pw@203.0.113.41:443?pinSHA256=AA:BB")

    def test_unknown_obfs_rejected(self):
        with self.assertRaises(vless.BadLink):
            vless.parse("hysteria2://pw@203.0.113.41:443?obfs=other&obfs-password=x")

    def test_secrets_hidden(self):
        shown = json.dumps(vless.public(vless.parse(HY2_FULL)))
        for secret in ("pw:word", "obfspw"):
            self.assertNotIn(secret, shown)
        self.assertIn("obfs_password", vless.SECRET_FIELDS)


class SkippedCounter(unittest.TestCase):
    BODY = "\n".join([S.VLESS_REALITY, VMESS_WS, S.HYSTERIA2, S.TUIC, S.TUIC, S.WIREGUARD,
                      vmess_json(net="kcp"), "hysteria2://pw@203.0.113.41:443?insecure=1",
                      "https://t.me/x"])

    def test_counts_unknown_schemes_by_name(self):
        links, skipped = subs.split_body(self.BODY)
        self.assertEqual(skipped, {"tuic": 2, "wireguard": 1})
        self.assertEqual(len(links), 5)

    def test_bad_links_counted_by_scheme(self):
        links, _ = subs.split_body(self.BODY)
        servers, bad, bad_by = subs.servers_report(links)
        self.assertEqual((len(servers), bad, bad_by), (3, 2, {"hysteria2": 1, "vmess": 1}))
        text = subs.skipped_text({"tuic": 2}, bad, bad_by)
        self.assertIn("tuic 2", text)
        self.assertIn("битых ссылок: 2 (hysteria2 1, vmess 1)", text)

    def test_refresh_message_names_everything(self):
        sub_ = {"id": "s1", "url": "u", "servers": []}
        orig = subs.fetch
        subs.fetch = lambda url: (True, {}, self.BODY)
        try:
            ok, msg = subs.refresh(sub_)
        finally:
            subs.fetch = orig
        self.assertTrue(ok)
        self.assertIn("серверов: 3", msg)
        self.assertIn("tuic 2", msg)
        self.assertIn("wireguard 1", msg)
        self.assertIn("vmess 1", msg)


@unittest.skipIf(os.environ.get("ZPP_TEST_FAST"), "--fast")
@unittest.skipUnless(os.path.isfile(S.REAL_XRAY), "нет xray.exe в %s" % S.REAL_XRAY_DIR)
class XrayAcceptsNewProtocols(unittest.TestCase):
    def test_xray_test_with_vmess_and_hysteria2(self):
        s = sub("s1", [S.VLESS_REALITY, VMESS_WS, S.VMESS, HY2_FULL, S.HYSTERIA2])
        cfg = xrayconf.build(base([profile("p1", 10820, sub_id="s1")], [s]))
        path = os.path.join(S.TMP, "xray-new-protocols.json")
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

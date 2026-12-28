# -*- coding: utf-8 -*-
"""Разбор ссылок серверов и тел подписок."""

import json
import unittest

import support as S
import subs
import vless


class VlessParse(unittest.TestCase):
    def test_reality_tcp(self):
        p = vless.parse(S.VLESS_REALITY)
        self.assertEqual(p["protocol"], "vless")
        self.assertEqual(p["uuid"], S.UUID)
        self.assertEqual(p["host"], "203.0.113.10")
        self.assertEqual(p["server_port"], 443)
        self.assertEqual(p["security"], "reality")
        self.assertEqual(p["public_key"], S.PBK)
        self.assertEqual(p["short_id"], "ab12")
        self.assertEqual(p["flow"], "xtls-rprx-vision")
        self.assertEqual(p["name"], "Test Reality")
        out = vless.to_outbound(p, "p1")
        self.assertEqual(out["protocol"], "vless")
        self.assertEqual(out["settings"], {"address": "203.0.113.10", "port": 443,
                                           "id": S.UUID, "encryption": "none",
                                           "flow": "xtls-rprx-vision"})
        rs = out["streamSettings"]["realitySettings"]
        self.assertEqual((rs["publicKey"], rs["shortId"], rs["serverName"]),
                         (S.PBK, "ab12", "www.example.com"))

    def test_xhttp_keeps_path_mode_host_extra(self):
        # Без path/mode/host ядро получало голый network: xhttp, и сервер
        # значился «Не отвечает»
        p = vless.parse(S.VLESS_XHTTP)
        st = vless.to_outbound(p, "p1")["streamSettings"]
        self.assertEqual(st["network"], "xhttp")
        xh = st["xhttpSettings"]
        self.assertEqual(xh["path"], "/xh")
        self.assertEqual(xh["mode"], "packet-up")
        self.assertEqual(xh["host"], "cdn.example.com")
        self.assertEqual(xh["extra"], {"xPaddingBytes": "100-1000"})
        self.assertEqual(st["security"], "reality")

    def test_splithttp_is_xhttp(self):
        st = vless.to_outbound(vless.parse(S.VLESS_SPLITHTTP), "p1")["streamSettings"]
        self.assertEqual(st["network"], "xhttp")
        self.assertEqual(st["xhttpSettings"]["path"], "/sh")

    def test_xhttp_bad_extra_is_dropped(self):
        p = vless.parse(S.VLESS_XHTTP.replace("extra=%7B", "extra=%7Bbroken"))
        xh = vless.to_outbound(p, "p1")["streamSettings"]["xhttpSettings"]
        self.assertNotIn("extra", xh)

    def test_httpupgrade(self):
        st = vless.to_outbound(vless.parse(S.VLESS_HTTPUPGRADE), "p1")["streamSettings"]
        self.assertEqual(st["network"], "httpupgrade")
        self.assertEqual(st["httpupgradeSettings"], {"path": "/up", "host": "hu.example.com"})
        self.assertEqual(st["tlsSettings"]["serverName"], "hu.example.com")

    def test_ws_and_grpc(self):
        st = vless.to_outbound(vless.parse(S.VLESS_WS), "p1")["streamSettings"]
        self.assertEqual(st["wsSettings"], {"path": "/ws?ed=2048",
                                            "headers": {"Host": "ws.example.com"}})
        st = vless.to_outbound(vless.parse(S.VLESS_GRPC), "p1")["streamSettings"]
        self.assertEqual(st["grpcSettings"], {"serviceName": "svc", "multiMode": True})

    def test_old_profile_without_protocol_is_vless(self):
        # Профили, сохранённые до trojan/ss, поля protocol не имеют
        p = vless.parse(S.VLESS_REALITY)
        del p["protocol"]
        self.assertEqual(vless.to_outbound(p, "x")["protocol"], "vless")

    def test_bad_links(self):
        for bad, why in (("vless://203.0.113.1:443", "UUID"),
                         ("https://example.com", "не понимает"),
                         ("просто текст", "начинаться"),
                         (S.TUIC, "tuic"),
                         ("vless://%s@203.0.113.1:99999" % S.UUID, "порт")):
            with self.assertRaises(vless.BadLink, msg=bad) as cm:
                vless.parse(bad)
            self.assertIn(why, str(cm.exception))

    def test_public_hides_secrets(self):
        for link in (S.VLESS_REALITY, S.TROJAN, S.SS_SIP002):
            shown = json.dumps(vless.public(vless.parse(link)))
            for secret in S.SECRETS:
                self.assertNotIn(secret, shown, "%s утёк из %s" % (secret, link[:10]))


class TrojanSs(unittest.TestCase):
    def test_trojan(self):
        p = vless.parse(S.TROJAN)
        self.assertEqual((p["protocol"], p["password"], p["security"], p["network"]),
                         ("trojan", "tr@pass", "tls", "ws"))
        out = vless.to_outbound(p, "t")
        self.assertEqual(out["protocol"], "trojan")
        self.assertEqual(out["settings"],
                         {"address": "203.0.113.20", "port": 443, "password": "tr@pass"})
        self.assertEqual(out["streamSettings"]["wsSettings"]["path"], "/tr")

    def test_trojan_defaults_to_tls(self):
        p = vless.parse("trojan://pw@203.0.113.21:443?sni=x.example.com#T")
        self.assertEqual(vless.to_outbound(p, "t")["streamSettings"]["security"], "tls")

    def test_ss_sip002(self):
        p = vless.parse(S.SS_SIP002)
        self.assertEqual((p["method"], p["password"], p["host"], p["server_port"], p["name"]),
                         ("chacha20-ietf-poly1305", "sspass", "203.0.113.30", 8388, "SS new"))
        out = vless.to_outbound(p, "s")
        self.assertEqual(out["protocol"], "shadowsocks")
        self.assertEqual(out["settings"]["method"], "chacha20-ietf-poly1305")

    def test_ss_old_format(self):
        p = vless.parse(S.SS_OLD)
        self.assertEqual((p["method"], p["password"], p["host"], p["server_port"]),
                         ("aes-256-gcm", "pw:with:colons", "203.0.113.31", 8388))

    def test_ss_plain_userinfo(self):
        p = vless.parse("ss://aes-128-gcm:p%40ss@203.0.113.32:8388#Plain")
        self.assertEqual((p["method"], p["password"]), ("aes-128-gcm", "p@ss"))

    def test_ss_garbage(self):
        with self.assertRaises(vless.BadLink):
            vless.parse("ss://@@@")


class SubscriptionBody(unittest.TestCase):
    MIXED = "\n".join([S.VLESS_REALITY, S.TROJAN, S.SS_SIP002, S.TUIC, S.TUIC,
                       S.WIREGUARD, "https://t.me/channel", "# комментарий", ""])

    def test_plain_and_base64_give_same(self):
        plain = subs.split_body(self.MIXED)
        b64 = subs.split_body(S.b64(self.MIXED))
        self.assertEqual(plain, b64)
        links, skipped = plain
        self.assertEqual(len(links), 3)
        self.assertEqual(skipped, {"tuic": 2, "wireguard": 1})

    def test_urlsafe_base64_without_padding(self):
        links, _ = subs.split_body(S._b64(S.VLESS_XHTTP + "\n" + S.VLESS_WS))
        self.assertEqual(len(links), 2)

    def test_skipped_are_named_in_message(self):
        _, skipped = subs.split_body(self.MIXED)
        text = subs.skipped_text(skipped, 1)
        self.assertIn("tuic 2", text)
        self.assertIn("wireguard 1", text)
        self.assertIn("битых ссылок: 1", text)
        self.assertEqual(subs.skipped_text({}, 0), "")

    def test_servers_from_dedup_and_bad(self):
        servers, bad = subs.servers_from([S.VLESS_REALITY, S.VLESS_REALITY,
                                          "vless://203.0.113.1:443", S.SS_OLD])
        self.assertEqual(len(servers), 2)
        self.assertEqual(bad, 1)

    def test_refresh_reports_skipped(self):
        sub = {"id": "s1", "url": "https://sub.example.com/x", "servers": []}
        orig = subs.fetch
        subs.fetch = lambda url: (True, {"profile-title": "base64:" + S.b64("Мой VPN")},
                                  S.b64(self.MIXED))
        try:
            ok, msg = subs.refresh(sub)
        finally:
            subs.fetch = orig
        self.assertTrue(ok)
        self.assertEqual(sub["title"], "Мой VPN")
        self.assertEqual(len(sub["servers"]), 3)
        self.assertIn("серверов: 3", msg)
        self.assertIn("tuic 2", msg)

    def test_refresh_only_unknown_explains(self):
        sub = {"id": "s1", "url": "u", "servers": [{"name": "old"}]}
        orig = subs.fetch
        subs.fetch = lambda url: (True, {}, S.TUIC + "\n" + S.WIREGUARD)
        try:
            ok, msg = subs.refresh(sub)
        finally:
            subs.fetch = orig
        self.assertFalse(ok)
        self.assertIn("tuic 1", msg)
        # старый список при неудаче на месте
        self.assertEqual(sub["servers"], [{"name": "old"}])

    def test_userinfo(self):
        info = subs._userinfo({"subscription-userinfo":
                               "upload=1073741824; download=1073741824; total=10737418240; expire=0"})
        self.assertEqual(info, {"used_gb": 2.0, "total_gb": 10.0})


if __name__ == "__main__":
    unittest.main()

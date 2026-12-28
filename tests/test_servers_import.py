# -*- coding: utf-8 -*-
"""Импорт из Happ и v2rayN: домены, серверы, подписки; секретов в журнале нет."""

import base64
import json
import unittest

import support as S
import servers_api as A
import servers_import as I
import storage
import subs
from test_servers_pin import link
from test_xrayconf import base, profile

HAPP = {"Name": "RU", "GlobalProxy": "false", "DomainStrategy": "IPIfNonMatch",
        "ProxySites": ["geosite:openai", "domain:example.com", "full:full.example.org",
                       "keyword:abc", "regexp:^x", "plain.example.net", "bad host"],
        "ProxyIp": ["geoip:telegram", "1.2.3.0/24"],
        "DirectSites": ["geosite:ru"], "BlockSites": ["ads.example"]}

V2RAYN_RULES = [
    {"outboundTag": "proxy", "domain": ["geosite:google", "domain:youtube.com"], "ip": ["geoip:us"]},
    {"outboundTag": "direct", "domain": ["geosite:cn"]},
    {"outboundTag": "block", "domain": ["geosite:category-ads"]},
]


def happ_link(obj):
    return "happ://routing/add/" + base64.b64encode(json.dumps(obj).encode()).decode()


class Parse(unittest.TestCase):
    def test_happ_link(self):
        p = I.parse_text(happ_link(HAPP))
        self.assertEqual(p.source, "happ")
        self.assertEqual(p.domains, ["geosite:openai", "example.com", "full.example.org",
                                     "plain.example.net", "geoip:telegram"])
        self.assertEqual(p.skipped, {"правила keyword:": 1, "правила regexp:": 1,
                                     "неверные домены": 1,
                                     "IP-диапазоны и прочее не доменное": 1})
        self.assertEqual(p.ignored_rules, 2)

    def test_happ_raw_json_and_onadd(self):
        self.assertEqual(I.parse_text(json.dumps(HAPP)).domains[:2],
                         ["geosite:openai", "example.com"])
        onadd = happ_link(HAPP).replace("/add/", "/onadd/")
        self.assertEqual(I.parse_text(onadd).source, "happ")

    def test_happ_encrypted_is_counted_not_guessed(self):
        p = I.parse_text("happ://crypt3/AAAA")
        self.assertEqual((p.domains, p.links), ([], []))
        self.assertEqual(sum(p.skipped.values()), 1)

    def test_v2rayn_rules_take_only_proxy(self):
        p = I.parse_text(json.dumps(V2RAYN_RULES))
        self.assertEqual(p.source, "v2rayn")
        self.assertEqual(p.domains, ["geosite:google", "youtube.com", "geoip:us"])
        self.assertEqual(p.ignored_rules, 2)

    def test_v2rayn_gui_config_subscriptions_and_routing(self):
        cfg = {"subItem": [{"id": "1", "remarks": "x", "url": "https://sub.example/a"},
                           {"url": ""}],
               "routing": {"rules": V2RAYN_RULES}}
        p = I.parse_text(json.dumps(cfg))
        self.assertEqual(p.sub_urls, ["https://sub.example/a"])
        self.assertIn("youtube.com", p.domains)

    def test_plain_list_links_urls_domains(self):
        text = "\n".join([link("203.0.113.10", "A"), S.VMESS, "https://sub.example/x",
                           "# комментарий", "site.example", S.TUIC, ""])
        p = I.parse_text(text)
        self.assertEqual((len(p.links), p.sub_urls, p.domains), (2, ["https://sub.example/x"], ["site.example"]))
        self.assertEqual(p.skipped, {"ссылки tuic://": 1})

    def test_base64_list(self):
        p = I.parse_text(S.b64(link("203.0.113.10", "A") + "\n" + link("203.0.113.11", "B")))
        self.assertEqual(len(p.links), 2)

    def test_garbage(self):
        for text in ("", "{битый", "SQLite format 3\x00...", "[1, 2]", "{}"):
            p = I.parse_text(text)
            self.assertEqual((p.domains, p.links, p.sub_urls), ([], [], []), text)
        self.assertTrue(I.parse_text("{}").skipped)

    def test_summary_has_no_secrets_or_links(self):
        text = "\n".join([link("203.0.113.10", "Alpha"), S.VMESS, S.HYSTERIA2,
                           "https://sub.example/secret-token", "vless://bad"])
        info = I.summary(I.parse_text(text))
        self.assertEqual(info["servers"], 3)
        self.assertEqual(info["servers_by_protocol"], {"vless": 1, "vmess": 1, "hysteria2": 1})
        self.assertEqual(info["skipped"], {"битые ссылки vless://": 1})
        shown = json.dumps(info, ensure_ascii=False)
        for bad in S.SECRETS + ("secret-token", "203.0.113", "pw@"):
            self.assertNotIn(bad, shown)


class Apply(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.logs = []
        self.orig_log = A._log
        A._log = self.logs.append
        self.orig_refresh = subs.refresh

    def tearDown(self):
        A._log = self.orig_log
        subs.refresh = self.orig_refresh

    def test_preview_writes_nothing(self):
        storage.save(base([profile("p1", 10820, S.VLESS_REALITY)]))
        code, out = I.handle("/api/servers/import-preview",
                             {"text": happ_link(HAPP), "profile": "p1"})
        self.assertEqual(code, 200)
        self.assertEqual(out["preview"]["domains"], 5)
        self.assertEqual(len(storage.load()["profiles"][0]["groups"]), 1)

    def test_apply_domains_into_named_group(self):
        storage.save(base([profile("p1", 10820, S.VLESS_REALITY)]))
        code, out = I.handle("/api/servers/import", {"text": happ_link(HAPP), "profile": "p1"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["domains_added"], 5)
        groups = {g["name"]: g for g in storage.load()["profiles"][0]["groups"]}
        self.assertIn("example.com", groups["Импорт из Happ"]["domains"])
        # повторный импорт ничего не дублирует
        _, again = I.handle("/api/servers/import", {"text": happ_link(HAPP), "profile": "p1"})
        self.assertEqual((again["domains_added"], again["domains_existing"]), (0, 5))

    def test_apply_servers_make_profiles_and_subscription_added(self):
        storage.save(base([profile("p1", 10820, S.VLESS_REALITY)]))
        subs.refresh = lambda sub: (sub.update(servers=[{"name": "x"}]) or True, "серверов: 1")
        text = "\n".join([link("203.0.113.10", "A"), S.VMESS, "https://sub.example/tok"])
        code, out = I.handle("/api/servers/import", {"text": text, "profile": "p1"})
        self.assertEqual(code, 200, out)
        data = storage.load()
        self.assertEqual((out["profiles_added"], out["subscriptions_added"]), (2, 1))
        self.assertEqual(len(data["profiles"]), 3)
        self.assertEqual(len(data["subscriptions"]), 1)
        ports = [p["port"] for p in data["profiles"]]
        self.assertEqual(len(set(ports)), len(ports))

    def test_nothing_to_import_and_unknown_profile(self):
        self.assertEqual(I.handle("/api/servers/import", {"text": "мусор строка"})[0], 400)
        storage.save(base([profile("p1", 10820, S.VLESS_REALITY)]))
        code, _ = I.handle("/api/servers/import", {"text": happ_link(HAPP), "profile": "zz"})
        self.assertEqual(code, 404)
        self.assertEqual(I.handle("/api/servers/import", {"text": 5})[0], 400)

    def test_log_and_answer_have_no_secrets(self):
        storage.save(base([profile("p1", 10820, S.VLESS_REALITY)]))
        subs.refresh = lambda sub: (False, "Подписка не ответила")
        text = "\n".join([link("203.0.113.10", "A"), S.HYSTERIA2, "https://sub.example/token-123"])
        code, out = I.handle("/api/servers/import", {"text": text, "profile": "p1"})
        self.assertEqual(code, 200, out)
        seen = " ".join(self.logs) + json.dumps(out, ensure_ascii=False)
        self.assertTrue(self.logs, "импорт должен оставить строку в журнале")
        for bad in S.SECRETS + ("token-123", "203.0.113", "pw@"):
            self.assertNotIn(bad, seen)
        self.assertIn("подписка", out["message"])


if __name__ == "__main__":
    unittest.main()

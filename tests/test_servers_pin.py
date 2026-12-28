# -*- coding: utf-8 -*-
"""Закрепление группы за сервером: узнаём сервер по имени И по host:port.

Владелец рассчитывает, что закреплённая группа ходит с постоянного адреса.
Имя в подписке может остаться, а адрес смениться (или двое могут зваться
одинаково) - тогда адрес тихо поплыл бы. Теперь это видно и не молчит.
"""

import re
import unittest

import support as S
import storage
import subs
import vless
import xrayconf
from test_xrayconf import base, profile, sub


def link(host, name, uuid=S.UUID):
    return ("vless://%s@%s:443?type=tcp&security=reality&pbk=%s&sid=ab12"
            "&sni=www.example.com&fp=chrome#%s" % (uuid, host, S.PBK, name))


A = link("203.0.113.10", "Alpha")
B = link("203.0.113.11", "Beta")
C = link("203.0.113.12", "Gamma")


def pinned(servers, pin, pin_fp=None):
    g = {"id": "g1", "name": "Банк", "color": "sky", "domains": ["bank.example"], "pin": pin}
    if pin_fp is not None:
        g["pin_fp"] = pin_fp
    p = profile("p1", 10820, sub_id="s1", groups=[g])
    return base([p], [sub("s1", servers)])


def target_of(cfg, domain="domain:bank.example"):
    for r in cfg["routing"]["rules"]:
        if domain in r.get("domain", []):
            return r
    raise AssertionError("правила для %s нет" % domain)


def host_of(cfg, tag):
    for o in cfg["outbounds"]:
        if o["tag"] == tag:
            return o["settings"]["address"]
    raise AssertionError("нет выхода " + tag)


class PinFollowsAddress(unittest.TestCase):
    def test_same_name_other_address_is_not_followed(self):
        # В подписке «Beta» переехал на другой адрес. Группа закреплена за
        # 203.0.113.11 - на 203.0.113.99 она тихо идти не должна.
        moved = link("203.0.113.99", "Beta")
        data = pinned([A, moved, C], "Beta", "203.0.113.11:443")
        r = target_of(xrayconf.build(data))
        self.assertEqual(r.get("outboundTag"), "block")

    def test_pin_wins_before_direct_other_profiles_and_profile_inbounds(self):
        for links, expected in (([], "block"), ([A], "block"), ([B], "p1"),
                                ([A, B], "p1-srv-1")):
            with self.subTest(links=len(links), expected=expected):
                data = pinned(links, "Beta", "203.0.113.11:443")
                data["profiles"].insert(0, profile("p2", 10821, A, domains=["bank.example"]))
                rules = xrayconf.build(data)["routing"]["rules"]
                self.assertEqual(rules[0], {"type": "field", "domain": ["domain:bank.example"],
                                            "outboundTag": expected})
                self.assertEqual(bool(subs.pin_report(data)), expected == "block")

    def test_disabled_profile_blocks_its_pinned_domains(self):
        data = pinned([A, B], "Beta", "203.0.113.11:443")
        data["profiles"][0]["enabled"] = False
        self.assertEqual(target_of(xrayconf.build(data))["outboundTag"], "block")

    def test_duplicate_names_use_fingerprint(self):
        twin1 = link("203.0.113.21", "Same")
        twin2 = link("203.0.113.22", "Same")
        data = pinned([A, twin1, twin2], "Same", "203.0.113.21:443")
        cfg = xrayconf.build(data)
        r = target_of(cfg)
        self.assertEqual(host_of(cfg, r["outboundTag"]), "203.0.113.21")

    def test_pin_survives_reorder_and_rename(self):
        renamed = link("203.0.113.11", "Beta-new")
        data = pinned([C, renamed, A], "Beta", "203.0.113.11:443")
        cfg = xrayconf.build(data)
        r = target_of(cfg)
        self.assertEqual(host_of(cfg, r["outboundTag"]), "203.0.113.11")
        self.assertEqual(subs.pin_report(data), {})

    def test_legacy_pin_by_name_still_works(self):
        data = pinned([A, B, C], "Gamma")          # без pin_fp
        cfg = xrayconf.build(data)
        self.assertEqual(host_of(cfg, target_of(cfg)["outboundTag"]), "203.0.113.12")


class PinBroken(unittest.TestCase):
    def test_missing_server_reported(self):
        data = pinned([A, C], "Beta", "203.0.113.11:443")
        rep = subs.pin_report(data)["p1"]["g1"]
        self.assertEqual(rep["state"], "missing")
        self.assertIn("Beta", rep["text"])
        self.assertIn("нарушено", rep["text"])

    def test_moved_server_reported(self):
        data = pinned([A, link("203.0.113.99", "Beta")], "Beta", "203.0.113.11:443")
        self.assertEqual(subs.pin_report(data)["p1"]["g1"]["state"], "moved")

    def test_ambiguous_legacy_name_reported(self):
        data = pinned([A, link("203.0.113.21", "Same"), link("203.0.113.22", "Same")], "Same")
        self.assertEqual(subs.pin_report(data)["p1"]["g1"]["state"], "ambiguous")

    def test_report_has_no_secrets(self):
        data = pinned([A, link("203.0.113.99", "Beta")], "Beta", "203.0.113.11:443")
        text = repr(subs.pin_report(data))
        for secret in S.SECRETS:
            self.assertNotIn(secret, text)

    def test_unpinned_group_not_reported(self):
        data = pinned([A, B], "")
        self.assertEqual(subs.pin_report(data), {})


class PinSetAndRefresh(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_catalog_update_preserves_manual_routes_ports_and_deletions(self):
        import checks
        data = pinned([A, B], "Beta", "203.0.113.11:443")
        g = data["profiles"][0]["groups"][0]
        g.update(name="Claude", domains=["claude.ai", "my-gateway.example"])
        data["profiles"].append(profile("p2", 11820, A, domains=["claude.app"]))
        storage.save(data)
        updated = storage.load()
        g = updated["profiles"][0]["groups"][0]
        self.assertEqual((g["pin_fp"], g["pin_http_port"]), ("203.0.113.11:443", 11821))
        self.assertIn("claudemcpcontent.com", g["domains"])
        self.assertNotIn("claude.app", g["domains"])
        self.assertIn("my-gateway.example", g["domains"])
        self.assertTrue(checks.skip_direct_probe("https://nested.claude.ai:443/login",
                                                checks.pinned_patterns(updated)))
        g["domains"].remove("claudemcpcontent.com")
        storage.save(updated)
        self.assertEqual(storage.load()["profiles"][0]["groups"][0], g)

    def test_geosite_pin_does_not_skip_unrelated_hosts(self):
        import checks
        patterns = ["geosite:google", "google.com"]
        self.assertTrue(checks.skip_direct_probe("https://www.google.com", patterns))
        self.assertTrue(checks.skip_direct_probe("https://www.youtube.com", patterns))
        self.assertFalse(checks.skip_direct_probe("https://discord.com", patterns))
        self.assertFalse(checks.skip_direct_probe("https://www.cloudflare.com", patterns))

        geoip_patterns = ["geoip:telegram"]
        self.assertFalse(checks.skip_direct_probe("https://discord.com", geoip_patterns))
        self.assertTrue(checks.skip_direct_probe("https://149.154.167.50", geoip_patterns))

    def test_app_port_blocks_conflicting_pin_before_routing_all_other_hosts(self):
        data = pinned([A, B], "Beta", "203.0.113.11:443")
        groups = data["profiles"][0]["groups"]
        groups[0]["pin_http_port"] = 11820
        groups.append({"id": "g2", "name": "Other", "domains": ["other.example"], "pin": "Alpha"})
        rules = xrayconf.build(data)["routing"]["rules"]
        app = [r for r in rules if r.get("inboundTag") == ["pin-http-11820"]]
        self.assertEqual(app[0]["outboundTag"], "block")
        self.assertEqual(app[0]["domain"], ["domain:other.example"])
        self.assertEqual(app[1]["outboundTag"], "p1-srv-1")

    def test_nested_pin_routes_to_its_server_on_shared_and_dedicated_ports(self):
        data = pinned([A, B], "Alpha", "203.0.113.10:443")
        groups = data["profiles"][0]["groups"]
        groups[0].update(domains=["example.org"], pin_http_port=11820)
        groups.append({"id": "g2", "name": "Specific",
                       "domains": ["api.example.org", "antigravity.google"],
                       "pin": "Beta", "pin_http_port": 11821})
        rules = xrayconf.build(data)["routing"]["rules"]

        def route(host, inbound):
            for rule in rules:
                if inbound not in rule.get("inboundTag", [inbound]) or "ip" in rule:
                    continue
                patterns = rule.get("domain", [host])
                if (any(host == d or host.endswith("." + d)
                        for d in (pattern.removeprefix("domain:") for pattern in patterns))
                        or ("geosite:google" in patterns and host.endswith((".google", ".google.com")))):
                    return rule.get("outboundTag")

        self.assertEqual(route("api.example.org", "http-in"), "p1-srv-1")
        self.assertEqual(route("nested.api.example.org", "pin-http-11821"), "p1-srv-1")
        self.assertEqual(route("api.example.org", "pin-http-11820"), "block")
        self.assertEqual(route("other.example.org", "pin-http-11821"), "block")
        self.assertEqual(route("other.example.org", "http-in"), "p1-srv-0")
        groups[0]["domains"].append("geosite:google")
        rules = xrayconf.build(data)["routing"]["rules"]
        self.assertEqual(route("antigravity.google", "http-in"), "p1-srv-1")
        self.assertEqual(route("antigravity.google", "pin-http-11821"), "p1-srv-1")
        self.assertEqual(route("antigravity.google", "pin-http-11820"), "block")
        self.assertEqual(route("www.google.com", "pin-http-11821"), "block")

    def test_set_pin_stores_fingerprint(self):
        import servers_api
        data = pinned([A, B], "")
        code, out = servers_api.set_pin(data, {"id": "p1", "group": "g1", "server": "Beta"})
        self.assertEqual(code, 200, out)
        g = data["profiles"][0]["groups"][0]
        self.assertEqual((g["pin"], g["pin_fp"]), ("Beta", "203.0.113.11:443"))

    def test_set_pin_duplicate_name_needs_address(self):
        import servers_api
        data = pinned([link("203.0.113.21", "Same"), link("203.0.113.22", "Same")], "")
        code, _ = servers_api.set_pin(data, {"id": "p1", "group": "g1", "server": "Same"})
        self.assertEqual(code, 400)
        code, _ = servers_api.set_pin(data, {"id": "p1", "group": "g1", "server": "Same",
                                             "fp": "203.0.113.22:443"})
        self.assertEqual(code, 200)
        self.assertEqual(data["profiles"][0]["groups"][0]["pin_fp"], "203.0.113.22:443")

    def test_unpin_clears_fingerprint(self):
        import servers_api
        data = pinned([A, B], "Beta", "203.0.113.11:443")
        g = data["profiles"][0]["groups"][0]
        request = {"id": "p1", "group": "g1", "server": ""}
        self.assertEqual(servers_api.set_pin(data, request)[0], 409)
        self.assertEqual((g["pin"], g["pin_fp"]), ("Beta", "203.0.113.11:443"))
        request["confirm_unpin"] = True
        self.assertEqual(servers_api.set_pin(data, request)[0], 200)
        self.assertEqual((g.get("pin"), g.get("pin_fp")), ("", ""))

    def test_refresh_reports_broken_pin_in_message(self):
        # подписка обновилась, и закреплённый сервер переехал
        data = pinned([A, B], "Beta", "203.0.113.11:443")
        storage.save(data)
        body = "\n".join([A, link("203.0.113.99", "Beta")])
        original = subs.fetch
        subs.fetch = lambda url: (True, {}, body)
        try:
            res = subs.refresh_stored(["s1"])
        finally:
            subs.fetch = original
        self.assertTrue(res[0][0])
        self.assertIn("закрепление нарушено", res[0][2])
        self.assertNotIn(S.UUID, res[0][2])

    def test_refresh_backfills_legacy_fingerprint(self):
        data = pinned([A, B], "Beta")
        storage.save(data)
        original = subs.fetch
        subs.fetch = lambda url: (True, {}, "\n".join([A, B, C]))
        try:
            subs.refresh_stored(["s1"])
        finally:
            subs.fetch = original
        g = storage.load()["profiles"][0]["groups"][0]
        self.assertEqual(g.get("pin_fp"), "203.0.113.11:443")


if __name__ == "__main__":
    unittest.main()

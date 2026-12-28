# -*- coding: utf-8 -*-
"""Несколько подписок на один профиль и резервная ссылка."""

import unittest

import support as S
import servers_api as A
import storage
import subs
import xrayconf
from test_servers_pin import link
from test_xrayconf import base, profile, sub

A1 = link("203.0.113.10", "Alpha")
B1 = link("203.0.113.11", "Beta")
C1 = link("203.0.113.12", "Gamma")


def two_subs(**profile_extra):
    p = profile("p1", 10820, sub_id="s1")
    p.update(profile_extra)
    return base([p], [sub("s1", [A1, B1]), sub("s2", [B1, C1])])


class ExtraSubs(unittest.TestCase):
    def test_pool_merges_and_dedups(self):
        data = two_subs(extra_sub_ids=["s2"])
        names = [s["name"] for s in subs.servers_for(data, data["profiles"][0])]
        self.assertEqual(names, ["Alpha", "Beta", "Gamma"])      # Beta один раз

    def test_without_extra_only_primary(self):
        data = two_subs()
        names = [s["name"] for s in subs.servers_for(data, data["profiles"][0])]
        self.assertEqual(names, ["Alpha", "Beta"])

    def test_config_has_all_servers_of_both(self):
        cfg = xrayconf.build(two_subs(extra_sub_ids=["s2"]))
        tags = [o["tag"] for o in cfg["outbounds"] if "-srv-" in o["tag"]]
        self.assertEqual(len(tags), 3)

    def test_missing_extra_sub_is_ignored(self):
        data = two_subs(extra_sub_ids=["s9"])
        self.assertEqual(len(subs.servers_for(data, data["profiles"][0])), 2)

    def test_pin_works_on_extra_sub_server(self):
        data = two_subs(extra_sub_ids=["s2"])
        data["profiles"][0]["groups"][0].update({"pin": "Gamma", "pin_fp": "203.0.113.12:443"})
        self.assertEqual(subs.pin_report(data), {})
        cfg = xrayconf.build(data)
        rule = [r for r in cfg["routing"]["rules"] if "domain:example.org" in r.get("domain", [])][0]
        self.assertEqual(rule["outboundTag"], "p1-srv-2")

    def test_api_attach_and_detach(self):
        data = two_subs()
        code, out = A.set_extra_sub(data, {"profile": "p1", "id": "s2"})
        self.assertEqual(code, 200, out)
        self.assertEqual(data["profiles"][0]["extra_sub_ids"], ["s2"])
        self.assertIn("3", out["message"])
        A.set_extra_sub(data, {"profile": "p1", "id": "s2"})        # повтор не плодит
        self.assertEqual(data["profiles"][0]["extra_sub_ids"], ["s2"])
        A.set_extra_sub(data, {"profile": "p1", "id": "s2", "on": False})
        self.assertEqual(data["profiles"][0]["extra_sub_ids"], [])

    def test_api_refusals(self):
        data = two_subs()
        self.assertEqual(A.set_extra_sub(data, {"profile": "p1", "id": "s1"})[0], 400)
        self.assertEqual(A.set_extra_sub(data, {"profile": "p1", "id": "zz"})[0], 404)
        self.assertEqual(A.set_extra_sub(data, {"profile": "zz", "id": "s2"})[0], 404)
        data["profiles"][0]["sub_id"] = ""
        self.assertEqual(A.set_extra_sub(data, {"profile": "p1", "id": "s2"})[0], 400)

    def test_removed_sub_is_forgotten(self):
        data = two_subs(extra_sub_ids=["s2"])
        A.forget_sub(data, "s2")
        self.assertEqual(data["profiles"][0]["extra_sub_ids"], [])


class Backups(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        self.orig = subs.fetch

    def tearDown(self):
        subs.fetch = self.orig

    def fake(self, answers):
        calls = []

        def fetch(url):
            calls.append(url)
            if answers.get(url):
                return True, {}, answers[url]
            return False, {}, "Подписка не ответила"
        subs.fetch = fetch
        return calls

    def test_main_ok_backup_untouched(self):
        calls = self.fake({"https://main.example": A1 + "\n" + B1,
                           "https://backup.example": C1})
        s = {"id": "s1", "url": "https://main.example",
             "backup_urls": ["https://backup.example"], "servers": []}
        ok, msg = subs.refresh(s)
        self.assertTrue(ok)
        self.assertEqual(calls, ["https://main.example"])
        self.assertEqual((len(s["servers"]), s["source"]), (2, "main"))
        self.assertNotIn("резервн", msg)

    def test_main_down_backup_used_and_said(self):
        calls = self.fake({"https://backup.example": C1 + "\n" + A1})
        s = {"id": "s1", "url": "https://main.example",
             "backup_urls": ["https://x.example", "https://backup.example"], "servers": []}
        ok, msg = subs.refresh(s)
        self.assertTrue(ok)
        self.assertEqual(calls, ["https://main.example", "https://x.example",
                                 "https://backup.example"])
        self.assertEqual(s["source"], "backup")
        self.assertIn("взята резервная", msg)
        self.assertNotIn("backup.example", msg)

    def test_all_down_keeps_old_list(self):
        self.fake({})
        s = {"id": "s1", "url": "https://main.example",
             "backup_urls": ["https://b.example"], "servers": [{"name": "old"}]}
        ok, msg = subs.refresh(s)
        self.assertFalse(ok)
        self.assertIn("резервных ссылок: 1", msg)
        self.assertEqual(s["servers"], [{"name": "old"}])

    def test_refresh_stored_saves_source(self):
        storage.save(base([], [{"id": "s1", "url": "https://main.example",
                                "backup_urls": ["https://backup.example"], "servers": []}]))
        self.fake({"https://backup.example": A1 + "\n" + B1})
        res = subs.refresh_stored(["s1"])
        self.assertTrue(res[0][0])
        saved = storage.load()["subscriptions"][0]
        self.assertEqual((saved["source"], len(saved["servers"])), ("backup", 2))
        self.assertEqual(saved["backup_urls"], ["https://backup.example"])

    def test_set_backups_validation(self):
        data = base([], [{"id": "s1", "url": "https://main.example", "servers": []}])
        code, out = A.set_backups(data, {"id": "s1", "urls": [
            "https://b1.example", "https://b1.example", "https://main.example", ""]})
        self.assertEqual(code, 200)
        self.assertEqual(data["subscriptions"][0]["backup_urls"], ["https://b1.example"])
        self.assertEqual(A.set_backups(data, {"id": "s1", "urls": ["ftp://x"]})[0], 400)
        self.assertEqual(A.set_backups(data, {"id": "s1", "urls": ["https://a%d.example" % i
                                                                   for i in range(6)]})[0], 400)
        self.assertEqual(A.set_backups(data, {"id": "zz", "urls": []})[0], 404)
        A.set_backups(data, {"id": "s1", "url": ""})
        self.assertEqual(data["subscriptions"][0]["backup_urls"], [])


if __name__ == "__main__":
    unittest.main()

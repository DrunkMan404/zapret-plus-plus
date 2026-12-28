# -*- coding: utf-8 -*-
"""profiles.json: атомарная запись, откат на копию, замок, подписки."""

import io
import json
import os
import threading
import time
import unittest

import support as S
import storage
import subs


def write_raw(text):
    with io.open(storage.STORE, "w", encoding="utf-8") as f:
        f.write(text)


class Atomic(unittest.TestCase):
    def setUp(self):
        S.reset_store()

    def test_roundtrip_and_bom(self):
        write_raw("﻿" + json.dumps({"profiles": [], "http_port": 10819}))
        data = storage.load()
        self.assertEqual(data["http_port"], 10819)
        self.assertEqual(data["socks_port"], 10818)   # из DEFAULTS

    def test_crash_during_write_keeps_old_file(self):
        storage.save({"profiles": [{"id": "p1", "groups": []}]})
        orig = json.dump

        def dies(obj, f, **kw):
            f.write('{"profiles": [')       # успел записать начало и умер
            raise OSError("питание пропало")
        json.dump = dies
        try:
            with self.assertRaises(OSError):
                storage.save({"profiles": []})
        finally:
            json.dump = orig
        # Сам файл целый - без помощи отката на копию (его проверяет
        # отдельный тест): читаем напрямую, а не через load()
        with io.open(storage.STORE, encoding="utf-8") as f:
            self.assertEqual([p["id"] for p in json.load(f)["profiles"]], ["p1"])
        self.assertEqual([p["id"] for p in storage.load()["profiles"]], ["p1"])

    def test_truncated_file_restored_from_backup(self):
        storage.save({"profiles": [{"id": "p1", "groups": []}]})
        storage.save({"profiles": [{"id": "p1", "groups": []}, {"id": "p2", "groups": []}]})
        write_raw('{"profiles": [{"id": "p1", "gro')     # обрезан
        data = storage.load()
        # копия - предыдущая целая версия
        self.assertEqual([p["id"] for p in data["profiles"]], ["p1"])
        broken = [n for n in os.listdir(S.TMP) if ".broken-" in n]
        self.assertEqual(len(broken), 1, "битый файл должен лечь рядом, а не пропасть")
        # и файл снова читается сам по себе
        with io.open(storage.STORE, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["profiles"]), 1)

    def test_truncated_without_backup_gives_empty(self):
        write_raw("{")
        data = storage.load()
        self.assertEqual(data["profiles"], [])
        self.assertEqual(data["subscriptions"], [])

    def test_backup_not_overwritten_by_broken(self):
        storage.save({"profiles": [{"id": "good", "groups": []}]})
        storage.save({"profiles": [{"id": "good", "groups": []}]})
        write_raw("{oops")
        # save поверх битого: копия остаётся прежней целой
        storage.save({"profiles": [{"id": "new", "groups": []}]})
        with io.open(storage.BACKUP, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["profiles"][0]["id"], "good")

    def test_defaults_not_shared(self):
        a = storage.load()
        a["subscriptions"].append({"id": "s1"})
        self.assertEqual(storage.load()["subscriptions"], [])


class Locking(unittest.TestCase):
    def setUp(self):
        S.reset_store()
        storage.save({"profiles": [{"id": "p1", "groups": [
            {"id": "g1", "name": "Г", "color": "#fff", "domains": []}]}]})

    def test_parallel_edits_all_land(self):
        def add(n):
            with storage.edit() as data:
                data["profiles"][0]["groups"][0]["domains"].append("d%d.example" % n)
                time.sleep(0.001)
        threads = [threading.Thread(target=add, args=(n,)) for n in range(25)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        got = storage.load()["profiles"][0]["groups"][0]["domains"]
        self.assertEqual(len(got), 25)

    def test_edit_does_not_save_on_error(self):
        with self.assertRaises(RuntimeError):
            with storage.edit() as data:
                data["profiles"] = []
                raise RuntimeError("передумали")
        self.assertEqual(len(storage.load()["profiles"]), 1)


class SubscriptionRefresh(unittest.TestCase):
    """Подписка качается до двух минут - правки за это время не пропадают."""

    def setUp(self):
        S.reset_store()
        storage.save({
            "profiles": [{"id": "p1", "sub_id": "s1", "groups": [
                {"id": "g1", "name": "Г", "color": "#fff", "domains": ["a.example"]}]}],
            "subscriptions": [{"id": "s1", "url": "https://sub.example.com/a",
                               "servers": [], "title": "Старая"}],
        })
        self.orig = subs.fetch

    def tearDown(self):
        subs.fetch = self.orig

    def test_edits_during_fetch_survive(self):
        def slow_fetch(url):
            # человек в это время добавил домен и переименовал профиль
            with storage.edit() as data:
                data["profiles"][0]["groups"][0]["domains"].append("b.example")
                data["profiles"][0]["name"] = "Переименован"
            return True, {"profile-title": "Новая"}, S.VLESS_REALITY + "\n" + S.TROJAN
        subs.fetch = slow_fetch
        results = subs.refresh_stored()
        self.assertEqual([r[0] for r in results], [True])
        data = storage.load()
        self.assertEqual(data["profiles"][0]["groups"][0]["domains"],
                         ["a.example", "b.example"])
        self.assertEqual(data["profiles"][0]["name"], "Переименован")
        self.assertEqual(len(data["subscriptions"][0]["servers"]), 2)
        self.assertEqual(data["subscriptions"][0]["title"], "Новая")

    def test_removed_during_fetch_not_resurrected(self):
        def fetch(url):
            with storage.edit() as data:
                data["subscriptions"] = []
            return True, {}, S.VLESS_REALITY
        subs.fetch = fetch
        subs.refresh_stored()
        self.assertEqual(storage.load()["subscriptions"], [])

    def test_failed_refresh_keeps_servers(self):
        with storage.edit() as data:
            data["subscriptions"][0]["servers"] = [{"name": "old"}]
        subs.fetch = lambda url: (False, {}, "Подписка не ответила")
        results = subs.refresh_stored(["s1"])
        self.assertEqual(results, [(False, "Старая", "Подписка не ответила")])
        self.assertEqual(storage.load()["subscriptions"][0]["servers"], [{"name": "old"}])

    def test_only_stale(self):
        with storage.edit() as data:
            data["subscriptions"][0]["updated"] = time.strftime("%Y-%m-%d %H:%M")
        subs.fetch = lambda url: self.fail("свежую подписку качать не надо")
        self.assertEqual(subs.refresh_stored(only_stale=True), [])


class Relink(unittest.TestCase):
    def test_relink_switches_protocol_and_keeps_groups(self):
        import vless
        p = vless.parse(S.VLESS_REALITY)
        p.update({"id": "p1", "port": 10820, "groups": [{"id": "g1", "domains": ["x"]}]})
        storage.relink(p, S.SS_SIP002)
        self.assertEqual(p["protocol"], "shadowsocks")
        self.assertEqual(p["uuid"], "")            # старый ключ не остался
        self.assertEqual(p["public_key"], "")
        self.assertEqual(p["port"], 10820)
        self.assertEqual(p["groups"][0]["domains"], ["x"])
        self.assertEqual(p["name"], "SS new")       # имя было авто - сменилось


if __name__ == "__main__":
    unittest.main()

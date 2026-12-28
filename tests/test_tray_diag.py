# -*- coding: utf-8 -*-
"""«Что не так?»: шаги и единый итог. Замеры подменены, сеть не нужна."""

import unittest

import support as S
import tray_api as T


class Env:
    """Здоровая машина; тест портит по одному."""

    def __init__(self, **kw):
        self.v = {"internet": True, "resolves": True,
                  "core": {"state": "ours", "label": "наше ядро держит порт"},
                  "tunnel": (True, 80), "keeper": True, "zapret": "работает",
                  "mtu": {"need_fix": False, "path_mtu": 1500, "adapter_mtu": 1500, "text": "ок"},
                  "proxy": {"disabled": False, "ports_ok": True, "proxy_ok": True},
                  "procs": [], "owner": (0, "")}
        self.v.update(kw)

    def internet(self): return self.v["internet"]
    def resolves(self): return self.v["resolves"]
    def core(self): return self.v["core"]
    def tunnel(self): return self.v["tunnel"]
    def keeper_running(self): return self.v["keeper"]
    def zapret(self): return self.v["zapret"]
    def mtu(self): return self.v["mtu"]
    def proxy(self): return self.v["proxy"]
    def processes(self, name): return [1] if name in self.v["procs"] else []
    def port_owner(self): return self.v["owner"]


def run(**kw):
    return T.run_diagnosis(Env(**kw))


class Diagnosis(unittest.TestCase):
    def test_all_checked_in_order(self):
        d = run()
        self.assertEqual([s["id"] for s in d["steps"]],
                         ["dns", "tunnel", "zapret", "mtu", "proxy", "conflict"])
        self.assertTrue(d["ok"])
        self.assertIn("Всё в порядке", d["summary"])

    def test_no_internet_blames_provider(self):
        d = run(internet=False)
        self.assertFalse(d["ok"])
        self.assertIn("у провайдера", d["summary"])

    def test_dns_broken(self):
        self.assertIn("DNS", run(resolves=False)["summary"])

    def test_tunnel_dead(self):
        d = run(tunnel=(False, None))
        self.assertIn("через сервер ничего не проходит", d["summary"])

    def test_core_down_mentions_keeper(self):
        d = run(core={"state": "down", "label": "ядро не запущено"}, keeper=False)
        self.assertIn("Сторож ядра тоже не работает", d["summary"])

    def test_foreign_port(self):
        d = run(core={"state": "foreign", "label": "порт занят"}, owner=(5, r"C:\x\xray.exe"))
        self.assertFalse(d["ok"])
        by = {s["id"]: s for s in d["steps"]}
        self.assertEqual(by["conflict"]["state"], "bad")
        self.assertIn("xray.exe", by["conflict"]["text"])

    def test_happ_and_v2rayn_warn(self):
        d = run(procs=["happ.exe", "v2rayn.exe"])
        by = {s["id"]: s for s in d["steps"]}
        self.assertEqual(by["conflict"]["state"], "warn")
        self.assertIn("happ", by["conflict"]["text"].lower())
        self.assertIn("v2rayn", by["conflict"]["text"].lower())
        self.assertTrue(d["ok"], "замечание - не авария")
        self.assertTrue(d["summary"].startswith("Есть замечание"))

    def test_proxy_hijacked(self):
        d = run(proxy={"disabled": False, "ports_ok": True, "proxy_ok": False, "proxy_now": "x:1"})
        self.assertIn("прокси", d["summary"])

    def test_zapret_states(self):
        by = {s["id"]: s for s in run(zapret=None)["steps"]}
        self.assertEqual(by["zapret"]["state"], "skip")
        by = {s["id"]: s for s in run(zapret="остановлена")["steps"]}
        self.assertEqual(by["zapret"]["state"], "warn")

    def test_mtu_warning(self):
        d = run(mtu={"need_fix": True, "path_mtu": 1400, "adapter_mtu": 1500})
        by = {s["id"]: s for s in d["steps"]}
        self.assertEqual(by["mtu"]["state"], "warn")

    def test_disabled_app_skips_tunnel_and_proxy(self):
        d = run(core={"state": "off", "label": "отключено"}, proxy={"disabled": True})
        by = {s["id"]: s for s in d["steps"]}
        self.assertEqual((by["tunnel"]["state"], by["proxy"]["state"]), ("skip", "skip"))
        self.assertTrue(d["ok"])

    def test_failure_outranks_warning_in_summary(self):
        # Happ запущен (замечание), а туннель мёртв (авария): в итоге должна
        # стоять авария, а не замечание, иначе человек увидит второстепенное
        d = run(procs=["happ.exe"], tunnel=(False, None))
        self.assertFalse(d["ok"])
        self.assertIn("через сервер ничего не проходит", d["summary"])
        self.assertFalse(d["summary"].startswith("Есть замечание"))

    def test_priority_internet_before_tunnel(self):
        d = run(internet=False, tunnel=(False, None))
        self.assertIn("провайдера", d["summary"])

    def test_broken_check_does_not_kill_the_rest(self):
        class Bad(Env):
            def mtu(self): raise RuntimeError("ping не запустился")
        d = T.run_diagnosis(Bad())
        by = {s["id"]: s for s in d["steps"]}
        self.assertEqual(by["mtu"]["state"], "skip")
        self.assertEqual(len(d["steps"]), 6)

    def test_crashing_step_is_reported_not_raised(self):
        class Bad(Env):
            def internet(self): raise OSError("нет сокетов")
        d = T.run_diagnosis(Bad())
        self.assertEqual(len(d["steps"]), 6)
        self.assertIn("Проверка не удалась", d["steps"][0]["text"])


if __name__ == "__main__":
    unittest.main()

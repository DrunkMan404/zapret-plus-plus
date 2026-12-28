# -*- coding: utf-8 -*-
"""Разбор .bat стратегий Flowseal и кодировки вывода Windows."""

import io
import os
import tempfile
import unittest

import support as S  # noqa: F401
import shell
import zapret

BAT = (
    '@echo off\r\n'
    'chcp 65001 > nul\r\n'
    ':: 65001 - UTF-8\r\n'
    'cd /d "%~dp0"\r\n'
    'set "BIN=%~dp0bin\\"\r\n'
    'start "zapret: %~n0" /min "%BIN%winws.exe" --wf-tcp=80,443,%GameFilterTCP% '
    '--wf-udp=443,%GameFilterUDP% ^\r\n'
    '--filter-udp=443 --hostlist="%LISTS%list-general.txt" '
    '--dpi-desync=fake --dpi-desync-fake-tls=^! ^\r\n'
    '--dpi-desync-fake-tls-mod=rnd,dupsid,sni=www.google.com --new ^\r\n'
    '--filter-tcp=%GameFilter% --dpi-desync=multisplit\r\n'
)


class CmdUnescape(unittest.TestCase):
    def test_caret_outside_quotes(self):
        self.assertEqual(zapret._cmd_unescape("--a=^! --b=^^x"), "--a=! --b=^x")

    def test_caret_inside_quotes_kept(self):
        self.assertEqual(zapret._cmd_unescape('"a^!b" ^!'), '"a^!b" !')

    def test_trailing_caret(self):
        self.assertEqual(zapret._cmd_unescape("x^"), "x^")


class StrategyArgs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=S.TMP)
        with io.open(os.path.join(self.dir, "general (FAKE TLS AUTO).bat"), "w",
                     encoding="utf-8", newline="") as f:
            f.write(BAT)

    def args(self, mode="off"):
        args, err = zapret.strategy_args(self.dir, "general (FAKE TLS AUTO).bat", mode)
        self.assertEqual(err, "")
        return args

    def test_joined_unescaped_and_split(self):
        a = self.args()
        sep = "\\"
        self.assertTrue(a.startswith("--wf-tcp 80,443,12 --wf-udp 443,12 "), a)
        # первый = превратился в пробел, внутренний sni= остался
        self.assertIn("--dpi-desync-fake-tls-mod rnd,dupsid,sni=www.google.com", a)
        # ^! отдаётся winws как «!», иначе он ищет файл с именем «^!»
        self.assertIn("--dpi-desync-fake-tls !", a)
        self.assertIn('--hostlist "%s%slists%slist-general.txt"' % (self.dir, sep, sep), a)
        self.assertNotIn("^", a)
        self.assertNotIn("%", a)

    def test_game_filter_modes(self):
        self.assertIn("--wf-tcp 80,443,1024-65535 --wf-udp 443,1024-65535", self.args("all"))
        self.assertIn("--wf-tcp 80,443,1024-65535 --wf-udp 443,12", self.args("tcp"))
        self.assertIn("--filter-tcp 1024-65535", self.args("udp"))

    def test_missing_file_and_line(self):
        self.assertEqual(zapret.strategy_args(self.dir, "нет.bat", "off")[1],
                         "Файл стратегии не найден")
        with io.open(os.path.join(self.dir, "empty.bat"), "w", encoding="utf-8") as f:
            f.write("@echo off\r\n")
        self.assertIn("winws.exe", zapret.strategy_args(self.dir, "empty.bat", "off")[1])

    def test_service_command(self):
        cmd, err = zapret.service_command(self.dir, "general (FAKE TLS AUTO).bat", "off")
        self.assertEqual(err, "")
        self.assertTrue(cmd.startswith('"%s\\bin\\winws.exe" --wf-tcp' % self.dir), cmd)


BAT_V2 = (
    '@echo off\r\n'
    'chcp 65001 > nul\r\n'
    'set "BIN=%~dp0bin\\"\r\n'
    'set "LISTS=%~dp0lists\\"\r\n'
    'set "LUA=%~dp0lua\\"\r\n'
    'cd /d %BIN%\r\n'
    'start "zapret: %~n0" /min "%BIN%winws2.exe" '
    '--wf-tcp-out=80,443,%GameFilterTCP% --wf-udp-out=443,%GameFilterUDP% %YoutubeWSOptions% ^\r\n'
    '\r\n'
    '--lua-init=@"%LUA%blobs.lua" ^\r\n'
    '\r\n'
    '%YoutubeWSProfile% ^\r\n'
    '--name="Domain Quic" ^\r\n'
    '--hostlist="%LISTS%list-general.txt" ^\r\n'
    '--lua-desync=fake:blob=quic_google2:repeats=4 ^\r\n'
    '--new ^\r\n'
    '--name="GameFilter TCP" ^\r\n'
    '--filter-tcp=%GameFilterTCP% ^\r\n'
    '--lua-desync=multisplit:pos=1\r\n'
)


class ZapretV2(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=S.TMP)
        os.makedirs(os.path.join(self.dir, "utils"), exist_ok=True)
        with io.open(os.path.join(self.dir, "general (ALT11).bat"), "w",
                     encoding="utf-8", newline="") as f:
            f.write(BAT_V2)

    def test_v2_args_default_youtube_ws_and_relative_paths(self):
        cmd, err = zapret.service_command(self.dir, "general (ALT11).bat", "off")
        self.assertEqual(err, "")
        self.assertTrue(cmd.startswith('"%s\\bin\\winws2.exe" --chdir ' % self.dir), cmd)
        self.assertIn("--wf-tcp-out=80,443,12 --wf-udp-out=443,12", cmd)
        self.assertIn('--lua-init=@"..\\lua\\blobs.lua"', cmd)
        self.assertIn('--hostlist="..\\lists\\list-general.txt"', cmd)
        self.assertIn('--name="Domain Quic"', cmd)
        self.assertIn("--lua-desync=fake:blob=quic_google2:repeats=4", cmd)
        self.assertIn("--name=GooglevideoWS", cmd)
        self.assertIn("wssize-compensate.lua", cmd)
        self.assertNotIn("%", cmd)
        self.assertNotIn("^", cmd)

    def test_v2_youtube_ws_modes_and_game_filter(self):
        yt = os.path.join(self.dir, "utils", "youtube_ws.enabled")
        with io.open(yt, "w", encoding="utf-8") as f:
            f.write("mode=disabled\r\n")
        args, err = zapret.strategy_args(self.dir, "general (ALT11).bat", "all")
        self.assertEqual(err, "")
        self.assertNotIn("GooglevideoWS", args)
        self.assertNotIn("wssize-compensate.lua", args)
        self.assertIn("--wf-tcp-out=80,443,1024-65535 --wf-udp-out=443,1024-65535", args)
        self.assertNotIn("  ", args)

        with io.open(yt, "w", encoding="utf-8") as f:
            f.write("mode=ws-fake\r\n")
        args, err = zapret.strategy_args(self.dir, "general (ALT11).bat", "tcp")
        self.assertEqual(err, "")
        self.assertIn("--blob=gz:0x00000000", args)
        self.assertIn("--filter-tcp=1024-65535", args)

    def test_game_filter_v2_file_format(self):
        gf = os.path.join(self.dir, "utils", "game_filter.enabled")
        with io.open(gf, "w", encoding="utf-8") as f:
            f.write("mode=udp\r\ntcp=1024-65535\r\nudp=1024-65535\r\n")
        self.assertEqual(zapret.game_filter(self.dir), "udp")
        with io.open(gf, "w", encoding="utf-8") as f:
            f.write("all\r\n")
        self.assertEqual(zapret.game_filter(self.dir), "all")

    def test_service_dir_matches_winws2(self):
        orig = zapret.service_image_path
        zapret.service_image_path = lambda: r'"C:\ProgramData\ZapretPlusPlus\zapret\bin\winws2.exe" --chdir'
        try:
            self.assertEqual(zapret.service_dir(), r"C:\ProgramData\ZapretPlusPlus\zapret")
        finally:
            zapret.service_image_path = orig

    def test_verify_staged_accepts_valid_and_rejects_unsupported(self):
        os.makedirs(os.path.join(self.dir, "bin"), exist_ok=True)
        with io.open(os.path.join(self.dir, "service.bat"), "w", encoding="cp866") as f:
            f.write('set "LOCAL_VERSION=2.0.0"\r\n')
        with io.open(os.path.join(self.dir, "bin", "winws2.exe"), "wb") as f:
            f.write(b"MZ")
        self.assertEqual(zapret.verify_staged(self.dir, "general (ALT11).bat", "off", "2.0.0"), (True, ""))

        bad_dir = tempfile.mkdtemp(dir=S.TMP)
        with io.open(os.path.join(bad_dir, "service.bat"), "w", encoding="cp866") as f:
            f.write('set "LOCAL_VERSION=9.0.0"\r\n')
        with io.open(os.path.join(bad_dir, "general.bat"), "w", encoding="utf-8") as f:
            f.write('start "z" "%BIN%winws99.exe" --unknown=%Foo%\r\n')
        ok, msg = zapret.verify_staged(bad_dir, "general.bat", "off", "9.0.0")
        self.assertFalse(ok)
        self.assertIn("пока не поддерживается приложением", msg)


class Encoding(unittest.TestCase):
    def test_decode_oem_cp866(self):
        # «Беспроводная сеть» так, как её отдаёт русская консоль
        raw = "Беспроводная сеть".encode("cp866")
        orig = shell.oem_codepage
        shell.oem_codepage = lambda: "cp866"
        try:
            self.assertEqual(shell.decode_oem(raw), "Беспроводная сеть")
        finally:
            shell.oem_codepage = orig

    def test_decode_oem_unknown_codepage_falls_back(self):
        orig = shell.oem_codepage
        shell.oem_codepage = lambda: "cp-нет-такой"
        try:
            self.assertEqual(shell.decode_oem("Отмена".encode("cp866")), "Отмена")
        finally:
            shell.oem_codepage = orig

    def test_ps_prefix_sets_utf8_without_bom(self):
        self.assertIn("UTF8Encoding $false", shell.PS_UTF8)
        self.assertEqual(shell.decode_oem(b""), "")


if __name__ == "__main__":
    unittest.main()

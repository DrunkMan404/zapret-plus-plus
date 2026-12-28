# -*- coding: utf-8 -*-
"""build.ps1: в exe не должно попадать лишнее (-CheckOnly), подпись необязательна;
release-sums.ps1 даёт файл, который понимает updater.parse_sums."""

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

import support as S  # noqa: F401  - первым

import updater

PS = shutil.which("powershell") or shutil.which("pwsh")
APP = S.APP


def make_app(extra=None):
    """Копия build.ps1 + static/helpers/payload во временной папке."""
    root = tempfile.mkdtemp(prefix="zpp-build-")
    app = os.path.join(root, "app")
    os.makedirs(app)
    shutil.copy(os.path.join(APP, "build.ps1"), app)
    shutil.copy(os.path.join(APP, "archives.sha256"), app)
    for d in ("static", "helpers", "payload"):
        src = os.path.join(APP, d)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(app, d),
                            ignore=shutil.ignore_patterns("*.zip", "update.key", "profiles.json"))
        else:
            os.makedirs(os.path.join(app, d))
    for rel, text in (extra or {}).items():
        path = os.path.join(app, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return app


def check(app, env=None):
    e = dict(os.environ)
    e.pop("ZAPRETPP_ALLOW_BUNDLED_PROFILES", None)
    e.update(env or {})
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        os.path.join(app, "build.ps1"), "-CheckOnly"],
                       capture_output=True, env=e, timeout=120)
    return r.returncode, r.stdout.decode("cp866", "replace") + r.stderr.decode("cp866", "replace")


FAKE_UUID = "11111111-2222-3333-4444-555555555555"


@unittest.skipUnless(PS, "нет PowerShell")
class BundleCheckTest(unittest.TestCase):
    def test_real_tree_is_clean(self):
        code, out = check(APP)
        self.assertEqual(code, 0, out)

    def test_clean_copy_passes(self):
        code, out = check(make_app())
        self.assertEqual(code, 0, out)

    def test_profiles_json_in_payload_refused(self):
        app = make_app({"payload/profiles.json": "{}"})
        code, out = check(app)
        self.assertEqual(code, 1)
        self.assertIn("payload\\profiles.json", out)

    def test_legacy_switch_cannot_allow_profiles(self):
        app = make_app({"payload/profiles.json": "{}"})
        code, out = check(app, {"ZAPRETPP_ALLOW_BUNDLED_PROFILES": "1"})
        self.assertEqual(code, 1, out)

    def test_unexpected_payload_files_refused(self):
        for name in ("update-token.txt", "config.json", "key.pfx", ".env"):
            app = make_app({"payload/" + name: "x"})
            code, out = check(app)
            self.assertEqual(code, 1, name)
            self.assertIn("payload\\" + name, out)

    def test_real_link_in_static_refused(self):
        app = make_app({"static/app.js": 'const l = "vless://%s@203.0.113.1:443";' % FAKE_UUID})
        code, out = check(app)
        self.assertEqual(code, 1)
        self.assertIn("static\\app.js", out)

    def test_classic_token_refused_anywhere(self):
        app = make_app({"helpers/autopick.ps1": "$t = 'ghp_" + "a" * 30 + "'"})
        code, out = check(app)
        self.assertEqual(code, 1)
        self.assertIn("helpers\\autopick.ps1", out)

    def test_fine_grained_token_outside_update_key_refused(self):
        app = make_app({"static/ui.js": "x = 'github_pat_" + "A1b2" * 10 + "'"})
        self.assertEqual(check(app)[0], 1)

    def test_private_key_refused(self):
        app = make_app({"payload/xray-version.txt": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc"})
        self.assertEqual(check(app)[0], 1)

    def test_legacy_update_key_refused(self):
        for path in ("payload/update.key", "helpers/update.key", "static/update.key"):
            code, out = check(make_app({path: "local-only"}))
            self.assertEqual(code, 1, out)
            self.assertIn("update.key", out)

    def test_nested_data_refused(self):
        self.assertEqual(check(make_app({"payload/extra/profiles.json": "{}"}))[0], 1)

    def test_unverified_archives_refused(self):
        app = make_app({"payload/xray-core.zip": "x", "payload/zapret.zip": "y"})
        self.assertEqual(check(app)[0], 1)


class BuildScriptTextTest(unittest.TestCase):
    """Подпись необязательна и не создаёт сертификатов: смотрим, как написан скрипт."""

    def setUp(self):
        with open(os.path.join(APP, "build.ps1"), encoding="utf-8-sig") as f:
            self.text = f.read()

    def test_signing_is_optional_and_env_driven(self):
        for name in ("ZAPRETPP_SIGN_PFX", "ZAPRETPP_SIGN_THUMBPRINT", "ZAPRETPP_SIGN_TIMESTAMP"):
            self.assertIn(name, self.text)
        self.assertIn("Подпись не задана", self.text)
        self.assertNotIn("New-SelfSignedCertificate", self.text)
        self.assertNotIn("makecert", self.text.lower())

    def test_signing_failure_stops_build(self):
        i = self.text.index("Set-AuthenticodeSignature")
        tail = self.text[i:i + 1500]
        self.assertIn("exit 1", tail)

    def test_signing_happens_before_copy_to_app(self):
        self.assertLess(self.text.index("Set-AuthenticodeSignature"),
                        self.text.index("Copy-Item $exe $target"))

    def test_password_not_on_command_line(self):
        self.assertNotIn("signtool", self.text.lower())

    def test_never_reads_or_bundles_credentials(self):
        for marker in ("ZAPRETPP_GH_TOKEN", "update-token.txt", "update.key",
                       "ZAPRETPP_ALLOW_BUNDLED_PROFILES"):
            self.assertNotIn(marker, self.text)

    def test_bundle_check_runs_before_python_search(self):
        self.assertLess(self.text.index("Test-BundleSecrets"), self.text.index("Find-Python\n$python")
                        if "Find-Python\n$python" in self.text else self.text.index("$python = Find-Python"))

    def test_encoding_has_bom(self):
        with open(os.path.join(APP, "build.ps1"), "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf", "PowerShell 5.1 без BOM ломает кириллицу")
        with open(os.path.join(APP, "release-sums.ps1"), "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf")


@unittest.skipUnless(PS, "нет PowerShell")
class ReleaseSumsTest(unittest.TestCase):
    def test_sums_file_is_understood_by_updater(self):
        root = tempfile.mkdtemp(prefix="zpp-sums-")
        app = os.path.join(root, "app")
        rel = os.path.join(app, "release")
        os.makedirs(rel)
        shutil.copy(os.path.join(APP, "release-sums.ps1"), app)
        blobs = {"ZapretPlusPlus-1.2.3-full.exe": b"MZfull", "ZapretPlusPlus-1.2.3-lite.exe": b"MZlite"}
        for name, data in blobs.items():
            with open(os.path.join(rel, name), "wb") as f:
                f.write(data)
        with open(os.path.join(rel, "other.txt"), "wb") as f:
            f.write(b"x")
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(app, "release-sums.ps1")], capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(rel, "SHA256SUMS"), "rb") as f:
            raw = f.read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", raw)
        sums = updater.parse_sums(raw.decode("utf-8"))
        self.assertEqual(sums, {n: hashlib.sha256(d).hexdigest() for n, d in blobs.items()})

    def test_empty_release_dir_fails(self):
        root = tempfile.mkdtemp(prefix="zpp-sums-")
        app = os.path.join(root, "app")
        os.makedirs(os.path.join(app, "release"))
        shutil.copy(os.path.join(APP, "release-sums.ps1"), app)
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(app, "release-sums.ps1")], capture_output=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)


@unittest.skipUnless(PS, "нет PowerShell")
class ParseTest(unittest.TestCase):
    def test_scripts_parse_without_errors(self):
        """Синтаксис ветки подписи в обычном прогоне не исполняется - хотя бы разбираем."""
        for name in ("build.ps1", "release-sums.ps1"):
            cmd = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                   "'%s', [ref]$null, [ref]$e); if ($e) { $e | ForEach-Object { $_.Message }; exit 1 }"
                   % os.path.join(APP, name).replace("'", "''"))
            r = subprocess.run([PS, "-NoProfile", "-Command", cmd], capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 0, name + ": " + r.stdout.decode("cp866", "replace"))


if __name__ == "__main__":
    unittest.main()

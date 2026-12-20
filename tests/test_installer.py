"""설치판(Inno Setup) 스크립트와 릴리스 워크플로가 약속한 값을 지키는지 본다. 설치는 하지 않는다."""
import os
from pathlib import Path
import re
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def iss_text():
    raw = (ROOT / "installer.iss").read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise AssertionError("installer.iss 는 UTF-8(BOM)이어야 한글이 안 깨진다")
    return raw.decode("utf-8-sig")


def defines(section):
    return dict(re.findall(r'#define\s+(\w+)\s+"([^"]*)"', section))


def prod_defines():
    return defines(iss_text().split("#else", 1)[1].split("#endif", 1)[0])


def test_defines():
    return defines(iss_text().split("#ifdef TestBuild", 1)[1].split("#else", 1)[0])


def shared_defines():
    return dict(re.findall(r'^#define\s+(\w+)\s+"([^"]*)"', iss_text(), re.M))


class InstallerTest(unittest.TestCase):
    def test_identity_is_fixed_and_korean(self):
        prod, test, shared = prod_defines(), test_defines(), shared_defines()
        self.assertEqual(prod["MyAppId"], "{{E5C2A9F1-3B7D-4C8E-9A16-2D7F4B8C1E63}")
        self.assertNotEqual(test["MyAppId"], prod["MyAppId"])
        self.assertEqual(prod["MyAppName"], "싹싹곡분석")
        self.assertNotEqual(test["MyAppName"], prod["MyAppName"])
        self.assertIn("시험", test["MyAppName"])
        self.assertNotEqual(test["MyDirName"], prod["MyDirName"])
        self.assertNotEqual(test["MyOutputBaseFilename"], prod["MyOutputBaseFilename"])
        self.assertNotEqual(test["MySettingsDirName"], prod["MySettingsDirName"])
        self.assertEqual(prod["MyOutputBaseFilename"], "SsakSsakChordAnalyzer-Setup")
        self.assertEqual(prod["MyAppUserModelID"], "SsakKimchi.ChordAnalyzer")
        self.assertEqual(shared["MyAppExeName"], "SsakSsakChordAnalyzer.exe")
        version = re.search(r'APP_VERSION = "([^"]+)"', read("version.py"))[1]
        self.assertEqual(shared["MyAppVersion"], version)
        verify = read(".github/workflows/release.yml").split("Verify tag matches", 1)[1].split("- name:", 1)[0]
        self.assertIn("installer.iss", verify)
        self.assertIn("MyAppVersion", verify)

    def test_per_user_korean_shortcuts_and_settings_kept_by_default(self):
        text = iss_text()
        self.assertIn("PrivilegesRequired=lowest", text)
        self.assertNotIn("PrivilegesRequiredOverridesAllowed", text)
        self.assertIn("DefaultDirName={autopf}\\{#MyDirName}", text)
        self.assertIn('Name: "korean"; MessagesFile: "compiler:Languages\\Korean.isl"', text)
        self.assertIn("AppName={#MyAppName}", text)
        self.assertIn("UninstallDisplayName={#MyAppName}", text)
        self.assertIn("VersionInfoProductName={#MyAppName}", text)
        self.assertIn("VersionInfoDescription={#MyAppName} 설치", text)
        self.assertIn('Name: "{autoprograms}\\{#MyAppName}"', text)
        self.assertIn('Name: "{autodesktop}\\{#MyAppName}"', text)
        self.assertIn('AppUserModelID: "{#MyAppUserModelID}"', text)
        self.assertEqual(prod_defines()["MySettingsDirName"], "SsakSsakChordAnalyzer")
        self.assertNotIn("UninstallDelete", text)
        self.assertIn("MB_DEFBUTTON2", text)
        self.assertIn("MB_YESNO", text)
        self.assertIn("if not UninstallSilent then", text)
        self.assertIn("DeleteUserData := False;", text)
        self.assertIn("DelTree(ExpandConstant('{localappdata}\\{#MySettingsDirName}'), True, True, True);", text)

    def test_license_and_source_notice_files_are_installed(self):
        text = iss_text()
        files = text.split("[Files]", 1)[1].split("[Icons]", 1)[0]
        for entry in ('Source: "dist\\{#MyAppExeName}"', 'Source: "LICENSE"', 'Source: "THIRD_PARTY_LICENSES.md"',
                      'Source: "README.md"', 'Source: "dist\\THIRD_PARTY_LICENSES_FULL.txt"',
                      'Source: "licenses\\*"', 'Source: "fonts\\LICENSE"',
                      'Source: "assets\\brand\\LUCIDE-LICENSE.txt"'):
            self.assertIn(entry, files, entry)
        for rel in ("LICENSE", "THIRD_PARTY_LICENSES.md", "README.md", "fonts/LICENSE",
                    "assets/brand/LUCIDE-LICENSE.txt", "licenses/AUDIO-LIBRARIES.txt",
                    "licenses/PYTHON-INCORPORATED.txt", "licenses/PYTHON-WINDOWS.txt"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        workflow = read(".github/workflows/release.yml")
        self.assertLess(workflow.index("scripts/collect_licenses.py"), workflow.index("ISCC.exe"))

    def test_running_app_inside_install_dir_is_stopped_before_overwrite(self):
        code = iss_text().split("[Code]", 1)[1]
        self.assertIn("function PrepareToInstall(var NeedsRestart: Boolean): String;", code)
        self.assertIn("Get-Process -Name ''SsakSsakChordAnalyzer''", code)
        self.assertIn("StartsWith($d, [StringComparison]::OrdinalIgnoreCase)", code)
        self.assertIn("Stop-Process -Force", code)
        self.assertIn("AppDir := ExpandConstant('{app}');", code)
        self.assertIn("Flags: nowait postinstall skipifsilent", iss_text())

    def test_update_product_name_matches_exe_and_signing(self):
        info = read("version_info.txt")
        fields = dict(re.findall(r"StringStruct\('([^']+)','([^']+)'\)", info))
        workflow = read(".github/workflows/release.yml")
        product = re.search(r'-Product "([^"]+)"', workflow)[1]
        self.assertEqual(fields["ProductName"], product)
        self.assertEqual(fields["ProductName"], "싹싹곡분석")
        self.assertEqual(fields["InternalName"], "싹싹곡분석")
        self.assertIn('"SsakSsakChordAnalyzer.exe", "portable", ui_kit.APP_NAME', read("gui.py"))
        self.assertIn('APP_USER_MODEL_ID = "SsakKimchi.ChordAnalyzer"', read("ui_kit.py"))

    def test_release_workflow_builds_installer_and_lists_it(self):
        workflow = read(".github/workflows/release.yml")
        self.assertIn("choco install innosetup --version=6.7.1", workflow)
        self.assertIn('ISCC.exe" installer.iss', workflow)
        self.assertLess(workflow.index("Build exe"), workflow.index("Build installer"))
        self.assertLess(workflow.index("Build installer"), workflow.index("sign_release.ps1"))
        self.assertLess(workflow.index("sign_release.ps1"), workflow.index("Write SHA256SUMS"))
        checksums = workflow.split("Write SHA256SUMS", 1)[1].split("- name:", 1)[0]
        self.assertIn("dist/SsakSsakChordAnalyzer.exe", checksums)
        self.assertIn("dist/SsakSsakChordAnalyzer-Setup.exe", checksums)
        self.assertIn("THIRD_PARTY_LICENSES_FULL.txt", checksums)
        publish = workflow.split("gh release create", 1)[1]
        self.assertIn('"dist/SsakSsakChordAnalyzer.exe"', publish)
        self.assertIn('"dist/SsakSsakChordAnalyzer-Setup.exe"', publish)
        self.assertIn("dist/SsakSsakChordAnalyzer-Setup.exe", workflow.split("Upload build for inspection", 1)[1].split("Publish release", 1)[0])
        self.assertIn('"ssakssak-chord-analyzer", "SsakSsakChordAnalyzer.exe", "portable"', read("gui.py"))

    def test_settings_folder_does_not_depend_on_install_location(self):
        import sys
        import types
        env = {k: v for k, v in os.environ.items() if k != "SSAK_CHORD_CONFIG_DIR"}
        env["LOCALAPPDATA"] = str(ROOT / "fake-local")
        with mock.patch.dict(sys.modules, {"analyze": types.ModuleType("analyze")}), \
                mock.patch.dict(os.environ, env, clear=True):
            import gui
            self.assertEqual(gui.default_config_dir().name, "SsakSsakChordAnalyzer")


if __name__ == "__main__":
    unittest.main()

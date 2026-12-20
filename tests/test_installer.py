"""설치판(Inno Setup) 스크립트와 릴리스 워크플로가 약속한 값을 지키는지 본다. 설치는 하지 않는다."""
import os
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
COMMON_NAME = "installer_common.iss"
SIGN_ADAPTER = "tools/inno_sign.ps1"


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def iss_text():
    raw = (ROOT / "installer.iss").read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise AssertionError("installer.iss 는 UTF-8(BOM)이어야 한글이 안 깨진다")
    return raw.decode("utf-8-sig")


def common_text():
    raw = (ROOT / COMMON_NAME).read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise AssertionError("installer_common.iss 는 UTF-8(BOM)이어야 한글이 안 깨진다")
    return raw.decode("utf-8-sig")


def full_text():
    return iss_text() + "\n" + common_text()


def defines(section):
    return dict(re.findall(r'#define\s+(\w+)\s+"([^"]*)"', section))


def prod_defines():
    return defines(iss_text().split("#else", 1)[1].split("#endif", 1)[0])


def test_defines():
    return defines(iss_text().split("#ifdef TestBuild", 1)[1].split("#else", 1)[0])


def shared_defines():
    return dict(re.findall(r'^#define\s+(\w+)\s+"([^"]*)"', iss_text(), re.M))


def sibling_copies(rel):
    copies = []
    for path in ROOT.parent.glob(f"*/{rel}"):
        if path.resolve() != (ROOT / rel).resolve() and path.is_file():
            copies.append(path)
    common = ROOT.parent / "공용" / rel
    if common.is_file() and common.resolve() != (ROOT / rel).resolve():
        copies.append(common)
    return copies


def import_gui():
    fake_analyze = types.ModuleType("analyze")
    with mock.patch.dict(sys.modules, {"analyze": fake_analyze}):
        import gui
    return gui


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
        text = full_text()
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
        self.assertIn("DelTree(Dir, True, True, True)", text)

    def test_uninstall_confirmation_mentions_portable_and_reports_delete_failure(self):
        text = full_text()
        self.assertIn("무설치판의 설정과 {#MyDataName}도 함께 삭제됩니다", text)
        self.assertIn("아니요(기본)를 선택하면 설정과 {#MyDataName}을 남겨 두어", text)
        self.assertIn("PathStartsWith(Dir, AddBackslash(Base), True)", text)
        self.assertIn("if Dir = '' then", text)
        self.assertIn("not DelTree(Dir, True, True, True)", text)
        self.assertIn("설정 폴더를 모두 지우지 못했습니다", text)

    def test_license_and_source_notice_files_are_installed(self):
        text = iss_text()
        files = text.split("[Files]", 1)[1]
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

    def test_installer_closes_only_the_exact_exe_gracefully_without_path_in_command(self):
        code = common_text()
        self.assertIn("function PrepareToInstall(var NeedsRestart: Boolean): String;", code)
        self.assertIn("function RunCloseScript(const AppDir: String; var ResultCode: Integer): Boolean;", code)
        self.assertIn("$dir = $PWD.ProviderPath", code)
        self.assertIn("Join-Path $dir ''{#MyAppExeName}''", code)
        self.assertIn("Exec(PsExe, Params, AppDir, SW_HIDE, ewWaitUntilTerminated, ResultCode)", code)
        self.assertNotIn("EscapedDir", code)
        self.assertNotIn("StringChangeEx", code)
        self.assertNotIn("GetFullPath('''", code)
        self.assertIn("[string]::Equals([IO.Path]::GetFullPath($_.Path), $exe, [StringComparison]::OrdinalIgnoreCase)", code)
        self.assertNotIn("StartsWith($d", code)
        self.assertNotIn("Stop-Process", code)
        self.assertNotIn("-Force", code)
        self.assertIn("CloseMainWindow()", code)
        self.assertIn("WaitForExit(20000)", code)
        self.assertIn("Launched := RunCloseScript(AppDir, ResultCode);", code)
        self.assertIn("if Launched and (ResultCode = 0) then", code)
        self.assertIn("if Launched and (ResultCode = 2) then", code)
        self.assertIn("앱을 닫은 뒤 다시 설치해 주세요.", code)
        self.assertIn("Flags: nowait postinstall skipifsilent", full_text())

    def test_installer_refuses_folders_with_user_files_and_keeps_ownership_check(self):
        code = common_text()
        self.assertIn("function CheckInstallDir(const Dir: String): String;", code)
        self.assertIn("function DirHasEntries(const Dir: String): Boolean;", code)
        self.assertIn("function InstalledByUs(const Dir: String): Boolean;", code)
        self.assertIn("RegQueryStringValue(HKEY_CURRENT_USER, Key, 'InstallLocation', Value)", code)
        self.assertIn("RegQueryStringValue(HKEY_CURRENT_USER, Key, 'UninstallString', Value)", code)
        self.assertIn("PathSame(NormalizedDir(Value), NormalizedDir(Dir))", code)
        self.assertIn("DirExists(Dir) and DirHasEntries(Dir) and (not InstalledByUs(Dir))", code)
        self.assertIn("새 폴더를 선택해 주세요.", code)
        self.assertIn("function NextButtonClick(CurPageID: Integer): Boolean;", code)
        self.assertIn("if CurPageID = wpSelectDir then", code)
        self.assertIn("WizardForm.DirEdit.Text", code)
        self.assertIn("Problem := CheckInstallDir(AppDir);", code)

    def test_uninstall_lookup_key_matches_registered_key(self):
        text = iss_text()
        code = common_text()
        self.assertIn("AppId={#MyAppId}", full_text())
        self.assertIn("function UninstallRegistryKey: String;", code)
        self.assertIn("ExpandConstant('{#MyAppId}_is1')", code)
        self.assertIn("Key := UninstallRegistryKey;", code)
        self.assertNotIn("Uninstall\\{#MyAppId}_is1'", code)
        for defines in (prod_defines(), test_defines()):
            expanded = defines["MyAppId"].replace("{{", "{", 1)
            self.assertEqual((defines["MyAppId"] + "_is1").replace("{{", "{", 1), expanded + "_is1")
            self.assertTrue(expanded.startswith("{") and not expanded.startswith("{{"))
        self.assertNotEqual(prod_defines()["MyAppId"], test_defines()["MyAppId"])

    def test_installer_app_id_matches_registry_lookup(self):
        gui = import_gui()
        expanded = prod_defines()["MyAppId"].replace("{{", "{", 1)
        self.assertEqual(gui.INSTALLER_APP_ID, expanded)
        self.assertEqual(gui.UNINSTALL_REGISTRY_KEY,
                         "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + expanded + "_is1")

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

    def test_signing_happens_before_installer_and_verifies_bundled_app_and_uninstaller(self):
        workflow = read(".github/workflows/release.yml")
        common = common_text()
        self.assertIn("Sign and verify app executable", workflow)
        self.assertLess(workflow.index("Sign and verify app executable"), workflow.index("Build installer"))
        self.assertLess(workflow.index("Build installer"), workflow.index("Verify signed installer and bundled app"))
        sign_app = workflow.split("Sign and verify app executable", 1)[1].split("- name:", 1)[0]
        self.assertIn('./tools/sign_release.ps1 -Artifact "dist/SsakSsakChordAnalyzer.exe"', sign_app)
        self.assertIn("app_sha256", sign_app)
        build = workflow.split("Build installer", 1)[1].split("- name:", 1)[0]
        self.assertIn("/DSigned=1", build)
        self.assertIn("/Sssak=", build)
        self.assertIn("tools\\inno_sign.ps1", build)
        verify = workflow.split("Verify signed installer and bundled app", 1)[1].split("- name:", 1)[0]
        self.assertIn('-Artifact "dist/SsakSsakChordAnalyzer-Setup.exe"', verify)
        self.assertIn("-VerifyOnly", verify)
        self.assertIn("dist/SsakSsakChordAnalyzer.exe", verify)
        self.assertIn("APP_SHA256", verify)
        self.assertIn("#ifdef Signed", common)
        self.assertIn("SignTool=ssak", common)
        self.assertIn("SignedUninstaller=yes", common)
        adapter = read(SIGN_ADAPTER)
        self.assertIn("sign_release.ps1", adapter)
        self.assertIn("SSAK_SIGN_PRODUCT", adapter)
        self.assertIn("SSAK_SIGN_VERSION", adapter)

    def test_release_workflow_builds_installer_and_lists_it(self):
        workflow = read(".github/workflows/release.yml")
        self.assertNotIn("choco install innosetup", workflow)
        self.assertIn("innosetup-6.7.1.exe", workflow)
        self.assertIn("4d11e8050b6185e0d49bd9e8cc661a7a59f44959a621d31d11033124c4e8a7b0", workflow)
        self.assertIn("Inno Setup 6\\ISCC.exe", workflow)
        self.assertLess(workflow.index("Build exe"), workflow.index("Build installer"))
        self.assertLess(workflow.index("Build installer"), workflow.index("Verify signed installer and bundled app"))
        self.assertLess(workflow.index("Verify signed installer and bundled app"), workflow.index("Write SHA256SUMS"))
        checksums = workflow.split("Write SHA256SUMS", 1)[1].split("- name:", 1)[0]
        self.assertIn("dist/SsakSsakChordAnalyzer.exe", checksums)
        self.assertIn("dist/SsakSsakChordAnalyzer-Setup.exe", checksums)
        self.assertIn("THIRD_PARTY_LICENSES_FULL.txt", checksums)
        publish = workflow.split("gh release create", 1)[1]
        self.assertIn('"dist/SsakSsakChordAnalyzer.exe"', publish)
        self.assertIn('"dist/SsakSsakChordAnalyzer-Setup.exe"', publish)
        self.assertIn("dist/SsakSsakChordAnalyzer-Setup.exe", workflow.split("Upload build for inspection", 1)[1].split("Publish release", 1)[0])
        self.assertIn('"ssakssak-chord-analyzer", "SsakSsakChordAnalyzer.exe", "portable"', read("gui.py"))

    def test_release_workflow_limits_permissions_and_pins_tools(self):
        workflow = read(".github/workflows/release.yml")
        self.assertEqual(workflow.count("\npermissions:\n  contents: read\n"), 1)
        build = workflow.split("  build:\n", 1)[1].split("  publish:\n", 1)[0]
        publish = workflow.split("  publish:\n", 1)[1]
        self.assertIn("permissions:\n      contents: read", build)
        self.assertIn("permissions:\n      contents: write", publish)
        self.assertNotIn("contents: write", build)
        self.assertIn("needs: build", publish)
        actions = [line.strip() for line in workflow.splitlines() if re.match(r"\s*-?\s*uses:", line)]
        self.assertTrue(actions)
        for line in actions:
            self.assertRegex(line, r"@[0-9a-f]{40}\b")
        self.assertNotIn("${{ github.ref_name }}", workflow)
        self.assertIn("$env:GITHUB_REF_NAME", workflow)
        sign_step = workflow.split("- name: Sign and verify app executable", 1)[1].split("- name:", 1)[0]
        self.assertIn("if: startsWith(github.ref, 'refs/tags/')", sign_step)
        build_step = workflow.split("- name: Build installer", 1)[1].split("- name:", 1)[0]
        self.assertIn("startsWith(github.ref, 'refs/tags/') && secrets.SSAK_SIGN_PFX || ''", build_step)
        self.assertIn("startsWith(github.ref, 'refs/tags/') && secrets.SSAK_SIGN_PASSWORD || ''", build_step)
        shared = workflow.split("Verify shared installer files match sibling repository", 1)[1].split("- uses:", 1)[0]
        self.assertIn("if: startsWith(github.ref, 'refs/tags/')", shared)
        self.assertIn("raw.githubusercontent.com/gyqls051-arch/ssakssak-mouse-macro/main/installer_common.iss", shared)
        self.assertIn("raw.githubusercontent.com/gyqls051-arch/ssakssak-mouse-macro/main/tools/inno_sign.ps1", shared)

    def test_installer_common_fragment_is_included_and_matches_other_app(self):
        self.assertIn('#include "installer_common.iss"', iss_text())
        copies = sibling_copies(COMMON_NAME)
        if not copies:
            self.skipTest("다른 앱 저장소의 installer_common.iss 가 없는 환경 (CI)")
        for other in copies:
            self.assertEqual(other.read_bytes(), (ROOT / COMMON_NAME).read_bytes(), str(other))
        for other in sibling_copies(SIGN_ADAPTER):
            self.assertEqual(other.read_bytes(), (ROOT / SIGN_ADAPTER).read_bytes(), str(other))

    def test_update_config_uses_setup_for_installed_and_exe_for_portable(self):
        gui = import_gui()
        portable = gui.update_config(installed=False)
        self.assertEqual((portable.mode, portable.asset, portable.target_name),
                         ("portable", "SsakSsakChordAnalyzer.exe", ""))
        installed = gui.update_config(installed=True)
        self.assertEqual((installed.mode, installed.asset, installed.target_name),
                         ("inno", "SsakSsakChordAnalyzer-Setup.exe", "SsakSsakChordAnalyzer.exe"))
        self.assertEqual(installed.product, "싹싹곡분석")
        release = {"tag_name": "v1.0.4", "draft": False, "prerelease": False, "assets": [
            {"name": "SsakSsakChordAnalyzer-Setup.exe", "size": 100,
             "browser_download_url": "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/download/v1.0.4/SsakSsakChordAnalyzer-Setup.exe",
             "digest": "sha256:" + "a" * 64},
            {"name": "SsakSsakChordAnalyzer.exe", "size": 100,
             "browser_download_url": "https://github.com/gyqls051-arch/ssakssak-chord-analyzer/releases/download/v1.0.4/SsakSsakChordAnalyzer.exe",
             "digest": "sha256:" + "a" * 64},
        ]}
        import ssak_installer
        self.assertEqual(ssak_installer.select_asset(installed, "1.0.4", release)["name"],
                         "SsakSsakChordAnalyzer-Setup.exe")
        self.assertEqual(ssak_installer.select_asset(portable, "1.0.4", release)["name"],
                         "SsakSsakChordAnalyzer.exe")

    def test_installed_build_detection_requires_matching_app_uninstall_registration(self):
        gui = import_gui()
        self.assertEqual(gui._uninstall_dir_from_value('"C:\\Apps\\Chord\\unins001.exe"'), "C:\\Apps\\Chord")
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            exe = folder / "SsakSsakChordAnalyzer.exe"
            exe.write_bytes(b"MZ")
            (folder / "unins000.exe").write_bytes(b"MZ")
            other = folder / "other"
            other.mkdir()
            with mock.patch.object(gui.sys, "frozen", True, create=True):
                with mock.patch.object(gui, "_installed_dirs_from_registry", return_value=[]):
                    self.assertFalse(gui.is_installed_build(exe))
                with mock.patch.object(gui, "_installed_dirs_from_registry", return_value=[str(other)]):
                    self.assertFalse(gui.is_installed_build(exe))
                with mock.patch.object(gui, "_installed_dirs_from_registry", return_value=[str(folder)]):
                    self.assertTrue(gui.is_installed_build(exe))
                with mock.patch.object(gui, "_installed_dirs_from_registry", return_value=[str(folder) + "\\"]):
                    self.assertTrue(gui.is_installed_build(exe))
            with mock.patch.object(gui.sys, "frozen", False, create=True):
                with mock.patch.object(gui, "_installed_dirs_from_registry", return_value=[str(folder)]):
                    self.assertFalse(gui.is_installed_build(exe))

    def test_release_notes_tell_installed_and_portable_users_which_file_to_get(self):
        notes = read("RELEASE_NOTES.md")
        self.assertIn("SsakSsakChordAnalyzer-Setup.exe", notes)
        self.assertIn("SsakSsakChordAnalyzer.exe", notes)
        self.assertIn("설치판", notes)
        self.assertIn("무설치판", notes)

    def test_settings_folder_does_not_depend_on_install_location(self):
        env = {k: v for k, v in os.environ.items() if k != "SSAK_CHORD_CONFIG_DIR"}
        env["LOCALAPPDATA"] = str(ROOT / "fake-local")
        with mock.patch.dict(sys.modules, {"analyze": types.ModuleType("analyze")}), \
                mock.patch.dict(os.environ, env, clear=True):
            import gui
            self.assertEqual(gui.default_config_dir().name, "SsakSsakChordAnalyzer")


if __name__ == "__main__":
    unittest.main()

"""서명 도구(scripts/publisher_sign.py) 시험. 진짜 열쇠는 만들지도 읽지도 않고, 시험마다 임시 폴더에 만든 시험용 열쇠만 쓴다.

검토(REVIEW.md)가 짚은 것: GitHub 가 매일 다시 서명하는 방식·비밀값에 둔 개인키·오너가 확인하지 않은 파일을 서명하는 길.
고친 방식(오너 PC 에서 릴리스 때 한 번, 1년, 크기·SHA256 직접 입력, DPAPI 열쇠 파일)을 여기서 못 박는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import publisher_sign as ps  # noqa: E402
try:
    from app import publisher_update as pu  # noqa: E402
except ImportError:  # 모듈을 폴더 바로 아래에 둔 앱
    import publisher_update as pu  # noqa: E402

SOURCE = "b" * 40
MB = 1024 * 1024
needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI 는 Windows 전용")


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(pu, "MIN_SIZE", 1024)
    monkeypatch.setattr(ps.pu, "MIN_SIZE", 1024)


def setup_file(tmp_path, size=4096, name="SsakSsakChordAnalyzer-Setup.exe"):
    path = tmp_path / name
    path.write_bytes(b"MZ" + b"q" * (size - 2))
    return path


def values(path):
    data = Path(path).read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


def temp_key(tmp_path, monkeypatch):
    """임시 폴더(저장소 밖)에 시험용 열쇠 파일을 만든다. 진짜 열쇠 경로는 건드리지 않는다."""
    path = tmp_path / "keys" / "test.key.dpapi"
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert ps.main(["keygen", "--key-file", str(path)]) == 0
    return path


# ---------------------------------------------------------------- 만드는 값

def test_tool_output_is_accepted_by_the_app_check(tmp_path):
    key, pub = ps.new_keypair()
    size, digest = values(setup_file(tmp_path))
    manifest = ps.make_manifest("1.2.0", size, digest, SOURCE, key, now=1_800_000_000)
    release = pu.verify_manifest(manifest, "1.1.0", public_key=pub, now=1_800_000_100)
    assert release.version == "1.2.0" and release.size == size and release.sha256 == digest
    with pytest.raises(pu.VerifyError):  # 다른 열쇠로는 거부
        pu.verify_manifest(manifest, "1.1.0", public_key=ps.new_keypair()[1], now=1_800_000_100)


def test_manifest_lasts_one_year_and_the_app_accepts_exactly_that(tmp_path):
    key, pub = ps.new_keypair()
    size, digest = values(setup_file(tmp_path))
    manifest = ps.make_manifest("1.2.0", size, digest, SOURCE, key, now=1_800_000_000)
    body = json.loads(manifest)["payload"]
    assert body["expires"] - body["issued"] == 365 * 86400 <= pu.MAX_LIFETIME
    pu.verify_manifest(manifest, "1.1.0", public_key=pub, now=1_800_000_000 + 364 * 86400)
    with pytest.raises(pu.VerifyError) as exc:
        pu.verify_manifest(manifest, "1.1.0", public_key=pub, now=1_800_000_000 + 366 * 86400)
    assert exc.value.code == "expired"


@pytest.mark.parametrize("kw", [
    {"version": "1.2"}, {"version": "v1.2.0"}, {"source": "xyz"}, {"source": "B" * 40},
    {"sha256": "z" * 64}, {"sha256": "A" * 64}, {"sha256": "a" * 63},
    {"size": 10}, {"size": 500 * MB}, {"size": "4096"}, {"days": 0}, {"days": 366}, {"days": 3650},
])
def test_tool_refuses_odd_inputs(kw):
    key, _ = ps.new_keypair()
    args = {"version": "1.2.0", "size": 4096, "sha256": "a" * 64, "source": SOURCE, "days": 365, **kw}
    with pytest.raises((ValueError, pu.VerifyError)):
        ps.make_manifest(args["version"], args["size"], args["sha256"], args["source"], key, days=args["days"])


def test_signing_never_reads_or_downloads_the_installer_by_itself():
    """make_manifest 에는 설치 파일 경로가 없다: 오너가 넣은 크기·SHA256 만 서명한다."""
    import inspect

    assert list(inspect.signature(ps.make_manifest).parameters)[:4] == ["version", "size", "sha256", "source"]
    text = (ROOT / "scripts" / "publisher_sign.py").read_text(encoding="utf-8")
    for forbidden in ("urllib", "requests", "gh release", "gh secret", "SSAK_SPLIT_UPDATE_KEY", "os.environ[", "environ.get(\"SSAK"):
        assert forbidden not in text, forbidden


@pytest.mark.parametrize("missing", ["--size", "--sha256", "--source", "--version", "--setup"])
def test_sign_command_will_not_run_without_the_owner_checked_values(tmp_path, missing):
    argv = ["sign", "--version", "1.2.0", "--size", "4096", "--sha256", "a" * 64, "--source", SOURCE, "--setup", "x.exe", "--out", str(tmp_path / "s.json")]
    index = argv.index(missing)
    del argv[index:index + 2]
    with pytest.raises(SystemExit) as exc:
        ps.main(argv)
    assert exc.value.code == 2 and not (tmp_path / "s.json").exists()


# ---------------------------------------------------------------- 열쇠 보관: 오너 PC 의 DPAPI 파일 하나

@needs_windows
def test_keygen_stores_the_key_only_as_a_dpapi_file_and_never_prints_it(tmp_path, monkeypatch, capsys):
    path = temp_key(tmp_path, monkeypatch)
    out = capsys.readouterr().out
    key = ps.load_key(path)
    private = key.private_bytes_raw()
    blob = path.read_bytes()
    assert private not in blob and private.hex() not in out and ps.public_hex(key) in out
    assert len(blob) > 40


@needs_windows
def test_keygen_does_not_overwrite_an_existing_key(tmp_path, monkeypatch):
    path = temp_key(tmp_path, monkeypatch)
    before = path.read_bytes()
    assert ps.main(["keygen", "--key-file", str(path)]) == 1
    assert path.read_bytes() == before


def test_key_file_inside_the_repository_is_refused(tmp_path):
    inside = ROOT / "tmp-test-key.dpapi"
    assert ps.main.__name__  # import 확인
    with pytest.raises(ValueError):
        ps._refuse_inside_repo(inside)
    ps._refuse_inside_repo(tmp_path / "ok.dpapi")
    assert not inside.exists()


@needs_windows
def test_keygen_fills_only_an_empty_public_key(tmp_path, capsys):
    src = tmp_path / "update_product.py"
    src.write_text('X = 1\nPUBLIC_KEY = ""\nY = 2\n', encoding="utf-8")
    key_file = tmp_path / "k" / "a.dpapi"
    assert ps.main(["keygen", "--key-file", str(key_file), "--patch", str(src)]) == 0
    filled = [line for line in src.read_text().splitlines() if line.startswith("PUBLIC_KEY")][0]
    pub = filled.split('"')[1]
    assert len(pub) == 64 and pub in capsys.readouterr().out
    assert ps.main(["keygen", "--key-file", str(tmp_path / "k" / "b.dpapi"), "--patch", str(src)]) == 1  # 이미 채워져 있다
    assert pub in src.read_text() and not (tmp_path / "k" / "b.dpapi").exists()  # 열쇠도 만들지 않는다


# ---------------------------------------------------------------- sign 명령

@needs_windows
def test_sign_command_writes_a_channel_file_the_app_accepts(tmp_path, monkeypatch, capsys):
    key_file = temp_key(tmp_path, monkeypatch)
    pub = ps.public_hex(ps.load_key(key_file))
    monkeypatch.setattr(ps.pu, "PUBLIC_KEY", pub)
    setup = setup_file(tmp_path)
    size, digest = values(setup)
    monkeypatch.setattr(ps, "tag_commit", lambda version, repo=ps.ROOT: SOURCE)
    monkeypatch.setattr(ps, "verify_attestation", lambda *a, **k: None)
    out = tmp_path / "updates" / "stable.json"
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size), "--sha256", digest,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 0
    release = pu.verify_manifest(pu.canonical(json.loads(out.read_text())), "1.1.0", public_key=pub)
    assert release.version == "1.2.0" and release.size == size and release.sha256 == digest
    shown = capsys.readouterr().out
    assert ps.load_key(key_file).private_bytes_raw().hex() not in shown and "만료" in shown


@needs_windows
def test_sign_refuses_when_the_downloaded_file_differs_from_the_values_given(tmp_path, monkeypatch):
    key_file = temp_key(tmp_path, monkeypatch)
    monkeypatch.setattr(ps, "tag_commit", lambda version, repo=ps.ROOT: SOURCE)
    monkeypatch.setattr(ps, "verify_attestation", lambda *a, **k: None)
    setup = setup_file(tmp_path)
    size, digest = values(setup)
    out = tmp_path / "s.json"
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size + 1), "--sha256", digest,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 1
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size), "--sha256", "c" * 64,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 1
    assert not out.exists()


@needs_windows
@pytest.mark.parametrize("tag", [None, "c" * 40])
def test_sign_refuses_a_source_that_is_not_the_release_tag_commit(tmp_path, monkeypatch, tag):
    """검토가 짚은 '옮겨진 태그' 방어: 서명하는 커밋은 오너 PC 에 있는 v{버전} 태그의 커밋과 같아야 한다."""
    key_file = temp_key(tmp_path, monkeypatch)
    monkeypatch.setattr(ps, "tag_commit", lambda version, repo=ps.ROOT: tag)
    monkeypatch.setattr(ps, "verify_attestation", lambda *a, **k: None)
    setup = setup_file(tmp_path)
    size, digest = values(setup)
    out = tmp_path / "s.json"
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size), "--sha256", digest,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 1 and not out.exists()


@needs_windows
def test_sign_refuses_a_key_that_does_not_match_the_public_key_in_the_app(tmp_path, monkeypatch):
    key_file = temp_key(tmp_path, monkeypatch)
    monkeypatch.setattr(ps.pu, "PUBLIC_KEY", ps.new_keypair()[1])  # 앱에는 다른 공개키가 들어 있다
    monkeypatch.setattr(ps, "tag_commit", lambda version, repo=ps.ROOT: SOURCE)
    monkeypatch.setattr(ps, "verify_attestation", lambda *a, **k: None)
    setup = setup_file(tmp_path)
    size, digest = values(setup)
    out = tmp_path / "s.json"
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size), "--sha256", digest,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 1 and not out.exists()


class _Done:
    def __init__(self, code=0, err="", out=""):
        self.returncode, self.stderr, self.stdout = code, err, out


def test_attestation_check_pins_repository_tag_commit_and_workflow(tmp_path, monkeypatch):
    """서명 전에 gh 버전과 저장소 · 태그 · 커밋 · release.yml 출처를 확인한다."""
    monkeypatch.delenv("GH_PATH", raising=False)
    seen = []
    setup = setup_file(tmp_path)

    def run_gh(cmd, **kwargs):
        seen.append(cmd)
        if cmd == ["gh", "--version"]:
            return _Done(out="gh version 2.102.0")
        return _Done()

    assert ps.verify_attestation(setup, "1.2.0", SOURCE, runner=run_gh) is None
    assert len(seen) == 2 and seen[0] == ["gh", "--version"]
    cmd = seen[1]
    assert cmd[:3] == ["gh", "attestation", "verify"] and cmd[3] == str(setup)
    pairs = {cmd[i]: cmd[i + 1] for i in range(4, len(cmd) - 1) if cmd[i].startswith("--")}
    assert pairs["--repo"] == pu.REPOSITORY and pairs["--source-ref"] == "refs/tags/v1.2.0" and pairs["--source-digest"] == SOURCE
    assert pairs["--signer-workflow"] == f"{pu.REPOSITORY}/.github/workflows/release.yml"


def test_attestation_failure_or_missing_gh_blocks_signing(tmp_path, monkeypatch):
    monkeypatch.delenv("GH_PATH", raising=False)
    setup = setup_file(tmp_path)

    def reject_attestation(cmd, **kwargs):
        if cmd == ["gh", "--version"]:
            return _Done(out="gh version 2.102.0")
        assert cmd[:3] == ["gh", "attestation", "verify"]
        return _Done(1, "no matching attestation")

    assert "빌드 증명" in ps.verify_attestation(setup, "1.2.0", SOURCE, runner=reject_attestation)

    def no_gh(cmd, **k):
        raise FileNotFoundError("gh")

    assert "gh" in ps.verify_attestation(setup, "1.2.0", SOURCE, runner=no_gh)


@needs_windows
def test_sign_refuses_when_the_attestation_does_not_check_out(tmp_path, monkeypatch):
    key_file = temp_key(tmp_path, monkeypatch)
    monkeypatch.setattr(ps, "tag_commit", lambda version, repo=ps.ROOT: SOURCE)
    monkeypatch.setattr(ps, "verify_attestation", lambda *a, **k: "GitHub 빌드 증명 확인에 실패했습니다: x")
    setup = setup_file(tmp_path)
    size, digest = values(setup)
    out = tmp_path / "s.json"
    assert ps.main(["sign", "--key-file", str(key_file), "--version", "1.2.0", "--size", str(size), "--sha256", digest,
                    "--source", SOURCE, "--setup", str(setup), "--out", str(out)]) == 1 and not out.exists()


@needs_windows
def test_keygen_leaves_no_empty_file_when_protecting_fails_and_can_be_retried(tmp_path, monkeypatch):
    """검토 재현(REVIEW-2): 암호화 전에 빈 파일을 만들어, 실패하면 0바이트 파일이 재시도를 막았다."""
    path = tmp_path / "keys" / "t.dpapi"
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    real = ps.protect_key

    def broken(key):
        raise OSError("DPAPI 처리에 실패했습니다")

    monkeypatch.setattr(ps, "protect_key", broken)
    with pytest.raises(OSError):
        ps.main(["keygen", "--key-file", str(path)])
    assert not path.exists() and not list(path.parent.glob("*"))
    monkeypatch.setattr(ps, "protect_key", real)
    assert ps.main(["keygen", "--key-file", str(path)]) == 0 and path.stat().st_size > 40  # 같은 명령을 다시 쓸 수 있다


@needs_windows
def test_pubkey_command_resumes_a_keygen_whose_patch_step_failed(tmp_path, monkeypatch, capsys):
    src = tmp_path / "update_product.py"
    src.write_text('PUBLIC_KEY = ""\n', encoding="utf-8")
    key_file = temp_key(tmp_path, monkeypatch)
    pub = ps.public_hex(ps.load_key(key_file))
    capsys.readouterr()
    assert ps.main(["pubkey", "--key-file", str(key_file), "--patch", str(src)]) == 0
    assert f'PUBLIC_KEY = "{pub}"' in src.read_text() and pub in capsys.readouterr().out
    assert ps.main(["pubkey", "--key-file", str(key_file), "--patch", str(src)]) == 1  # 이미 채워졌으면 건드리지 않는다


def test_inspect_only_reports_size_and_hash_and_writes_nothing(tmp_path, capsys):
    setup = setup_file(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert ps.main(["inspect", "--setup", str(setup)]) == 0
    size, digest = values(setup)
    out = capsys.readouterr().out
    assert str(size) in out and digest in out and sorted(p.name for p in tmp_path.iterdir()) == before


# ---------------------------------------------------------------- GitHub 는 서명하지 않는다 (검토 FAIL 재현)

def test_no_workflow_signs_or_holds_the_key():
    """검토 재현: 예전에는 update-channel.yml 이 매일 다시 서명했고 개인키가 체크아웃·pip·커밋 단계에 닿았다."""
    workflows = ROOT / ".github" / "workflows"
    assert not (workflows / "update-channel.yml").exists()
    for path in workflows.glob("*.y*ml"):
        text = path.read_text(encoding="utf-8")
        for forbidden in ("publisher_sign", "UPDATE_KEY", "stable.json", "cron:"):
            assert forbidden not in text, (path.name, forbidden)
        # 업데이트 서명 열쇠는 어디에도 두지 않는다. 쓰는 비밀값은 기본 토큰과 (있을 때만 쓰는) 코드 서명 인증서뿐이다.
        assert re.findall(r"secrets\.(?!GITHUB_TOKEN\b|SSAK_SIGN_PFX\b|SSAK_SIGN_PASSWORD\b)\w+", text) == [], path.name


def test_docs_do_not_tell_anyone_to_store_the_key_in_github():
    text = (ROOT / "docs" / "AUTOMATIC-UPDATES.md").read_text(encoding="utf-8")
    assert "gh secret" not in text and "UPDATE_KEY" not in text
    assert "DPAPI" in text and "1년" in text and "--sha256" in text


def test_docs_describe_sha256sums_as_hash_and_filename_only_like_the_workflow_writes_it():
    """검토 재현(REVIEW-2): 설명서는 SHA256SUMS.txt 에서 크기를 맞춰 보라 했지만 파일에는 해시와 파일 이름뿐이다."""
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert '"{0}  {1}" -f' in workflow and "size" not in workflow.split("Write SHA256SUMS")[1].split("Upload build for inspection")[0].lower()
    text = (ROOT / "docs" / "AUTOMATIC-UPDATES.md").read_text(encoding="utf-8")
    assert "해시와 파일 이름만" in text and "크기와 SHA256 을 릴리스 페이지의 `SHA256SUMS.txt` 와" not in text
    assert "attestation" in text and "gh attestation verify" in text


def test_release_workflow_attests_the_setup_with_least_privilege():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    top = workflow.split("concurrency:")[0]
    assert "permissions:\n  contents: read" in top and "contents: write" not in top  # 기본 권한은 읽기뿐
    job = workflow.split("jobs:")[1]
    assert "id-token: write" in job and "attestations: write" in job and "contents: write" in job
    assert "actions/attest-build-provenance@" in workflow and "subject-path: dist/SsakSsakChordAnalyzer-Setup.exe" in workflow
    assert workflow.index("actions/attest-build-provenance@") < workflow.index("Publish release")


def test_the_shipped_public_key_is_used_by_the_publisher_verifier():
    import update_product

    if not re.fullmatch(r"[0-9a-f]{64}", update_product.PUBLIC_KEY):
        pytest.fail("The product must embed an Ed25519 public key")
    if pu.PUBLIC_KEY != update_product.PUBLIC_KEY:
        pytest.fail("The publisher verifier must use the product's embedded public key")

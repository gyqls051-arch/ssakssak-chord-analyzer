"""PyInstaller 결과의 _internal 안 파일 목록(keep-list.txt)을 만든다. installer.iss 가 업데이트 설치 끝에 이 목록에 없는 옛 파일만 지운다.

  python scripts/make_keep_list.py [dist/SsakSsakChordAnalyzer]

목록은 설치 폴더의 keep-list.txt 로 같이 설치된다. 한 줄에 _internal 기준 상대 경로 하나, 소문자, 역슬래시.
"""
from __future__ import annotations

import sys
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parent.parent
MIN_ENTRIES = 50  # 설치 프로그램도 같은 값으로 점검한다. 이보다 짧은 목록은 잘못 만들어진 것이라 정리를 건너뛴다


def require_signature_parts(internal: Path) -> None:
    """앱 안 업데이트의 서명 확인에 필요한 부품. 빠지면 업데이트 확인이 조용히 실패하므로 빌드에서 막는다."""
    missing = []
    if not any(internal.glob("cryptography/hazmat/bindings/_rust*.pyd")):
        missing.append("cryptography(서명 확인)")
    if not any(internal.glob("_cffi_backend*.pyd")):
        missing.append("_cffi_backend")
    if missing:
        raise SystemExit(f"서명 확인 부품이 {internal} 에 없습니다: {', '.join(missing)}")


def make_keep_list(app_dir: Path) -> Path:
    internal = app_dir / "_internal"
    require_signature_parts(internal)
    files = sorted(
        str(p.relative_to(internal)).replace("/", "\\").lower() for p in internal.rglob("*") if p.is_file()
    )
    if len(files) < MIN_ENTRIES:
        raise SystemExit(f"{internal} 안 파일이 {len(files)}개뿐입니다. PyInstaller 결과가 맞는지 확인하세요.")
    out = app_dir / "keep-list.txt"
    out.write_text("\n".join(files) + "\n", encoding="utf-8")
    return out


def _extra_package_files():
    files = [
        (ROOT / "LICENSE", "LICENSE"),
        (ROOT / "THIRD_PARTY_LICENSES.md", "THIRD_PARTY_LICENSES.md"),
        (ROOT / "README.md", "README.md"),
        (ROOT / "dist" / "THIRD_PARTY_LICENSES_FULL.txt", "THIRD_PARTY_LICENSES_FULL.txt"),
        (ROOT / "fonts" / "LICENSE", "fonts\\LICENSE"),
        (ROOT / "assets" / "brand" / "LUCIDE-LICENSE.txt", "assets\\brand\\LUCIDE-LICENSE.txt"),
    ]
    for p in sorted((ROOT / "licenses").rglob("*")):
        if p.is_file():
            files.append((p, "licenses\\" + str(p.relative_to(ROOT / "licenses")).replace("/", "\\")))
    return files


PACKAGE_MANIFEST_NAME = ".ssak-package-files.txt"
PACKAGE_HEADER = "# ssak-package-v1-utf8"
PACKAGE_SKIP = {PACKAGE_MANIFEST_NAME.lower(), ".ssak-owned-files.txt", "install-complete.txt"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _add_package_entry(entries, src: Path, dest: str) -> None:
    rel = dest.replace("/", "\\")
    if rel.startswith("\\") or ":" in rel or ".." in rel.split("\\"):
        raise SystemExit(f"배포 목록 경로가 안전하지 않습니다: {dest}")
    if rel.lower() in PACKAGE_SKIP:
        return
    if not src.is_file():
        raise SystemExit(f"배포 파일이 없습니다: {src}")
    entries[rel.lower()] = (rel, _sha256(src))


def make_package_manifest(app_dir: Path) -> Path:
    """설치 프로그램이 소유권을 판단할 신뢰 배포 목록(경로+예상 SHA-256)을 UTF-8 BOM으로 만든다."""
    app_dir = Path(app_dir)
    entries = {}
    for p in sorted(app_dir.rglob("*")):
        if p.is_file():
            _add_package_entry(entries, p, str(p.relative_to(app_dir)))
    for src, dest in _extra_package_files():
        _add_package_entry(entries, src, dest)
    if not entries:
        raise SystemExit("배포 파일 목록이 비어 있습니다.")
    out = app_dir / PACKAGE_MANIFEST_NAME
    lines = [PACKAGE_HEADER] + [f"{rel}\t{digest}" for rel, digest in sorted(entries.values(), key=lambda item: item[0].lower())]
    out.write_bytes(b"\xef\xbb\xbf" + ("\r\n".join(lines) + "\r\n").encode("utf-8"))
    return out


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    app_dir = Path(args[0]) if args else ROOT / "dist" / "SsakSsakChordAnalyzer"
    print("목록을 만들었습니다:", make_keep_list(app_dir))
    print("배포 파일 목록을 만들었습니다:", make_package_manifest(app_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

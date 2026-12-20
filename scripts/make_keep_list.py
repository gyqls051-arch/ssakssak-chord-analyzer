"""PyInstaller 결과의 _internal 안 파일 목록(keep-list.txt)을 만든다. installer.iss 가 업데이트 설치 끝에 이 목록에 없는 옛 파일만 지운다.

  python scripts/make_keep_list.py [dist/SsakSsakChordAnalyzer]

목록은 설치 폴더의 keep-list.txt 로 같이 설치된다. 한 줄에 _internal 기준 상대 경로 하나, 소문자, 역슬래시.
"""
from __future__ import annotations

import sys
from pathlib import Path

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


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    app_dir = Path(args[0]) if args else ROOT / "dist" / "SsakSsakChordAnalyzer"
    print("목록을 만들었습니다:", make_keep_list(app_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

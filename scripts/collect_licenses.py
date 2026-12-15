#!/usr/bin/env python3
"""빌드 환경의 importlib.metadata / *.dist-info에서 제3자 라이선스 전문·저작권 고지를 수집한다."""
from __future__ import annotations

import argparse
from importlib import metadata
from pathlib import Path
import re
import sys

CORE_PACKAGES = (
    "audioread",
    "librosa",
    "llvmlite",
    "matplotlib",
    "midiutil",
    "numba",
    "numpy",
    "scipy",
    "soundfile",
    "soxr",
)

EXCLUDED_PACKAGES = frozenset({
    "pip",
    "wheel",
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "altgraph",
    "pefile",
    "pywin32-ctypes",
    "pytest",
    "pluggy",
    "iniconfig",
})

_LICENSE_NAME_RE = re.compile(
    r"^(?:licen[cs]e|licen[cs]es_bundled|copying|notice|copyright|patents|third[-_]?party|authors)(?:[._-].*)?$",
    re.IGNORECASE,
)
_SKIP_DIST_INFO_NAMES = frozenset({
    "metadata",
    "record",
    "wheel",
    "installer",
    "requested",
    "direct_url.json",
    "entry_points.txt",
    "top_level.txt",
    "zip-safe",
})
_SKIP_SUFFIXES = frozenset({
    ".py", ".pyc", ".pyo", ".pyd", ".dll", ".so", ".dylib", ".exe",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".ttf", ".otf", ".woff", ".woff2",
    ".whl", ".zip", ".gz", ".bz2", ".xz", ".tar", ".egg", ".json",
})
MAX_LICENSE_FILE_BYTES = 1024 * 1024


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _is_safe_file(path: Path, root: Path | None = None) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        resolved = path.resolve()
        if root is not None and not resolved.is_relative_to(root.resolve()):
            return False
        return resolved.stat().st_size <= MAX_LICENSE_FILE_BYTES
    except OSError:
        return False


def _is_license_filename(name: str) -> bool:
    low = name.lower()
    if low in _SKIP_DIST_INFO_NAMES:
        return False
    suffix = Path(low).suffix
    if suffix in _SKIP_SUFFIXES:
        return False
    return bool(_LICENSE_NAME_RE.match(name))


def _dist_info_dir(dist: metadata.Distribution) -> Path | None:
    raw = getattr(dist, "_path", None)
    if raw is None:
        return None
    p = Path(raw)
    return p if p.is_dir() else None


def _collect_dist_files(dist: metadata.Distribution) -> list[tuple[str, str]]:
    """단일 배포판의 dist-info 및 RECORD에서 라이선스·고지 파일 (상대라벨, 전문)을 수집한다."""
    found: dict[Path, tuple[str, Path]] = {}
    dist_dir = _dist_info_dir(dist)

    def add(path: Path, label: str, root: Path | None = None):
        if not _is_safe_file(path, root=root):
            return
        resolved = path.resolve()
        if resolved not in found:
            found[resolved] = (label, resolved)

    if dist_dir is not None:
        # 1) PEP 639 / wheel License-File 헤더
        for lf in dist.metadata.get_all("License-File") or []:
            rel = lf.strip()
            if not rel:
                continue
            for candidate in (dist_dir / rel, dist_dir / "licenses" / rel):
                if _is_safe_file(candidate, root=dist_dir):
                    add(candidate, candidate.relative_to(dist_dir).as_posix(), root=dist_dir)
                    break

        # 2) *.dist-info/licenses/ 아래 모든 일반 텍스트 파일
        licenses_dir = dist_dir / "licenses"
        if licenses_dir.is_dir() and not licenses_dir.is_symlink():
            for p in sorted(licenses_dir.rglob("*")):
                if p.suffix.lower() not in _SKIP_SUFFIXES:
                    add(p, p.relative_to(dist_dir).as_posix(), root=dist_dir)

        # 3) *.dist-info/ 직속·하위의 LICENSE/COPYING/NOTICE 등
        for p in sorted(dist_dir.rglob("*")):
            if _is_license_filename(p.name):
                add(p, p.relative_to(dist_dir).as_posix(), root=dist_dir)

    # 4) RECORD(dist.files)에 기록된 패키지 동봉 라이선스 파일 (예: _soundfile_data/COPYING)
    site_root = dist_dir.parent if dist_dir is not None else None
    for entry in dist.files or []:
        parts = entry.parts
        if not parts:
            continue
        in_licenses_dir = any(part.lower() in ("licenses", "license") for part in parts[:-1])
        if not in_licenses_dir and not _is_license_filename(parts[-1]):
            continue
        if Path(parts[-1]).suffix.lower() in _SKIP_SUFFIXES:
            continue
        located = Path(dist.locate_file(entry))
        add(located, entry.as_posix(), root=site_root)

    texts: list[tuple[str, str]] = []
    for label, resolved in sorted(found.values(), key=lambda item: item[0].lower()):
        try:
            content = resolved.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if content:
            texts.append((label, content))
    return texts


def _license_summary(dist: metadata.Distribution) -> str:
    expr = (dist.metadata.get("License-Expression") or "").strip()
    if expr:
        return expr
    lic = (dist.metadata.get("License") or "").strip()
    if lic and lic.upper() != "UNKNOWN" and "\n" not in lic and len(lic) <= 120:
        return lic
    classifiers = [
        c.split("License ::", 1)[1].strip()
        for c in (dist.metadata.get_all("Classifier") or [])
        if "License ::" in c
    ]
    if classifiers:
        return "; ".join(classifiers)
    return "See license text below" if lic else "Unspecified in metadata"


def _metadata_license_fallback(dist: metadata.Distribution) -> str:
    lic = (dist.metadata.get("License") or "").strip()
    if lic and lic.upper() != "UNKNOWN":
        return lic
    expr = (dist.metadata.get("License-Expression") or "").strip()
    if expr:
        return f"License-Expression: {expr}"
    classifiers = [
        c.strip()
        for c in (dist.metadata.get_all("Classifier") or [])
        if "License ::" in c
    ]
    if classifiers:
        return "\n".join(classifiers)
    return ""


def collect_licenses(
    search_paths: list[str] | None = None,
    required_packages: tuple[str, ...] = CORE_PACKAGES,
    excluded_packages: frozenset[str] = EXCLUDED_PACKAGES,
    extra_files: list[Path] | None = None,
) -> tuple[str, list[str]]:
    """설치된 배포판들의 라이선스 전문 문서를 생성해 (텍스트, 수집된 정규화 패키지명 목록)을 반환한다."""
    dists = (
        metadata.distributions(path=search_paths)
        if search_paths is not None
        else metadata.distributions()
    )

    by_name: dict[str, metadata.Distribution] = {}
    for dist in dists:
        raw_name = (dist.metadata.get("Name") or "").strip()
        if not raw_name:
            continue
        norm = normalize_name(raw_name)
        if norm in excluded_packages:
            continue
        if norm not in by_name:
            by_name[norm] = dist

    missing = [pkg for pkg in required_packages if normalize_name(pkg) not in by_name]
    if missing:
        raise RuntimeError(f"필수 패키지 메타데이터를 찾지 못했습니다: {', '.join(missing)}")

    sections: list[str] = [
        "THIRD-PARTY SOFTWARE LICENSES AND COPYRIGHT NOTICES",
        "===================================================",
        "",
        "This file was generated automatically from the build environment's",
        "installed Python package metadata (*.dist-info) and bundled notices.",
        "",
    ]

    empty_required: list[str] = []
    required_set = {normalize_name(p) for p in required_packages}
    collected_names = sorted(by_name)

    for norm in collected_names:
        dist = by_name[norm]
        name = (dist.metadata.get("Name") or norm).strip()
        version = (dist.version or "unknown").strip()
        summary = _license_summary(dist)
        files = _collect_dist_files(dist)
        fallback = "" if files else _metadata_license_fallback(dist)

        if norm in required_set and not files and not fallback:
            empty_required.append(name)

        sections.append("=" * 80)
        sections.append(f"Package: {name} {version}")
        sections.append(f"License: {summary}")
        sections.append("=" * 80)
        sections.append("")

        if files:
            for label, content in files:
                sections.append(f"--- {label} ---")
                sections.append(content)
                sections.append("")
        elif fallback:
            sections.append("--- METADATA ---")
            sections.append(fallback)
            sections.append("")
        else:
            sections.append("(No license text file was included in the upstream distribution metadata.)")
            sections.append("")

    if empty_required:
        raise RuntimeError(f"필수 패키지의 라이선스 본문을 찾지 못했습니다: {', '.join(empty_required)}")

    for extra in extra_files or []:
        path = Path(extra)
        if not path.is_file():
            raise RuntimeError(f"추가 라이선스 파일을 찾지 못했습니다: {path}")
        content = path.read_text(encoding="utf-8", errors="replace").strip()
        sections.append("=" * 80)
        sections.append(f"Bundled Asset Notice: {path.as_posix()}")
        sections.append("=" * 80)
        sections.append("")
        sections.append(content)
        sections.append("")

    return "\n".join(sections).rstrip() + "\n", collected_names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="빌드 venv의 제3자 라이선스 전문을 수집합니다.")
    parser.add_argument("--output", required=True, help="생성할 THIRD_PARTY_LICENSES_FULL.txt 경로")
    parser.add_argument("--search-path", action="append", default=None,
                        help="importlib.metadata 검색 경로 (지정하지 않으면 현재 Python 환경 사용)")
    parser.add_argument("--extra", action="append", default=[],
                        help="함께 포함할 추가 라이선스 파일 경로 (예: assets/brand/LUCIDE-LICENSE.txt)")
    parser.add_argument("--allow-missing", action="store_true",
                        help="핵심 런타임 패키지 누락 검사를 건너뜁니다 (개발/테스트용)")
    args = parser.parse_args(argv)

    required = () if args.allow_missing else CORE_PACKAGES
    text, names = collect_licenses(
        search_paths=args.search_path,
        required_packages=required,
        extra_files=[Path(p) for p in args.extra],
    )
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"Collected third-party license notices for {len(names)} packages -> {out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

"""scripts/collect_licenses.py 단위 테스트 — 임시 가짜 *.dist-info로 수집·검증을 확인한다."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import collect_licenses


def _write_dist(
    site: Path,
    name: str,
    version: str,
    metadata_lines: list[str],
    dist_files: dict[str, str] | None = None,
    record_files: dict[str, str] | None = None,
):
    dist_dir = site / f"{name.replace('-', '_')}-{version}.dist-info"
    dist_dir.mkdir(parents=True, exist_ok=True)
    header = [
        "Metadata-Version: 2.3",
        f"Name: {name}",
        f"Version: {version}",
        *metadata_lines,
    ]
    (dist_dir / "METADATA").write_text("\n".join(header) + "\n", encoding="utf-8")

    record_entries = [f"{dist_dir.name}/METADATA,,"]
    for rel, content in (dist_files or {}).items():
        target = dist_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        record_entries.append(f"{dist_dir.name}/{rel},,")

    for rel, content in (record_files or {}).items():
        target = site / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        record_entries.append(f"{rel},,")

    (dist_dir / "RECORD").write_text("\n".join(record_entries) + "\n", encoding="utf-8")


def _populate_core_dists(site: Path):
    _write_dist(
        site, "scipy", "1.18.1",
        ["License-Expression: BSD-3-Clause", "License-File: LICENSE.txt"],
        dist_files={
            "LICENSE.txt": "Copyright (c) 2001-2002 Enthought, Inc. BSD-3-Clause full text.",
            "LICENSES_bundled.txt": "OpenBLAS BSD-3-Clause bundled notice.",
        },
    )
    _write_dist(
        site, "numba", "0.61.0",
        ["License: BSD"],
        dist_files={"LICENSE": "Copyright (c) 2012, Anaconda, Inc. BSD-2-Clause full text."},
    )
    _write_dist(
        site, "llvmlite", "0.44.0",
        ["License-Expression: BSD-2-Clause AND Apache-2.0 WITH LLVM-exception"],
        dist_files={
            "licenses/LICENSE": "Copyright (c) 2014, Anaconda, Inc. BSD-2-Clause.",
            "licenses/LICENSE.thirdparty": "Apache License v2.0 with LLVM Exceptions.",
        },
    )
    _write_dist(
        site, "numpy", "2.4.6",
        ["License: BSD-3-Clause"],
        dist_files={"LICENSE.txt": "Copyright (c) 2005-2026, NumPy Developers."},
    )
    _write_dist(
        site, "librosa", "0.11.0",
        ["License: ISC"],
        dist_files={"LICENSE.md": "ISC License Copyright (c) 2013--2025, librosa development team."},
    )
    _write_dist(
        site, "matplotlib", "3.11.2",
        ["License: PSF-based"],
        dist_files={"licenses/LICENSE": "Matplotlib License Agreement."},
    )
    _write_dist(
        site, "soundfile", "0.14.0",
        ["License: BSD-3-Clause"],
        dist_files={"LICENSE": "Copyright (c) 2013, Bastian Bechtold. BSD-3-Clause."},
        record_files={
            "_soundfile_data/COPYING": "GNU LESSER GENERAL PUBLIC LICENSE Version 2.1 (libsndfile).",
            "soundfile/license.py": "# python source should NOT be collected as license text\n",
        },
    )
    _write_dist(
        site, "audioread", "3.1.0",
        ["License: MIT"],
        dist_files={"LICENSE": "MIT License Copyright (c) Adrian Sampson."},
    )
    _write_dist(
        site, "MIDIUtil", "1.2.1",
        ["License: MIT License - Copyright (c) 2009-2017 Mark Conway Wirt"],
    )
    _write_dist(
        site, "soxr", "0.5.0",
        ["License-Expression: LGPL-2.1-or-later"],
        dist_files={"COPYING.LGPL": "GNU LESSER GENERAL PUBLIC LICENSE Version 2.1 (libsoxr)."},
    )
    # 빌드 전용 도구는 제외되어야 한다
    _write_dist(
        site, "pyinstaller", "6.21.0",
        ["License: GPLv2"],
        dist_files={"COPYING.txt": "PyInstaller build-only license."},
    )


class CollectLicensesTest(unittest.TestCase):
    def test_collects_all_core_dist_info_and_record_licenses(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site-packages"
            site.mkdir()
            _populate_core_dists(site)

            text, names = collect_licenses.collect_licenses(
                search_paths=[str(site)],
                extra_files=[ROOT / "assets" / "brand" / "LUCIDE-LICENSE.txt"],
            )

        for pkg in collect_licenses.CORE_PACKAGES:
            self.assertIn(pkg, names)
        self.assertNotIn("pyinstaller", names)
        self.assertNotIn("PyInstaller build-only license", text)

        # 각 방식별 전문·고지 수집 확인
        self.assertIn("Enthought, Inc. BSD-3-Clause full text.", text)
        self.assertIn("OpenBLAS BSD-3-Clause bundled notice.", text)
        self.assertIn("Anaconda, Inc. BSD-2-Clause full text.", text)
        self.assertIn("Apache License v2.0 with LLVM Exceptions.", text)
        self.assertIn("NumPy Developers", text)
        self.assertIn("librosa development team", text)
        self.assertIn("Matplotlib License Agreement", text)
        self.assertIn("Bastian Bechtold", text)
        self.assertIn("libsndfile", text)
        self.assertNotIn("python source should NOT be collected", text)
        self.assertIn("Adrian Sampson", text)
        self.assertIn("Mark Conway Wirt", text)
        self.assertIn("libsoxr", text)
        self.assertIn("Lucide Icons and Contributors", text)

    def test_missing_core_package_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site-packages"
            site.mkdir()
            _write_dist(site, "numpy", "2.4.6", ["License: BSD-3-Clause"],
                        dist_files={"LICENSE.txt": "NumPy BSD-3-Clause"})

            with self.assertRaises(RuntimeError) as ctx:
                collect_licenses.collect_licenses(search_paths=[str(site)])
            self.assertIn("scipy", str(ctx.exception))
            self.assertIn("numba", str(ctx.exception))

    def test_cli_writes_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site-packages"
            site.mkdir()
            _populate_core_dists(site)
            out = Path(tmp) / "dist" / "THIRD_PARTY_LICENSES_FULL.txt"

            rc = collect_licenses.main([
                "--output", str(out),
                "--search-path", str(site),
                "--extra", str(ROOT / "assets" / "brand" / "LUCIDE-LICENSE.txt"),
            ])
            self.assertEqual(rc, 0)
            written = out.read_text(encoding="utf-8")
            self.assertIn("Package: scipy 1.18.1", written)
            self.assertIn("Package: numba 0.61.0", written)
            self.assertIn("Package: llvmlite 0.44.0", written)
            self.assertIn("Lucide Icons", written)


if __name__ == "__main__":
    unittest.main()

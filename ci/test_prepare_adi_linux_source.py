from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from ci.prepare_adi_linux_source import SourceError, SourcePin, prepare_source


def make_archive(path: Path, *, unsafe: bool = False) -> str:
    root = "linux-test-commit"
    makefile = b"VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 0\n"
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo(f"{root}/Makefile")
        info.size = len(makefile)
        archive.addfile(info, io.BytesIO(makefile))
        marker = tarfile.TarInfo(f"{root}/include/test.h")
        marker.size = 4
        archive.addfile(marker, io.BytesIO(b"test"))
        if unsafe:
            escaped = tarfile.TarInfo(f"{root}/../escaped.txt")
            escaped.size = 1
            archive.addfile(escaped, io.BytesIO(b"x"))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PrepareAdiLinuxSourceTests(unittest.TestCase):
    def test_extracts_pinned_source_and_writes_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            cache.mkdir()
            archive = cache / "adi-linux-test-commit.tar.gz"
            digest = make_archive(archive)
            pin = SourcePin(
                commit="test-commit",
                firmware_commit="firmware-test",
                archive_sha256=digest,
                archive_url="https://example.invalid/test.tar.gz",
                archive_root="linux-test-commit",
            )
            destination = root / "build" / "linux"
            manifest = root / "build" / "source.json"

            provenance = prepare_source(cache, destination, manifest, pin=pin)

            self.assertEqual((destination / "Makefile").read_bytes(), b"VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 0\n")
            self.assertEqual((destination / "include/test.h").read_bytes(), b"test")
            self.assertEqual(json.loads(manifest.read_text()), provenance)
            self.assertEqual(provenance["source_commit"], "test-commit")
            self.assertEqual(provenance["kernel_version"], "5.15.0")

    def test_rejects_bad_cached_archive_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            cache.mkdir()
            archive = cache / "adi-linux-test-commit.tar.gz"
            make_archive(archive)
            pin = SourcePin(commit="test-commit", archive_sha256="0" * 64)

            with self.assertRaisesRegex(SourceError, "cached ADI Linux archive hash mismatch"):
                prepare_source(cache, root / "build/linux", root / "manifest.json", pin=pin)

    def test_rejects_archive_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            cache.mkdir()
            archive = cache / "adi-linux-test-commit.tar.gz"
            digest = make_archive(archive, unsafe=True)
            pin = SourcePin(
                commit="test-commit",
                archive_sha256=digest,
                archive_root="linux-test-commit",
            )

            with self.assertRaisesRegex(SourceError, "unsafe path"):
                prepare_source(cache, root / "build/linux", root / "manifest.json", pin=pin)

    def test_refuses_to_overwrite_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            destination = root / "linux"
            destination.mkdir()
            sentinel = destination / "keep.txt"
            sentinel.write_text("user data", encoding="utf-8")

            with self.assertRaisesRegex(SourceError, "refusing to overwrite"):
                prepare_source(root / "cache", destination, root / "manifest.json")

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "user data")


if __name__ == "__main__":
    unittest.main()

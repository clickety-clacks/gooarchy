#!/usr/bin/env python3
"""Check the pinned Scottland release pair import contract."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_PATH = ROOT / "packaging/repository/repository-protocol.py"
spec = importlib.util.spec_from_file_location("repository_protocol", PROTOCOL_PATH)
assert spec is not None and spec.loader is not None
protocol = importlib.util.module_from_spec(spec)
spec.loader.exec_module(protocol)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ScottlandPairTests(unittest.TestCase):
    def test_reviewed_release_manifests_load(self) -> None:
        for tag in (
            "v0.3.4", "v0.3.5", "v0.3.6", "v0.3.7",
            "v0.4.1-rc1", "v0.4.2-rc1", "v0.4.3-rc1", "v0.4.4-rc1",
            "v0.4.13-rc2", "v0.4.14-rc1", "v0.4.15-rc1", "v0.4.16-rc1",
        ):
            with self.subTest(tag=tag):
                path = PROTOCOL_PATH.with_name(f"scottland-{tag}-input.json")
                manifest = protocol.load_scottland_pair_manifest(path)
                self.assertEqual(manifest["source"]["tag"], tag)

    def test_legacy_release_reports_distinct_source_and_embedded_recipes(self) -> None:
        path = PROTOCOL_PATH.with_name("scottland-v0.3.7-input.json")
        manifest = protocol.load_scottland_pair_manifest(path)
        core = next(pkg for pkg in manifest["packages"] if pkg["name"] == "scottland")
        source_hash = manifest["source"]["source_pkgbuild_sha256"]
        embedded_hash = core["pkgbuild_sha256"]
        self.assertNotEqual(source_hash, embedded_hash)
        revision = protocol.scottland_source_revision(manifest, core)
        self.assertIn(f"source-PKGBUILD-sha256:{source_hash}", revision)
        self.assertIn(f"embedded-BUILDINFO-PKGBUILD-sha256:{embedded_hash}", revision)
        self.assertIn("source-PKGBUILD-matches-BUILDINFO:no", revision)

    def test_default_manifest_binds_the_v0_4_16_release_in_upstream_checksum_order(self) -> None:
        manifest = protocol.load_scottland_pair_manifest()
        self.assertEqual(manifest["source"]["tag"], "v0.4.16-rc1")
        self.assertEqual(
            [asset["filename"] for asset in manifest["release_assets"]],
            [
                "scottland-0.4.16-1-x86_64.pkg.tar.zst",
                "scottland-omarchy-0.4.16-1-any.pkg.tar.zst",
                "scottland-sunlight-0.4.16-1-any.pkg.tar.zst",
            ],
        )

    def test_manifest_rejects_a_changed_upstream_commit_pin(self) -> None:
        manifest = protocol.load_scottland_pair_manifest()
        manifest["source"]["commit"] = "0" * 40
        with tempfile.TemporaryDirectory(prefix="gooarchy-pair-pin-") as temporary:
            path = Path(temporary) / "pin.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pinned upstream source"):
                protocol.load_scottland_pair_manifest(path)

    def test_package_metadata_must_match_the_exact_archives_and_dependencies(self) -> None:
        manifest = protocol.load_scottland_pair_manifest()
        for package in manifest["packages"]:
            with self.subTest(package=package["name"]):
                with tempfile.TemporaryDirectory(prefix="gooarchy-pair-metadata-") as temporary:
                    archive = Path(temporary) / package["filename"]
                    archive.write_bytes(b"synthetic package bytes")
                    package_pin = {**package, "sha256": digest(archive)}
                    expected_info = {
                        "name": package["name"],
                        "version": package["version"],
                        "arch": package["architecture"],
                        "packager": package["packager"],
                    }
                    expected_build = {
                        **expected_info,
                        "pkgbuild_sha256": package["pkgbuild_sha256"],
                        "installed": [f"wayfire-{package['wayfire_build']}-x86_64"],
                    }
                    with patch.object(protocol, "package_info", return_value=expected_info), \
                         patch.object(protocol, "build_info_details", return_value=expected_build), \
                         patch.object(protocol, "package_dependencies", return_value=[package["required_dependency"]]):
                        protocol.verify_scottland_pair_package(archive, package_pin)

                    with patch.object(protocol, "package_info", return_value=expected_info), \
                         patch.object(protocol, "build_info_details", return_value=expected_build), \
                         patch.object(protocol, "package_dependencies", return_value=["unrelated-dependency"]):
                        with self.assertRaisesRegex(ValueError, "dependency metadata"):
                            protocol.verify_scottland_pair_package(archive, package_pin)

    def test_staging_copies_every_release_package_byte_unchanged(self) -> None:
        manifest = protocol.load_scottland_pair_manifest()
        with tempfile.TemporaryDirectory(prefix="gooarchy-pair-stage-") as temporary:
            root = Path(temporary)
            source = root / "source"
            output = root / "staged"
            source.mkdir()
            output.mkdir()
            for package in manifest["packages"]:
                (source / package["filename"]).write_bytes(f"unchanged:{package['name']}".encode())
            release_assets = manifest.get("release_assets")
            if release_assets is None:
                release_assets = sorted(manifest["packages"], key=lambda entry: entry["filename"])
            sums = "\n".join(f"{item['sha256']}  {item['filename']}" for item in release_assets) + "\n"
            (source / "SHA256SUMS").write_text(sums, encoding="ascii")
            expected_record = {"source": manifest["source"], "checksums": manifest["checksums"], "packages": {}}
            with patch.object(protocol, "load_scottland_pair_manifest", return_value=manifest), \
                 patch.object(protocol, "verify_scottland_pair_input", return_value=expected_record), \
                 patch.object(protocol, "verify_scottland_pair_package"):
                observed = protocol.stage_scottland_pair_input(source, output)
            self.assertEqual(observed, expected_record)
            for package in manifest["packages"]:
                staged = output / package["filename"]
                self.assertEqual(staged.read_bytes(), (source / package["filename"]).read_bytes())
                self.assertEqual(staged.stat().st_mode & 0o777, 0o400)


if __name__ == "__main__":
    unittest.main(verbosity=2)

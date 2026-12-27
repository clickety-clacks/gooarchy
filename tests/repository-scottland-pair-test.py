#!/usr/bin/env python3
"""Check Scottland release imports.

Set SCOTTLAND_RELEASE_INPUT to the extracted input directory for the default
release (PKGBUILD, SHA256SUMS and package archives) to run the CLI journey.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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
    def test_each_reviewed_release_accepts_its_shipped_manifest(self) -> None:
        tags = (
            "v0.3.4", "v0.3.5", "v0.3.6", "v0.3.7", "v0.4.1-rc1", "v0.4.2-rc1",
            "v0.4.3-rc1", "v0.4.4-rc1", "v0.4.13-rc2", "v0.4.14-rc1", "v0.4.15-rc1",
            "v0.4.16-rc1",
        )
        for tag in tags:
            with self.subTest(tag=tag):
                path = PROTOCOL_PATH.with_name(f"scottland-{tag}-input.json")
                manifest = protocol.load_scottland_pair_manifest(path)
                self.assertEqual(manifest["source"]["tag"], tag)
                packages = manifest["packages"]
                if tag.startswith("v0.3."):
                    self.assertNotIn("release_assets", manifest)
                    self.assertEqual(len(packages), 2)
                else:
                    self.assertEqual(len(manifest["release_assets"]), 3)
                for package in packages:
                    source_hash = manifest["source"]["source_pkgbuild_sha256"]
                    self.assertEqual(source_hash != package["pkgbuild_sha256"], tag.startswith("v0.3."))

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

    def test_manifest_rejects_changes_to_independently_pinned_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pin.json"

            def assert_rejected(manifest, diagnostic):
                path.write_text(json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, diagnostic):
                    protocol.load_scottland_pair_manifest(path)

            current = protocol.load_scottland_pair_manifest()
            current["source"]["commit"] = "0" * 40
            assert_rejected(current, "pinned upstream source")

            current = protocol.load_scottland_pair_manifest()
            current["release_assets"].reverse()
            assert_rejected(current, "release asset list differs")

            legacy = protocol.load_scottland_pair_manifest(PROTOCOL_PATH.with_name("scottland-v0.3.7-input.json"))
            legacy["packages"][0]["pkgbuild_sha256"] = legacy["source"]["source_pkgbuild_sha256"]
            assert_rejected(legacy, "package metadata differs from the pinned release asset")

            special = protocol.load_scottland_pair_manifest(PROTOCOL_PATH.with_name("scottland-v0.4.13-rc2-input.json"))
            special["packages"][0]["packager"] = "Unknown Packager"
            assert_rejected(special, "upstream packager identity is invalid")

    def test_package_metadata_must_match_the_exact_archives_and_dependencies(self) -> None:
        manifest = protocol.load_scottland_pair_manifest()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for package in manifest["packages"]:
                archive = root / package["filename"]
                identity = (
                    f"pkgname = {package['name']}\npkgver = {package['version']}\n"
                    f"packager = {package['packager']}\n"
                )
                pkginfo = identity + f"arch = {package['architecture']}\n"
                buildinfo = (
                    identity + f"pkgarch = {package['architecture']}\n"
                    f"pkgbuild_sha256sum = {package['pkgbuild_sha256']}\ninstalled = other-1-1-any\n"
                )
                wayfire = f"installed = wayfire-{package['wayfire_build']}-x86_64\n"
                dependency = f"depend = {package['required_dependency']}\n"
                for installed, depends, diagnostic in (
                    (wayfire, dependency, None),
                    ("", dependency, "pinned build evidence"),
                    (wayfire * 2, dependency, "pinned build evidence"),
                    (wayfire + "pkgver = duplicate\n", dependency, "exactly one non-empty pkgver"),
                    (wayfire, "depend = unrelated\n", "dependency metadata"),
                ):
                    with self.subTest(package=package["name"], installed=installed, depends=depends):
                        (root / ".PKGINFO").write_text(pkginfo + depends)
                        (root / ".BUILDINFO").write_text(buildinfo + installed)
                        subprocess.run(["bsdtar", "-caf", archive, "-C", root, ".PKGINFO", ".BUILDINFO"],
                                       check=True)
                        pin = {**package, "sha256": digest(archive)}
                        if diagnostic:
                            with self.assertRaisesRegex(ValueError, diagnostic):
                                protocol.verify_scottland_pair_package(archive, pin)
                        else:
                            protocol.verify_scottland_pair_package(archive, pin)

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

    @unittest.skipUnless(os.environ.get("SCOTTLAND_RELEASE_INPUT"), "requires archived Scottland release input")
    def test_verify_and_stage_archived_release_through_cli(self) -> None:
        manifest = json.loads(protocol.scottland_pair_manifest_path().read_text())
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "input"
            archived = Path(os.environ["SCOTTLAND_RELEASE_INPUT"])
            shutil.copytree(archived, source)
            output = Path(temporary) / "staged"
            output.mkdir()
            verify = [sys.executable, PROTOCOL_PATH, "verify-scottland-pair-input", "--directory", source]
            stage = [sys.executable, PROTOCOL_PATH, "stage-scottland-pair-input", "--directory", source,
                     "--output-directory", output]
            verified = json.loads(subprocess.check_output(verify))
            staged = json.loads(subprocess.check_output(stage))
            self.assertEqual(verified, staged)
            self.assertEqual(verified["source"], manifest["source"])
            self.assertEqual(verified["checksums"], manifest["checksums"])
            packages = manifest["packages"]
            self.assertEqual(set(verified["packages"]), {p["name"] for p in packages})
            self.assertEqual({p.name for p in output.iterdir()}, {p["filename"] for p in packages})
            for package in packages:
                record = verified["packages"][package["name"]]
                self.assertEqual({k: record[k] for k in package}, package)
                self.assertEqual(record["origin_kind"], "upstream-release")
                self.assertIn(f"asset:{package['filename']} sha256:{package['sha256']}", record["source_revision"])
                path = output / package["filename"]
                self.assertEqual(digest(path), package["sha256"])
                self.assertEqual(path.stat().st_mode & 0o777, 0o400)
                path.unlink()

            # The real archives' .PKGINFO supplies identity and the pinned dependency exactly once;
            # a pin that disagrees with either is reported with the same diagnostic.
            for package in packages:
                archive = archived / package["filename"]
                self.assertEqual(protocol.package_info(archive), {
                    "name": package["name"], "version": package["version"],
                    "arch": package["architecture"], "packager": package["packager"]})
                protocol.verify_scottland_pair_package(archive, package)
                for field, value, diagnostic in (
                    ("version", "0-0", f"Scottland .PKGINFO does not match its pinned identity: {package['name']}"),
                    ("packager", "Other Packager",
                     f"Scottland .PKGINFO does not match its pinned identity: {package['name']}"),
                    ("required_dependency", "not-a-dependency",
                     f"Scottland dependency metadata does not match its pin: {package['name']}"),
                ):
                    with self.subTest(package=package["name"], pin=field):
                        with self.assertRaises(ValueError) as raised:
                            protocol.verify_scottland_pair_package(archive, {**package, field: value})
                        self.assertEqual(str(raised.exception), diagnostic)

            for name, diagnostic in (
                ("PKGBUILD", "upstream PKGBUILD does not match"),
                ("SHA256SUMS", "SHA256SUMS does not match"),
                (packages[-1]["filename"], "package hash does not match its pin"),
            ):
                with self.subTest(file=name):
                    path = source / name
                    path.unlink()
                    path.write_bytes(b"altered input")
                    for command in (verify, stage):
                        result = subprocess.run(command, text=True, capture_output=True)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(diagnostic, result.stderr)
                        self.assertEqual(result.stdout, "")
                    self.assertEqual(list(output.iterdir()), [])
                    shutil.copyfile(archived / name, path)


if __name__ == "__main__":
    unittest.main(verbosity=2)

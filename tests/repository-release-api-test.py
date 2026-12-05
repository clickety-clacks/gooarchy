#!/usr/bin/env python3
"""Exercise release promotion rules without credentials or network access."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from repository_omarchy_receipt_fixture import CORE_MODULE, SOURCE_REVISION, make_receipt

MODULE_PATH = Path(__file__).resolve().parents[1] / "packaging/repository/release-api.py"
SPEC = importlib.util.spec_from_file_location("gooarchy_release_api", MODULE_PATH)
assert SPEC and SPEC.loader
release_api = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release_api
SPEC.loader.exec_module(release_api)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class FakeReleaseAPI:
    def __init__(self, base_tag: str = "previous"):
        self.latest = base_tag
        self.tag = "gooarchy-repo-test"
        self.draft = False
        self.upload_url = "https://uploads.github.com/repos/clickety-clacks/gooarchy/releases/17/assets{?name,label}"
        self.assets: dict[str, bytes] = {}
        self.promotions = 0
        self.omit_asset = False
        self.corrupt_asset: str | None = None
        self.latest_change_during_upload: str | None = None
        self.release_notes: str | None = None
        self.base_assets = []

    def current_latest(self) -> str:
        return self.latest

    def published_base_assets(self, tag: str) -> list[dict]:
        assert tag == self.latest
        return self.base_assets

    def tag_exists(self, tag: str) -> bool:
        return False

    def create_draft(self, tag: str, source_commit: str, title: str, body: str) -> dict:
        self.tag = tag
        self.draft = True
        self.release_notes = body
        return {
            "id": 17,
            "upload_url": self.upload_url,
            "tag_name": tag,
            "draft": True,
            "prerelease": False,
        }

    def upload_asset(self, upload_url: str, release_id: int, asset) -> dict:
        self.assets[asset.name] = asset.path.read_bytes()
        if self.latest_change_during_upload:
            self.latest = self.latest_change_during_upload
        return {"name": asset.name, "state": "uploaded", "size": asset.size}

    def release_assets(self, release_id: int) -> list[dict]:
        names = sorted(self.assets)
        if self.omit_asset and names:
            names = names[:-1]
        return [
            {
                "id": index + 1,
                "name": name,
                "state": "uploaded",
                "size": len(self.assets[name]),
                "digest": f"sha256:{digest(self.assets[name])}",
            }
            for index, name in enumerate(names)
        ]

    def read_asset_digest(self, asset_id: int) -> tuple[str, int]:
        name = sorted(self.assets)[asset_id - 1]
        value = self.assets[name]
        if self.corrupt_asset == name:
            value += b"changed"
        return digest(value), len(value)

    def get_release(self, release_id: int) -> dict:
        return {"id": 17, "tag_name": self.tag, "draft": self.draft, "prerelease": False}

    def promote_latest(self, release_id: int) -> dict:
        self.promotions += 1
        self.latest = self.tag
        self.draft = False
        return self.get_release(release_id)


class ReleaseAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="gooarchy-release-api-test-")
        self.root = Path(self.temporary.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.asset_bytes = {
            "gooarchy.db": b"repository database bytes",
            "gooarchy-1.0.0-1-any.pkg.tar.zst": b"package bytes",
        }
        for name, value in self.asset_bytes.items():
            (self.assets / name).write_bytes(value)
        self.manifest = {
            "schema": "gooarchy-repository-transfer-v1",
            "repository": "clickety-clacks/gooarchy",
            "source_commit": "a" * 40,
            "source_tree": "b" * 40,
            "signing_fingerprint": "D" * 40,
            "base": {
                "release_tag": "previous",
                "database_sha256": "c" * 64,
                "packages": [],
            },
            "packages": [
                {
                    "name": "gooarchy",
                    "version": "1.0.0-1",
                    "filename": "gooarchy-1.0.0-1-any.pkg.tar.zst",
                    "sha256": digest(self.asset_bytes["gooarchy-1.0.0-1-any.pkg.tar.zst"]),
                }
            ],
            "database": {
                "filename": "gooarchy.db",
                "sha256": digest(self.asset_bytes["gooarchy.db"]),
            },
        }
        signature_entries = []
        for name, value in self.asset_bytes.items():
            signature = b"signature for " + value
            (self.assets / f"{name}.sig").write_bytes(signature)
            signature_entries.append({
                "filename": name,
                "payload_sha256": digest(value),
                "signature_filename": f"{name}.sig",
                "signature_sha256": digest(signature),
            })
        self.manifest_path = self.root / "manifest.json"
        self.manifest_path.write_text(json.dumps(self.manifest, sort_keys=True, separators=(",", ":")) + "\n")
        self.manifest_hash = digest(self.manifest_path.read_bytes())
        self.signatures_path = self.root / "SIGNATURES.json"
        self.signatures_path.write_text(json.dumps({
            "schema": "gooarchy-repository-signatures-v1",
            "manifest_sha256": self.manifest_hash,
            "signer_role": "primary",
            "signing_fingerprint": "D" * 40,
            "signatures": signature_entries,
        }, sort_keys=True, separators=(",", ":")) + "\n")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def base_assets(self) -> list[dict]:
        base = self.manifest["base"]
        hashes = {"gooarchy.db": base["database_sha256"], "gooarchy.db.sig": "0" * 64}
        for package in base["packages"]:
            hashes[package["filename"]] = package["sha256"]
            hashes[f'{package["filename"]}.sig'] = package["signature_sha256"]
        return [
            {"id": index, "name": name, "state": "uploaded", "digest": f"sha256:{sha256}"}
            for index, (name, sha256) in enumerate(hashes.items(), 1)
        ]

    def publish(self, api: FakeReleaseAPI, evidence: Path | None = None) -> None:
        if not api.base_assets:
            api.base_assets = self.base_assets()
        release_api.publish_release(
            api,
            manifest_path=self.manifest_path,
            signatures_path=self.signatures_path,
            asset_dir=self.assets,
            manifest_sha256=self.manifest_hash,
            release_tag="gooarchy-repo-test",
            source_commit="a" * 40,
            source_tree="b" * 40,
            signer_role="primary",
            release_notes="Synthetic release notes.",
            omarchy_install_evidence=evidence,
        )

    def rewrite_manifest_and_rebind_receipt(self) -> None:
        self.manifest_path.write_text(
            json.dumps(self.manifest, sort_keys=True, separators=(",", ":")) + "\n"
        )
        self.manifest_hash = digest(self.manifest_path.read_bytes())
        receipt = json.loads(self.signatures_path.read_text(encoding="utf-8"))
        receipt["manifest_sha256"] = self.manifest_hash
        self.signatures_path.write_text(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n"
        )

    def use_transfer_v2_manifest(self) -> None:
        self.manifest["schema"] = "gooarchy-repository-transfer-v2"
        for package in self.manifest["packages"]:
            package.update({
                "architecture": "any",
                "source_revision": "Gooarchy " + "a" * 40,
                "origin_kind": "source-build",
            })
        self.rewrite_manifest_and_rebind_receipt()

    def add_scottland_candidate(self) -> None:
        self.use_transfer_v2_manifest()
        receipt = json.loads(self.signatures_path.read_text())
        for name, arch in (("scottland", "x86_64"), ("scottland-omarchy", "any"), ("scottland-sunlight", "any")):
            filename = f"{name}-1.0.0-1-{arch}.pkg.tar.zst"
            path = self.assets / filename
            with tarfile.open(path, "w") as archive:
                member = tarfile.TarInfo("./usr/lib/wayfire/libscottland.so")
                member.size = len(CORE_MODULE)
                archive.addfile(member, io.BytesIO(CORE_MODULE))
            payload_hash = digest(path.read_bytes())
            signature_filename = f"{filename}.sig"
            signature = f"signature for {name}".encode()
            (self.assets / signature_filename).write_bytes(signature)
            receipt["signatures"].append({
                "filename": filename, "payload_sha256": payload_hash,
                "signature_filename": signature_filename, "signature_sha256": digest(signature),
            })
            package = {
                "name": name, "version": "1.0.0-1", "architecture": arch, "filename": filename,
                "sha256": payload_hash, "source_revision": SOURCE_REVISION, "origin_kind": "source-build",
            }
            self.manifest["packages"].append(package)
            self.manifest["base"]["packages"].append(dict(package, signature_sha256=digest(signature)))
        self.signatures_path.write_text(json.dumps(receipt))
        self.rewrite_manifest_and_rebind_receipt()

    def test_changed_scottland_archives_require_evidence_before_draft(self) -> None:
        self.add_scottland_candidate()
        for package in self.manifest["base"]["packages"]:
            with self.subTest(package=package["name"]):
                original = package["sha256"]
                package["sha256"] = "1" * 64
                self.rewrite_manifest_and_rebind_receipt()
                api = FakeReleaseAPI()
                with self.assertRaisesRegex(release_api.ReleaseError, "require exact signed-transfer"):
                    self.publish(api)
                self.assertFalse(api.draft)
                package["sha256"] = original

    def test_unchanged_scottland_archives_publish_without_evidence(self) -> None:
        self.add_scottland_candidate()
        api = FakeReleaseAPI()
        self.publish(api)
        self.assertEqual(api.latest, api.tag)

    def test_declared_unchanged_archives_must_match_published_base(self) -> None:
        self.add_scottland_candidate()
        api = FakeReleaseAPI()
        api.base_assets = self.base_assets()
        core = next(row for row in api.base_assets if row["name"].startswith("scottland-1."))
        core["digest"] = "sha256:" + "1" * 64
        with self.assertRaisesRegex(release_api.ReleaseError, "published base asset digest differs"):
            self.publish(api)
        self.assertFalse(api.draft)

    def test_exact_evidence_allows_publication(self) -> None:
        self.add_scottland_candidate()
        self.manifest["base"]["packages"][0]["sha256"] = "1" * 64
        self.rewrite_manifest_and_rebind_receipt()
        evidence = self.root / "omarchy.json"
        receipt = make_receipt(self.manifest_path, self.signatures_path)
        receipt["payloads"]["scottland-github"] = [
            {key: value for key, value in row.items() if key != "signature_sha256"}
            for row in receipt["payloads"]["gooarchy-signed-repo"]["archives"]
        ]
        evidence.write_text(json.dumps(receipt), encoding="utf-8")
        api = FakeReleaseAPI()
        self.publish(api, evidence)
        self.assertEqual(api.latest, api.tag)

    def test_invalid_or_failed_evidence_refuses_before_draft(self) -> None:
        self.add_scottland_candidate()
        self.manifest["base"]["packages"][0]["sha256"] = "1" * 64
        self.rewrite_manifest_and_rebind_receipt()
        path = self.root / "omarchy.json"
        failures = (
            (("payloads", "gooarchy-signed-repo", "manifest_sha256"), "0" * 64),
            (("payloads", "gooarchy-signed-repo", "signature_receipt_sha256"), "0" * 64),
            (("payloads", "gooarchy-signed-repo", "archives", 0, "signature_sha256"), "0" * 64),
            (("candidate", "scottland_commit"), "0" * 40),
            (("vm", "architecture"), "aarch64"),
            (("vm", "omarchy_version"), "4.5.0-2"),
            (("run_evidence", "sha256"), ""),
            (("routes",), {}),
            (("routes", "add_plugin", "result"), "fail"),
            (("routes", "add_plugin", "loaded_core_sha256"), "0" * 64),
            (("routes", "add_plugin", "desktop_evidence"), {}),
            (("routes", "readme", "installed_packages", 0, "archive_sha256"), "0" * 64),
            (("routes", "readme", "installed_packages", 0, "signature_sha256"), "0" * 64),
            (("routes", "readme", "adapter_version"), "wrong"),
        )
        for keys, value in failures:
            with self.subTest(keys=keys):
                receipt = make_receipt(self.manifest_path, self.signatures_path)
                parent = receipt
                for key in keys[:-1]:
                    parent = parent[key]
                parent[keys[-1]] = value
                path.write_text(json.dumps(receipt), encoding="utf-8")
                api = FakeReleaseAPI()
                with self.assertRaisesRegex(release_api.ReleaseError, "Omarchy VM evidence"):
                    self.publish(api, path)
                self.assertFalse(api.draft)

    def test_publish_forwards_release_notes_file_without_reformatting(self) -> None:
        notes = (
            "Installation validation stopped before first boot because virtual display support was unavailable.\r\n\r\n"
            "The separate hardware check stopped before login. Installed desktop and device behavior remain unverified.\r\n"
        )
        notes_path = self.root / "release-notes.md"
        notes_path.write_bytes(notes.encode("utf-8"))
        api = FakeReleaseAPI()

        class SyntheticStdin:
            def __init__(self) -> None:
                self.buffer = io.BytesIO(b"synthetic-token")

            def isatty(self) -> bool:
                return False

        arguments = [
            "publish",
            "--manifest", str(self.manifest_path),
            "--signatures", str(self.signatures_path),
            "--assets-dir", str(self.assets),
            "--manifest-sha256", self.manifest_hash,
            "--release-tag", "gooarchy-repo-test",
            "--source-commit", "a" * 40,
            "--source-tree", "b" * 40,
            "--signer-role", "primary",
            "--release-notes", str(notes_path),
        ]
        api.base_assets = self.base_assets()
        with (
            patch.object(release_api.sys, "stdin", SyntheticStdin()),
            patch.object(release_api, "GitHubReleaseAPI", return_value=api),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = release_api.main(arguments)

        self.assertEqual(result, 0)
        self.assertEqual(api.release_notes, notes)
        self.assertEqual(api.promotions, 1)

    def test_legacy_v1_manifest_moves_latest_only_after_exact_assets_are_read_back(self) -> None:
        api = FakeReleaseAPI()
        self.publish(api)
        self.assertEqual(api.promotions, 1)
        self.assertEqual(api.latest, "gooarchy-repo-test")
        self.assertEqual(set(api.assets), {path.name for path in self.assets.iterdir()})

    def test_transfer_v2_with_signatures_v1_is_accepted(self) -> None:
        self.use_transfer_v2_manifest()

        api = FakeReleaseAPI()
        self.publish(api)

        self.assertEqual(api.promotions, 1)
        self.assertEqual(api.latest, "gooarchy-repo-test")
        self.assertEqual(set(api.assets), {path.name for path in self.assets.iterdir()})

    def test_unknown_transfer_schema_is_rejected_before_remote_draft_creation(self) -> None:
        self.manifest["schema"] = "gooarchy-repository-transfer-v3"
        self.rewrite_manifest_and_rebind_receipt()

        api = FakeReleaseAPI()
        with self.assertRaisesRegex(release_api.ReleaseError, "schema is unsupported"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.assets, {})
        self.assertFalse(api.draft)

    def test_transfer_v2_still_requires_receipt_to_bind_exact_manifest(self) -> None:
        self.use_transfer_v2_manifest()
        receipt = json.loads(self.signatures_path.read_text(encoding="utf-8"))
        receipt["manifest_sha256"] = "0" * 64
        self.signatures_path.write_text(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n"
        )

        api = FakeReleaseAPI()
        with self.assertRaisesRegex(release_api.ReleaseError, "does not match the verified transfer"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.assets, {})
        self.assertFalse(api.draft)

    def test_incomplete_draft_never_promotes_latest(self) -> None:
        api = FakeReleaseAPI()
        api.omit_asset = True
        with self.assertRaisesRegex(release_api.ReleaseError, "asset count"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.latest, "previous")
        self.assertTrue(api.draft)

    def test_changed_asset_bytes_never_promote_latest(self) -> None:
        api = FakeReleaseAPI()
        api.corrupt_asset = "gooarchy.db"
        with self.assertRaisesRegex(release_api.ReleaseError, "byte readback differs"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.latest, "previous")

    def test_latest_change_during_upload_leaves_draft_unpublished(self) -> None:
        api = FakeReleaseAPI()
        api.latest_change_during_upload = "concurrent-release"
        with self.assertRaisesRegex(release_api.ReleaseError, "changed during upload"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.latest, "concurrent-release")
        self.assertTrue(api.draft)

    def test_extra_asset_is_rejected_before_remote_draft_creation(self) -> None:
        (self.assets / "unexpected.sig").write_bytes(b"extra")
        api = FakeReleaseAPI()
        with self.assertRaisesRegex(release_api.ReleaseError, "does not exactly match"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.assets, {})

    def test_manifest_payload_hash_mismatch_is_rejected_before_draft_creation(self) -> None:
        self.use_transfer_v2_manifest()
        (self.assets / "gooarchy.db").write_bytes(b"tampered database")
        api = FakeReleaseAPI()
        with self.assertRaisesRegex(release_api.ReleaseError, "manifest or signature receipt"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.assets, {})

    def test_transfer_base_must_still_be_latest_before_draft_creation(self) -> None:
        api = FakeReleaseAPI(base_tag="newer-release")
        with self.assertRaisesRegex(release_api.ReleaseError, "no longer matches the transfer base"):
            self.publish(api)
        self.assertEqual(api.promotions, 0)
        self.assertEqual(api.assets, {})

    def test_token_input_rejects_empty_or_multiline_values(self) -> None:
        for value in (b"", b"token\nsecond-line\n"):
            with self.subTest(value=value), self.assertRaises(release_api.ReleaseError):
                release_api.read_upload_token(io.BytesIO(value))

    def test_rest_request_keeps_token_in_authorization_header(self) -> None:
        class Response(io.BytesIO):
            status = 201
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.close()

        class Opener:
            request = None

            def open(self, request, timeout):
                self.request = request
                return Response(b'{"id":17}')

        api = release_api.GitHubReleaseAPI("synthetic-token")
        opener = Opener()
        api._opener = opener
        self.assertEqual(api._request_json("POST", "/releases", {"draft": True}), {"id": 17})
        self.assertEqual(opener.request.get_header("Authorization"), "Bearer synthetic-token")
        self.assertNotIn("synthetic-token", opener.request.full_url)
        self.assertEqual(opener.request.get_header("X-github-api-version"), release_api.API_VERSION)

    def test_asset_upload_includes_user_agent_header(self) -> None:
        asset_path = self.assets / "gooarchy.db"
        asset = release_api.Asset(
            name=asset_path.name,
            path=asset_path,
            size=asset_path.stat().st_size,
            sha256=digest(asset_path.read_bytes()),
        )

        class Response:
            status = 201

            def read(self, _limit: int) -> bytes:
                return json.dumps({"name": asset.name, "state": "uploaded", "size": asset.size}).encode()

        class Connection:
            def __init__(self) -> None:
                self.request: tuple[str, str] | None = None
                self.headers: list[tuple[str, str]] = []
                self.sent: list[bytes] = []
                self.closed = False

            def putrequest(self, method: str, target: str) -> None:
                self.request = (method, target)

            def putheader(self, name: str, value: str) -> None:
                self.headers.append((name, value))

            def endheaders(self) -> None:
                pass

            def send(self, body: bytes) -> None:
                self.sent.append(body)

            def getresponse(self) -> Response:
                return Response()

            def close(self) -> None:
                self.closed = True

        connection = Connection()
        upload_url = "https://uploads.github.com/repos/clickety-clacks/gooarchy/releases/17/assets{?name,label}"
        with patch.object(release_api.http.client, "HTTPSConnection", return_value=connection) as factory:
            result = release_api.GitHubReleaseAPI("synthetic-token").upload_asset(upload_url, 17, asset)

        factory.assert_called_once()
        self.assertEqual(
            connection.request,
            ("POST", "/repos/clickety-clacks/gooarchy/releases/17/assets?name=gooarchy.db"),
        )
        self.assertIn(("User-Agent", "Gooarchy-release-client"), connection.headers)
        self.assertIn(("Authorization", "Bearer synthetic-token"), connection.headers)
        self.assertEqual(b"".join(connection.sent), asset_path.read_bytes())
        self.assertEqual(result, {"name": asset.name, "state": "uploaded", "size": asset.size})
        self.assertTrue(connection.closed)

    def test_upload_endpoint_is_pinned_to_github_and_encodes_asset_names(self) -> None:
        valid = "https://uploads.github.com/repos/clickety-clacks/gooarchy/releases/17/assets{?name,label}"
        host, target, port = release_api.GitHubReleaseAPI._upload_target(valid, 17, "package+one.pkg.tar.zst")
        self.assertEqual(host, "uploads.github.com")
        self.assertEqual(target, "/repos/clickety-clacks/gooarchy/releases/17/assets?name=package%2Bone.pkg.tar.zst")
        self.assertIsNone(port)
        with self.assertRaises(release_api.ReleaseError):
            release_api.GitHubReleaseAPI._upload_target(
                "https://uploads.example.invalid/repos/clickety-clacks/gooarchy/releases/17/assets{?name}",
                17,
                "package.pkg.tar.zst",
            )


if __name__ == "__main__":
    unittest.main()

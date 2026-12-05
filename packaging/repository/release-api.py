#!/usr/bin/env python3
"""Publish a verified repository transfer through GitHub's Releases REST API."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPOSITORY = "clickety-clacks/gooarchy"
TRANSFER_MANIFEST_SCHEMAS = {
    "gooarchy-repository-transfer-v1",
    "gooarchy-repository-transfer-v2",
}
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}"
API_VERSION = "2026-03-10"
TOKEN_LIMIT = 8192
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
FINGERPRINT_RE = re.compile(r"^(?:[0-9A-F]{40}|[0-9A-F]{64})$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ASSET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+:-]*$")


class ReleaseError(Exception):
    """A safe-to-display release protocol failure."""


SCOTTLAND_PACKAGES = {"scottland", "scottland-omarchy", "scottland-sunlight"}
OMARCHY_INSTALL_ROUTES = {"readme", "one_line_installer", "github_pacman_u", "add_plugin"}


class HTTPFailure(ReleaseError):
    def __init__(self, status: int, method: str, path: str):
        super().__init__(f"GitHub Releases API returned HTTP {status} for {method} {path}.")
        self.status = status


@dataclass(frozen=True)
class Asset:
    name: str
    path: Path
    size: int
    sha256: str


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_upload_token(stream) -> str:
    raw = stream.read(TOKEN_LIMIT + 1)
    if len(raw) > TOKEN_LIMIT:
        raise ReleaseError("vault upload token exceeds the accepted input size.")
    try:
        token = raw.decode("ascii").strip()
    except UnicodeDecodeError as error:
        raise ReleaseError("vault upload token is not valid ASCII.") from error
    if not token or any(ord(character) < 33 or ord(character) > 126 for character in token):
        raise ReleaseError("vault upload token is empty or contains whitespace/control characters.")
    return token


def read_release_notes(path: Path) -> str:
    try:
        notes = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ReleaseError("release notes could not be read as UTF-8.") from error
    if not notes.strip():
        raise ReleaseError("release notes must not be empty.")
    return notes


def scottland_archive_hashes(packages: Any) -> dict[str, str]:
    if not isinstance(packages, list):
        raise ReleaseError("transfer manifest has an invalid package list.")
    hashes: dict[str, str] = {}
    for package in packages:
        if not isinstance(package, dict) or not isinstance(package.get("name"), str):
            raise ReleaseError("transfer manifest has an invalid package name.")
        name = package["name"]
        if name in SCOTTLAND_PACKAGES:
            digest = package.get("sha256")
            if name in hashes or not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                raise ReleaseError(f"transfer manifest has an invalid Scottland archive identity: {name}.")
            hashes[name] = digest
    return hashes


def receipt_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReleaseError("Omarchy VM evidence contains an invalid record.")
    return value


def receipt_archives(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list):
        raise ReleaseError("Omarchy VM evidence has an invalid archive list.")
    archives = {}
    for entry in value:
        row = receipt_object(entry)
        name = row.get("package")
        if not isinstance(name, str) or name not in SCOTTLAND_PACKAGES or name in archives:
            raise ReleaseError("Omarchy VM evidence has an unexpected or duplicate archive.")
        archives[name] = row
    return archives


def require_evidence_hash(value: Any) -> None:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ReleaseError("Omarchy VM evidence requires a file SHA-256.")


def core_module_hash(path: Path) -> str:
    member = "usr/lib/wayfire/libscottland.so"
    try:
        # Arch package archives can spell the same member with a leading ./.
        for name in (member, f"./{member}"):
            result = subprocess.run(
                ["bsdtar", "-xOf", str(path), name], capture_output=True, check=False
            )
            if result.returncode == 0 and result.stdout:
                return hashlib.sha256(result.stdout).hexdigest()
    except OSError as error:
        raise ReleaseError("could not read the Scottland Core module from the candidate archive.") from error
    raise ReleaseError("Scottland Core archive is missing the Wayfire module.")


def check_omarchy_install_evidence(
    manifest: dict[str, Any],
    manifest_sha256: str,
    signatures_path: Path,
    asset_dir: Path,
    evidence_path: Path | None,
) -> None:
    base = manifest.get("base")
    if base is not None and not isinstance(base, dict):
        raise ReleaseError("transfer manifest has an invalid base release.")
    before = scottland_archive_hashes(base.get("packages") if base is not None else [])
    after = scottland_archive_hashes(manifest.get("packages"))
    if before == after:
        return
    if evidence_path is None:
        raise ReleaseError("changed Scottland archives require exact signed-transfer Omarchy VM evidence.")
    try:
        evidence = receipt_object(json.loads(evidence_path.read_text(encoding="utf-8")))
        receipt_bytes = signatures_path.read_bytes()
        signatures = json.loads(receipt_bytes)["signatures"]
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ReleaseError("could not read the Omarchy VM evidence or signed receipt.") from error
    if evidence.get("schema") != "scottland.omarchy-install.v1":
        raise ReleaseError("Omarchy VM evidence must use scottland.omarchy-install.v1.")
    vm = receipt_object(evidence.get("vm"))
    if vm.get("architecture") != "x86_64" or vm.get("omarchy_version") != "4.5.0-3":
        raise ReleaseError("Omarchy VM evidence must cover stock x86_64 Omarchy 4.5.0-3.")
    require_evidence_hash(vm.get("image_sha256"))
    require_evidence_hash(receipt_object(evidence.get("run_evidence")).get("sha256"))
    if not isinstance(vm.get("wayfire_version"), str) or not vm["wayfire_version"].strip():
        raise ReleaseError("Omarchy VM evidence must include the observed Wayfire version.")

    payloads = receipt_object(evidence.get("payloads"))
    signed = receipt_object(payloads.get("gooarchy-signed-repo"))
    if signed.get("manifest_sha256") != manifest_sha256:
        raise ReleaseError("Omarchy VM evidence does not match the exact transfer manifest.")
    if signed.get("signature_receipt_sha256") != hashlib.sha256(receipt_bytes).hexdigest():
        raise ReleaseError("Omarchy VM evidence does not match the exact signature receipt.")

    packages = {row["name"]: row for row in manifest["packages"] if row["name"] in after}
    signature_hashes = {row["filename"]: row["signature_sha256"] for row in signatures}
    expected = {
        name: {
            "package": name,
            "version": row["version"],
            "architecture": row.get("architecture"),
            "archive_sha256": row["sha256"],
            "signature_sha256": signature_hashes[row["filename"]],
        }
        for name, row in packages.items()
    }
    signed_archives = receipt_archives(signed.get("archives"))
    if signed_archives != expected:
        raise ReleaseError("Omarchy VM evidence does not match the signed Scottland archives.")

    required = {"scottland", "scottland-omarchy"}
    if not required <= expected.keys():
        raise ReleaseError("Omarchy VM evidence requires candidate Core and Omarchy adapter archives.")
    candidate = receipt_object(evidence.get("candidate"))
    tag = candidate.get("scottland_tag")
    commit = candidate.get("scottland_commit")
    release_id = candidate.get("release_id")
    if (
        not isinstance(tag, str) or not TAG_RE.fullmatch(tag)
        or not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit)
        or not isinstance(release_id, str) or not release_id.strip()
    ):
        raise ReleaseError("Omarchy VM evidence is missing the candidate source or release identity.")
    changed_packages = [name for name, digest in after.items() if before.get(name) != digest]
    for name in changed_packages or ["scottland"]:
        revision = packages[name].get("source_revision")
        if not isinstance(revision, str):
            raise ReleaseError(f"Omarchy VM evidence cannot bind missing transfer source for {name}.")
        if revision != f"Scottland tag:{tag} (resolved {commit})" and not revision.startswith(
            f"upstream release asset; repository:clickety-clacks/scottland; tag:{tag}; commit:{commit}; "
        ):
            raise ReleaseError(f"Omarchy VM evidence does not match the transfer source for {name}.")

    github = receipt_archives(payloads["scottland-github"]) if "scottland-github" in payloads else {}
    if "scottland-github" in payloads and (
        github.keys() != expected.keys()
        or any(
            any(row.get(key) != value for key, value in expected[name].items() if key != "signature_sha256")
            for name, row in github.items()
        )
    ):
        raise ReleaseError("Omarchy VM evidence claims both channels with different Scottland archives.")

    routes = receipt_object(evidence.get("routes"))
    if set(routes) != OMARCHY_INSTALL_ROUTES:
        raise ReleaseError("Omarchy VM evidence must cover exactly the four public install routes.")
    core_path = asset_dir / packages["scottland"]["filename"]
    try:
        if sha256_file(core_path) != after["scottland"]:
            raise ReleaseError("Scottland Core archive differs from the signed transfer.")
    except OSError as error:
        raise ReleaseError("could not read the signed Scottland Core archive.") from error
    module_sha256 = core_module_hash(core_path)
    for route, result in routes.items():
        result = receipt_object(result)
        if result.get("result") != "pass" or result.get("loaded_core_sha256") != module_sha256:
            raise ReleaseError(f"Omarchy VM evidence does not show the candidate Core running through {route}.")
        for key in ("install_evidence", "desktop_evidence"):
            require_evidence_hash(receipt_object(result.get(key)).get("sha256"))
        installed = receipt_archives(result.get("installed_packages"))
        if not required <= installed.keys() or result.get("adapter_version") != expected["scottland-omarchy"]["version"]:
            raise ReleaseError(f"Omarchy VM evidence is missing the installed Core or adapter through {route}.")
        for name, row in installed.items():
            if name not in expected or any(
                row.get(key) != value for key, value in expected[name].items() if key != "signature_sha256"
            ):
                raise ReleaseError(f"Omarchy VM evidence has a different installed archive through {route}: {name}.")
            route_signature = row.get("signature_sha256")
            if route_signature is not None or route != "github_pacman_u":
                require_evidence_hash(route_signature)
                allowed = {expected[name]["signature_sha256"]}
                if route == "github_pacman_u" and name in github and "signature_sha256" in github[name]:
                    allowed.add(github[name]["signature_sha256"])
                if route_signature not in allowed:
                    raise ReleaseError(f"Omarchy VM evidence has a different installed signature through {route}: {name}.")


def read_transfer_manifest(manifest_path: Path, expected_manifest_sha256: str) -> dict[str, Any]:
    if not SHA256_RE.fullmatch(expected_manifest_sha256):
        raise ReleaseError("manifest SHA-256 must be 64 lowercase hexadecimal digits.")
    try:
        if sha256_file(manifest_path) != expected_manifest_sha256:
            raise ReleaseError("transfer manifest SHA-256 does not match the supplied value.")
    except OSError as error:
        raise ReleaseError("transfer manifest could not be hashed.") from error
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ReleaseError("transfer manifest is unreadable or invalid JSON.") from error
    if not isinstance(manifest, dict) or manifest.get("schema") not in TRANSFER_MANIFEST_SCHEMAS:
        raise ReleaseError("transfer manifest schema is unsupported.")
    return manifest


def prepare_assets(
    manifest_path: Path,
    signatures_path: Path,
    asset_dir: Path,
    expected_manifest_sha256: str,
    expected_signer_role: str,
) -> tuple[dict[str, Any], list[Asset]]:
    if manifest_path.is_symlink() or signatures_path.is_symlink() or asset_dir.is_symlink():
        raise ReleaseError("manifest, signature receipt, and asset directory must not be symlinks.")
    try:
        manifest_path = manifest_path.resolve(strict=True)
        signatures_path = signatures_path.resolve(strict=True)
        asset_dir = asset_dir.resolve(strict=True)
    except OSError as error:
        raise ReleaseError("manifest, signature receipt, or release asset directory is unavailable.") from error
    if not asset_dir.is_dir() or asset_dir.is_symlink():
        raise ReleaseError("release asset path must be a regular directory.")
    if not manifest_path.is_file():
        raise ReleaseError("transfer manifest must be a regular file.")
    if not signatures_path.is_file():
        raise ReleaseError("signature receipt must be a regular file.")
    manifest = read_transfer_manifest(manifest_path, expected_manifest_sha256)
    if manifest.get("repository") != REPOSITORY:
        raise ReleaseError("transfer manifest names a different release repository.")
    if not COMMIT_RE.fullmatch(str(manifest.get("source_commit", ""))) or not COMMIT_RE.fullmatch(
        str(manifest.get("source_tree", ""))
    ):
        raise ReleaseError("transfer manifest has an invalid source identity.")
    fingerprint = manifest.get("signing_fingerprint")
    if not isinstance(fingerprint, str) or not FINGERPRINT_RE.fullmatch(fingerprint):
        raise ReleaseError("transfer manifest has an invalid signing fingerprint.")
    packages = manifest.get("packages")
    if not isinstance(packages, list) or not packages:
        raise ReleaseError("transfer manifest has no package records.")
    database = manifest.get("database")
    if (
        not isinstance(database, dict)
        or database.get("filename") != "gooarchy.db"
        or not isinstance(database.get("sha256"), str)
        or not SHA256_RE.fullmatch(database["sha256"])
    ):
        raise ReleaseError("transfer manifest has an invalid repository database record.")
    payload_hashes = {"gooarchy.db": database["sha256"]}
    filenames = ["gooarchy.db"]
    seen: set[str] = set()
    for package in packages:
        if not isinstance(package, dict):
            raise ReleaseError("transfer manifest has an invalid package record.")
        name = package.get("filename")
        if not isinstance(name, str) or not ASSET_RE.fullmatch(name) or ".." in name or name.endswith("."):
            raise ReleaseError("transfer manifest contains an unsafe package filename.")
        package_hash = package.get("sha256")
        if (
            name in seen
            or name == "gooarchy.db"
            or name.endswith(".sig")
            or f"{name}.sig" in seen
            or not isinstance(package_hash, str)
            or not SHA256_RE.fullmatch(package_hash)
        ):
            raise ReleaseError("transfer manifest contains duplicate package filenames.")
        seen.add(name)
        payload_hashes[name] = package_hash
        filenames.append(name)
    try:
        receipt = json.loads(signatures_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ReleaseError("signature receipt is unreadable or invalid JSON.") from error
    if (
        not isinstance(receipt, dict)
        or set(receipt) != {"schema", "manifest_sha256", "signer_role", "signing_fingerprint", "signatures"}
        or receipt.get("schema") != "gooarchy-repository-signatures-v1"
        or receipt.get("manifest_sha256") != expected_manifest_sha256
        or receipt.get("signer_role") != expected_signer_role
        or receipt.get("signing_fingerprint") != fingerprint
        or not isinstance(receipt.get("signatures"), list)
    ):
        raise ReleaseError("signature receipt does not match the verified transfer and signer role.")
    signature_hashes: dict[str, str] = {}
    for item in receipt["signatures"]:
        if not isinstance(item, dict) or set(item) != {
            "filename", "payload_sha256", "signature_filename", "signature_sha256"
        }:
            raise ReleaseError("signature receipt has an invalid asset entry.")
        filename = item.get("filename")
        signature_filename = item.get("signature_filename")
        signature_hash = item.get("signature_sha256")
        if (
            not isinstance(filename, str)
            or filename not in payload_hashes
            or item.get("payload_sha256") != payload_hashes.get(filename)
            or signature_filename != f"{filename}.sig"
            or not isinstance(signature_hash, str)
            or not SHA256_RE.fullmatch(signature_hash)
            or filename in signature_hashes
        ):
            raise ReleaseError("signature receipt does not bind the complete package and database set.")
        signature_hashes[filename] = signature_hash
    if set(signature_hashes) != set(payload_hashes):
        raise ReleaseError("signature receipt does not cover every package and database asset.")
    expected_hashes = dict(payload_hashes)
    expected_hashes.update({f"{name}.sig": value for name, value in signature_hashes.items()})
    filenames.extend(f"{name}.sig" for name in filenames.copy())
    expected_names = set(filenames)
    actual_paths = list(asset_dir.iterdir())
    if any(path.is_symlink() or not path.is_file() for path in actual_paths):
        raise ReleaseError("release asset directory contains a non-regular entry.")
    if {path.name for path in actual_paths} != expected_names or len(actual_paths) != len(expected_names):
        raise ReleaseError("release asset directory does not exactly match the signed package and database set.")
    assets = []
    for path in sorted(actual_paths, key=lambda item: item.name):
        actual_hash = sha256_file(path)
        if actual_hash != expected_hashes[path.name]:
            raise ReleaseError(f"local release asset differs from its manifest or signature receipt: {path.name}.")
        assets.append(Asset(path.name, path, path.stat().st_size, actual_hash))
    return manifest, assets


class GitHubReleaseAPI:
    def __init__(self, token: str):
        self._token = token
        self._opener = urllib.request.build_opener(NoRedirect())

    def _request_json(self, method: str, path: str, value: dict[str, Any] | None = None) -> Any:
        body = json.dumps(value, separators=(",", ":")).encode("utf-8") if value is not None else None
        request = urllib.request.Request(
            f"{API_ROOT}{path}",
            data=body,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "Gooarchy-release-client",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
        )
        try:
            with self._opener.open(request, timeout=90) as response:
                data = response.read(8 * 1024 * 1024 + 1)
                if len(data) > 8 * 1024 * 1024:
                    raise ReleaseError("GitHub Releases API response exceeded its size limit.")
                try:
                    return json.loads(data.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as error:
                    raise ReleaseError("GitHub Releases API returned invalid JSON.") from error
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            raise HTTPFailure(status, method, path) from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ReleaseError(f"GitHub Releases API request failed for {method} {path}.") from error

    def current_latest(self) -> str:
        path = "/releases/latest"
        try:
            release = self._request_json("GET", path)
        except HTTPFailure as error:
            if error.status != 404:
                raise
            repository = self._request_json("GET", "")
            full_name = repository.get("full_name") if isinstance(repository, dict) else None
            if not isinstance(full_name, str) or full_name.lower() != REPOSITORY:
                raise ReleaseError("latest release lookup returned 404 and the repository identity did not verify.")
            return ""
        if (
            not isinstance(release, dict)
            or release.get("draft") is not False
            or release.get("prerelease") is not False
            or not isinstance(release.get("tag_name"), str)
            or not TAG_RE.fullmatch(release["tag_name"])
        ):
            raise ReleaseError("GitHub latest-release response is not a published stable release.")
        return release["tag_name"]

    def published_base_assets(self, tag: str) -> list[dict[str, Any]]:
        encoded = urllib.parse.quote(tag, safe="")
        release = self._request_json("GET", f"/releases/tags/{encoded}")
        if (
            not isinstance(release, dict)
            or release.get("tag_name") != tag
            or release.get("draft") is not False
            or release.get("prerelease") is not False
            or type(release.get("id")) is not int
            or release["id"] < 1
        ):
            raise ReleaseError("GitHub did not return the published transfer base.")
        return self.release_assets(release["id"])

    def tag_exists(self, tag: str) -> bool:
        encoded = urllib.parse.quote(tag, safe="")
        try:
            self._request_json("GET", f"/releases/tags/{encoded}")
            return True
        except HTTPFailure as error:
            if error.status == 404:
                return False
            raise

    def create_draft(self, tag: str, source_commit: str, title: str, body: str) -> dict[str, Any]:
        result = self._request_json(
            "POST",
            "/releases",
            {
                "tag_name": tag,
                "target_commitish": source_commit,
                "name": title,
                "body": body,
                "draft": True,
                "prerelease": False,
                "make_latest": "false",
                "generate_release_notes": False,
            },
        )
        if not isinstance(result, dict):
            raise ReleaseError("GitHub did not return a release record for the draft.")
        return result

    @staticmethod
    def _upload_target(upload_url: str, release_id: int, name: str) -> tuple[str, str, int | None]:
        base = upload_url.partition("{?")[0]
        parsed = urllib.parse.urlsplit(base)
        expected_path = f"/repos/{REPOSITORY}/releases/{release_id}/assets"
        if (
            parsed.scheme != "https"
            or parsed.hostname != "uploads.github.com"
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != expected_path
            or parsed.query
            or parsed.fragment
        ):
            raise ReleaseError("GitHub draft supplied an unexpected asset upload endpoint.")
        query = urllib.parse.urlencode({"name": name})
        return parsed.hostname, f"{parsed.path}?{query}", parsed.port

    def upload_asset(self, upload_url: str, release_id: int, asset: Asset) -> dict[str, Any]:
        host, target, port = self._upload_target(upload_url, release_id, asset.name)
        connection = http.client.HTTPSConnection(
            host,
            port=port,
            timeout=180,
            context=ssl.create_default_context(),
        )
        try:
            connection.putrequest("POST", target)
            connection.putheader("Accept", "application/vnd.github+json")
            connection.putheader("User-Agent", "Gooarchy-release-client")
            connection.putheader("Authorization", f"Bearer {self._token}")
            connection.putheader("X-GitHub-Api-Version", API_VERSION)
            connection.putheader("Content-Type", "application/octet-stream")
            connection.putheader("Content-Length", str(asset.size))
            connection.endheaders()
            with asset.path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    connection.send(block)
            response = connection.getresponse()
            data = response.read(2 * 1024 * 1024 + 1)
            if response.status != 201:
                raise HTTPFailure(response.status, "POST", "/release-assets")
            if len(data) > 2 * 1024 * 1024:
                raise ReleaseError("GitHub asset upload response exceeded its size limit.")
            try:
                result = json.loads(data.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as error:
                raise ReleaseError("GitHub asset upload returned invalid JSON.") from error
            if not isinstance(result, dict):
                raise ReleaseError("GitHub asset upload returned an invalid asset record.")
            return result
        except (OSError, http.client.HTTPException, TimeoutError) as error:
            raise ReleaseError(f"GitHub asset upload failed for {asset.name}.") from error
        finally:
            connection.close()

    def release_assets(self, release_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        page = 1
        while True:
            records = self._request_json(
                "GET", f"/releases/{release_id}/assets?per_page=100&page={page}"
            )
            if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
                raise ReleaseError("GitHub returned an invalid release asset list.")
            result.extend(records)
            if len(records) < 100:
                return result
            page += 1
            if page > 1000:
                raise ReleaseError("GitHub release asset pagination exceeded its safety limit.")

    @staticmethod
    def _validate_download_url(value: str) -> None:
        parsed = urllib.parse.urlsplit(value)
        host = (parsed.hostname or "").lower()
        accepted = (
            host == "github.com"
            or host == "github-cloud.s3.amazonaws.com"
            or host.endswith(".githubusercontent.com")
        )
        if (
            parsed.scheme != "https"
            or not accepted
            or parsed.username is not None
            or parsed.password is not None
            or not parsed.path
        ):
            raise ReleaseError("GitHub supplied an unexpected release asset download location.")

    def read_asset_digest(self, asset_id: int) -> tuple[str, int]:
        path = f"/releases/assets/{asset_id}"
        request = urllib.request.Request(
            f"{API_ROOT}{path}",
            headers={
                "Accept": "application/octet-stream",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "Gooarchy-release-client",
            },
        )
        redirect: str | None = None
        direct_response = None
        try:
            direct_response = self._opener.open(request, timeout=90)
        except urllib.error.HTTPError as error:
            if error.code != 302:
                status = error.code
                error.close()
                raise HTTPFailure(status, "GET", path) from None
            redirect = error.headers.get("Location")
            error.close()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ReleaseError("GitHub release asset readback request failed.") from error

        digest = hashlib.sha256()
        size = 0
        try:
            if direct_response is not None:
                if "json" in direct_response.headers.get("Content-Type", "").lower():
                    raise ReleaseError("GitHub returned asset metadata instead of asset bytes.")
                stream = direct_response
            else:
                if not redirect:
                    raise ReleaseError("GitHub asset readback redirect omitted its location.")
                self._validate_download_url(redirect)
                stream = urllib.request.urlopen(urllib.request.Request(redirect), timeout=180)
            with stream:
                if direct_response is None:
                    self._validate_download_url(stream.geturl())
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
                    size += len(block)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            raise HTTPFailure(status, "GET", "/asset-download") from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ReleaseError("GitHub release asset byte readback failed.") from error
        return digest.hexdigest(), size

    def get_release(self, release_id: int) -> dict[str, Any]:
        result = self._request_json("GET", f"/releases/{release_id}")
        if not isinstance(result, dict):
            raise ReleaseError("GitHub returned an invalid release record.")
        return result

    def promote_latest(self, release_id: int) -> dict[str, Any]:
        result = self._request_json(
            "PATCH",
            f"/releases/{release_id}",
            {"draft": False, "make_latest": "true"},
        )
        if not isinstance(result, dict):
            raise ReleaseError("GitHub returned an invalid release promotion record.")
        return result


def verify_published_base(api: GitHubReleaseAPI, base: dict[str, Any]) -> None:
    expected = {"gooarchy.db": base.get("database_sha256"), "gooarchy.db.sig": None}
    packages = base.get("packages")
    if not isinstance(packages, list):
        raise ReleaseError("transfer manifest has an invalid base package list.")
    for package in packages:
        if not isinstance(package, dict):
            raise ReleaseError("transfer manifest has an invalid base package record.")
        filename = package.get("filename")
        if (
            not isinstance(filename, str)
            or not ASSET_RE.fullmatch(filename)
            or filename in expected
            or f"{filename}.sig" in expected
        ):
            raise ReleaseError("transfer manifest has an invalid base package filename.")
        expected[filename] = package.get("sha256")
        expected[f"{filename}.sig"] = package.get("signature_sha256")
    if any(
        not isinstance(value, str) or not SHA256_RE.fullmatch(value)
        for name, value in expected.items() if name != "gooarchy.db.sig"
    ):
        raise ReleaseError("transfer manifest has an invalid base asset digest.")

    listed = api.published_base_assets(base["release_tag"])
    names = [asset.get("name") for asset in listed]
    if any(not isinstance(name, str) for name in names) or len(names) != len(expected) or set(names) != expected.keys():
        raise ReleaseError("the published base does not contain the exact transfer base asset set.")
    for asset in listed:
        name = asset["name"]
        asset_id = asset.get("id")
        if asset.get("state") != "uploaded" or type(asset_id) is not int or asset_id < 1:
            raise ReleaseError(f"published base asset metadata is incomplete for {name}.")
        expected_hash = expected[name]
        if expected_hash is None:
            continue
        remote_digest = asset.get("digest")
        if remote_digest is None:
            actual_hash, _ = api.read_asset_digest(asset_id)
            remote_digest = f"sha256:{actual_hash}"
        if remote_digest != f"sha256:{expected_hash}":
            raise ReleaseError(f"the published base asset digest differs for {name}.")


def publish_release(
    api: GitHubReleaseAPI,
    *,
    manifest_path: Path,
    signatures_path: Path,
    asset_dir: Path,
    manifest_sha256: str,
    release_tag: str,
    source_commit: str,
    source_tree: str,
    signer_role: str,
    release_notes: str,
    omarchy_install_evidence: Path | None = None,
) -> None:
    if not TAG_RE.fullmatch(release_tag) or ".." in release_tag:
        raise ReleaseError("release tag is invalid.")
    if not COMMIT_RE.fullmatch(source_commit) or not COMMIT_RE.fullmatch(source_tree):
        raise ReleaseError("release source identity is invalid.")
    if signer_role not in {"primary", "backup"}:
        raise ReleaseError("signature receipt has an invalid signer role.")
    if not release_notes.strip():
        raise ReleaseError("release notes must not be empty.")
    manifest, assets = prepare_assets(
        manifest_path, signatures_path, asset_dir, manifest_sha256, signer_role
    )
    if manifest["source_commit"] != source_commit or manifest["source_tree"] != source_tree:
        raise ReleaseError("transfer source identity changed before upload.")
    expected_base = ""
    if manifest.get("base") is not None:
        if not isinstance(manifest["base"], dict) or not isinstance(
            manifest["base"].get("release_tag"), str
        ):
            raise ReleaseError("transfer manifest has an invalid base release.")
        expected_base = manifest["base"]["release_tag"]
    if api.current_latest() != expected_base:
        raise ReleaseError("the published latest release no longer matches the transfer base.")
    if manifest.get("base") is not None:
        verify_published_base(api, manifest["base"])
    check_omarchy_install_evidence(manifest, manifest_sha256, signatures_path, asset_dir, omarchy_install_evidence)
    if api.tag_exists(release_tag):
        raise ReleaseError("the generated release tag already exists; refusing to overwrite it.")
    title = f"Gooarchy package repository {release_tag}"
    draft = api.create_draft(release_tag, source_commit, title, release_notes)
    release_id = draft.get("id")
    upload_url = draft.get("upload_url")
    if (
        not isinstance(release_id, int)
        or release_id < 1
        or draft.get("tag_name") != release_tag
        or draft.get("draft") is not True
        or draft.get("prerelease") is not False
        or not isinstance(upload_url, str)
    ):
        raise ReleaseError("GitHub did not create the expected unpublished release draft.")

    for asset in assets:
        result = api.upload_asset(upload_url, release_id, asset)
        if (
            result.get("name") != asset.name
            or result.get("state") != "uploaded"
            or result.get("size") != asset.size
        ):
            raise ReleaseError(f"GitHub did not confirm complete upload of {asset.name}.")

    listed = api.release_assets(release_id)
    if len(listed) != len(assets):
        raise ReleaseError("draft release asset count does not match the complete repository set.")
    listed_by_name: dict[str, dict[str, Any]] = {}
    for record in listed:
        name = record.get("name")
        if not isinstance(name, str) or name in listed_by_name:
            raise ReleaseError("draft release contains an invalid or duplicate asset name.")
        listed_by_name[name] = record
    if set(listed_by_name) != {asset.name for asset in assets}:
        raise ReleaseError("draft release does not contain the exact package, signature, and database set.")
    for asset in assets:
        record = listed_by_name[asset.name]
        asset_id = record.get("id")
        if (
            not isinstance(asset_id, int)
            or record.get("state") != "uploaded"
            or record.get("size") != asset.size
        ):
            raise ReleaseError(f"draft release metadata is incomplete for {asset.name}.")
        remote_digest = record.get("digest")
        if remote_digest is not None and remote_digest != f"sha256:{asset.sha256}":
            raise ReleaseError(f"GitHub's asset digest differs for {asset.name}.")
        actual_digest, actual_size = api.read_asset_digest(asset_id)
        if actual_size != asset.size or actual_digest != asset.sha256:
            raise ReleaseError(f"draft release byte readback differs for {asset.name}.")

    current_draft = api.get_release(release_id)
    if (
        current_draft.get("tag_name") != release_tag
        or current_draft.get("draft") is not True
        or current_draft.get("prerelease") is not False
    ):
        raise ReleaseError("draft release identity or unpublished state changed before promotion.")
    if api.current_latest() != expected_base:
        raise ReleaseError("published latest changed during upload; leaving this draft unpublished.")

    promotion_error: ReleaseError | None = None
    try:
        api.promote_latest(release_id)
    except ReleaseError as error:
        promotion_error = error
    if promotion_error is not None and api.current_latest() != release_tag:
        raise ReleaseError("release promotion was not confirmed; the latest release was not advanced.") from None
    published = api.get_release(release_id)
    if (
        published.get("tag_name") != release_tag
        or published.get("draft") is not False
        or published.get("prerelease") is not False
    ):
        raise ReleaseError("promoted release did not read back as the expected published release.")
    if api.current_latest() != release_tag:
        raise ReleaseError("verified release was published but did not become the repository latest.")
    print(f"Published complete repository release {release_tag} as latest from Gooarchy {source_commit}.")
    print(f"Transfer manifest SHA-256: {manifest_sha256}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    publish_parser = subparsers.add_parser("publish")
    evidence_parser = subparsers.add_parser("check-omarchy-install")
    for command_parser in (publish_parser, evidence_parser):
        command_parser.add_argument("--manifest", type=Path, required=True)
        command_parser.add_argument("--signatures", type=Path, required=True)
        command_parser.add_argument("--manifest-sha256", required=True)
        command_parser.add_argument("--omarchy-install-evidence", type=Path)
        command_parser.add_argument("--assets-dir", type=Path, required=True)
    publish_parser.add_argument("--release-tag", required=True)
    publish_parser.add_argument("--source-commit", required=True)
    publish_parser.add_argument("--source-tree", required=True)
    publish_parser.add_argument("--signer-role", choices=("primary", "backup"), required=True)
    publish_parser.add_argument("--release-notes", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "check-omarchy-install":
            manifest = read_transfer_manifest(arguments.manifest, arguments.manifest_sha256)
            check_omarchy_install_evidence(
                manifest, arguments.manifest_sha256, arguments.signatures,
                arguments.assets_dir, arguments.omarchy_install_evidence
            )
            return 0
        if sys.stdin.isatty():
            print("release upload refused: provide the approved vault token on standard input.", file=sys.stderr)
            return 2
        release_notes = read_release_notes(arguments.release_notes)
        token = read_upload_token(sys.stdin.buffer)
        publish_release(
            GitHubReleaseAPI(token),
            manifest_path=arguments.manifest,
            signatures_path=arguments.signatures,
            asset_dir=arguments.assets_dir,
            manifest_sha256=arguments.manifest_sha256,
            release_tag=arguments.release_tag,
            source_commit=arguments.source_commit,
            source_tree=arguments.source_tree,
            signer_role=arguments.signer_role,
            release_notes=release_notes,
            omarchy_install_evidence=arguments.omarchy_install_evidence,
        )
    except ReleaseError as error:
        print(f"release upload refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Exercise explicit signer roles and the separately invoked upload boundary."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from repository_omarchy_receipt_fixture import CORE_MODULE, SOURCE_REVISION, make_receipt

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = sorted({
    "gooarchy",
    "gooarchy-flavorings",
    "scottland",
    "scottland-omarchy",
    "xdg-desktop-portal-wlr-gooarchy",
    "linux-gooarchy",
    "linux-gooarchy-headers",
})
VERSION = "1.0.0-1"
# A made-up machine name; the fixture adds its digest to its own copy of the check.
HOST = "quillfen"
HOST_DIGEST = hashlib.sha256(HOST.encode()).hexdigest()
SKILL = "usr/share/gooarchy/agents/skills/gooarchy/SKILL.md"
CUSTOMER_FILES = {
    "usr/bin/gooarchy": b"#!/bin/sh\necho 'Usage: gooarchy TOOL [ARGS...]'\n",
    "usr/bin/gooarchy-look": b"#!/bin/sh\necho 'Usage: gooarchy-look list [--json]'\n",
    SKILL: b"Read `/usr/share/gooarchy/agents/skills/gooarchy/SKILL.md`, then run `gooarchy look list --json`.\n"
           b"Settings are in `~/.config/gooarchy/look.json`; replace `/usr/share/gooarchy/<name>`.\n"
           b"Quillfens and requillfened are ordinary words that contain a machine name.\n",
}
# Another package's own file, which says nothing about the gooarchy package.
OTHER_FILES = {"gooarchy-flavorings": {"usr/share/doc/gooarchy-flavorings/README.md": b"Edit `~/.config/x/elsewhere.toml`.\n"}}
# One of each reference that a customer could not follow, and the quote that names it.
DEAD_REFERENCES = {
    b"Tracked in wi_0123abcd.": "wi_0123abcd",
    b"See http://203.0.113.5/help": "http://203.0.113.5/help",
    b"Edit `/usr/share/gooarchy/missing.ini`.": "/usr/share/gooarchy/missing.ini",
    b"Read `docs/missing.md`.": "docs/missing.md",
    b"Run `gooarchy look list --missing`.": "gooarchy look list --missing",
    b"Run `gooarchy missing`.": "gooarchy missing",
    b"Run `sudo gooarchy-look list --absent`.": "sudo gooarchy-look list --absent",
    b"Run `LANG=C env gooarchy-look list --gone`.": "LANG=C env gooarchy-look list --gone",
    b"Run `exec gooarchy-look list --lost`.": "exec gooarchy-look list --lost",
    b"Edit `elsewhere.toml`.": "elsewhere.toml",
    b"See http://1.1.1.1/refused": "http://1.1.1.1/refused",
    b"Use the `missing` skill.": "missing",
}
# The machine name as prose, a program comment, a host:port value and an SSH argument.
HOST_FILES = {
    "usr/share/doc/gooarchy/HOSTS.md": b"Built on Quillfen, then copied.\n",
    "usr/bin/gooarchy-sync": b"#!/bin/sh\n# Mirrors quillfen nightly\ntrue\n",
    "usr/share/gooarchy/hub.conf": b"hub = quillfen:4390\n",
    "usr/share/gooarchy/remote.conf": b"remote = ssh builder@QUILLFEN\n",
}
FLAVORINGS_HOST_FILE = "usr/share/doc/gooarchy-flavorings/HOSTS.md"
PRIMARY_REF = "op://test/vault/primary/private-key"
BACKUP_REF = "op://test/vault/backup/private-key"


def run(command: list[str], *, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=check, capture_output=True, text=True, env=env)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# A program may request an address that turns away this check; a reader may not be sent to one.
FETCH = "usr/bin/gooarchy-fetch"
FETCH_SCRIPT = b"""#!/bin/sh
# Described at http://1.1.1.1/refused-comment
curl http://1.1.1.1/refused-request
echo "See http://1.1.1.1/refused-message"
"""


class PublicWeb(BaseHTTPRequestHandler):
    """Stands in, as an HTTP proxy, for public servers."""

    def do_GET(self) -> None:
        self.send_response(403 if "refused" in self.path else 200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def create_package(path: Path, name: str, files: dict[str, bytes] | None = None) -> None:
    body = (
        f"pkgname = {name}\n"
        f"pkgver = {VERSION}\n"
        "arch = any\n"
        "packager = Gooarchy\n"
    ).encode()
    import io
    with tarfile.open(path, "w") as archive:
        item = tarfile.TarInfo(".PKGINFO")
        item.size = len(body)
        archive.addfile(item, io.BytesIO(body))
        if name == "scottland":
            core = tarfile.TarInfo("usr/lib/wayfire/libscottland.so")
            core.size = len(CORE_MODULE)
            archive.addfile(core, io.BytesIO(CORE_MODULE))
        for member, content in (files or {}).items():
            item = tarfile.TarInfo(member)
            item.size = len(content)
            item.mode = 0o755 if "/bin/" in member else 0o644
            archive.addfile(item, io.BytesIO(content))


def create_database(path: Path, records: list[tuple[str, str, str]]) -> None:
    import io
    with tarfile.open(path, "w:gz") as archive:
        for name, version, filename in records:
            body = f"%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%FILENAME%\n{filename}\n".encode()
            item = tarfile.TarInfo(f"{name}-{version}/desc")
            item.size = len(body)
            archive.addfile(item, io.BytesIO(body))


class SignAndUploadTests(unittest.TestCase):
    customer_files = CUSTOMER_FILES
    other_files = OTHER_FILES

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="gooarchy-signer-test-")
        self.root = Path(self.temp.name)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.bundle = self.root / "transfer"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "release-state.json"
        self.releases = self.root / "releases"
        self.drafts = self.root / "drafts"
        self.releases.mkdir()
        self.drafts.mkdir()
        self.key_home = self.root / "key-home"
        self.key_home.mkdir(mode=0o700)
        self.secret_key = self.root / "test-secret.asc"
        self.release_notes = self.root / "release-notes.md"
        self.release_notes.write_text(
            "Synthetic package repository release notes.\n", encoding="utf-8"
        )
        self.base_env = os.environ.copy()
        self.base_env.update({
            "GOOARCHY_TEST_RELEASE_STATE": str(self.state),
            "GOOARCHY_TEST_RELEASES": str(self.releases),
            "GOOARCHY_TEST_DRAFTS": str(self.drafts),
            "GOOARCHY_TEST_SECRET_KEY": str(self.secret_key),
            "GOOARCHY_TEST_UPLOAD_TOKEN_REF": "op://test/vault/release/credential",
            "GOOARCHY_RELEASE_UPLOAD_TOKEN_REF": "op://test/vault/release/credential",
            "PATH": f"{self.bin}:{os.environ['PATH']}",
        })
        self.install_test_commands()
        self.create_key()
        self.create_checkout_and_transfer()
        self.receipt = self.root / "customer-check.json"
        self.signed_primary = self.root / "signed-primary"
        signed = self.sign("primary", self.signed_primary)
        self.assertEqual(signed.returncode, 0, signed.stdout + signed.stderr)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def install_test_commands(self) -> None:
        bsdtar = self.bin / "bsdtar"
        bsdtar.write_text("""#!/usr/bin/env python3
import sys, tarfile
if len(sys.argv) != 4 or sys.argv[1] != '-xOf': raise SystemExit(2)
with tarfile.open(sys.argv[2], 'r:*') as archive:
    stream = archive.extractfile(sys.argv[3])
    if stream is None: raise SystemExit(1)
    sys.stdout.buffer.write(stream.read())
""")
        bsdtar.chmod(0o755)
        op = self.bin / "op"
        op.write_text("""#!/usr/bin/env bash
set -euo pipefail
[[ ${1:-} == read && $# == 2 ]] || exit 2
if [[ ${2:-} == ${GOOARCHY_TEST_EXPECT_KEY_REF:-} ]]; then
  cat "$GOOARCHY_TEST_SECRET_KEY"
elif [[ ${2:-} == ${GOOARCHY_TEST_UPLOAD_TOKEN_REF:-} ]]; then
  printf 'synthetic-release-token\\n'
else
  exit 2
fi
""")
        op.chmod(0o755)
        curl = self.bin / "curl"
        curl.write_text("""#!/usr/bin/env python3
import pathlib, sys
args = sys.argv[1:]
try:
    output = pathlib.Path(args[args.index('--output') + 1])
    output.write_bytes(b'')
except (ValueError, IndexError):
    raise SystemExit(2)
if not args or not args[-1].endswith('/releases/latest'):
    raise SystemExit(2)
sys.stdout.write('404')
""")
        curl.chmod(0o755)

    def create_key(self) -> None:
        run([
            "gpg", "--homedir", str(self.key_home), "--batch", "--pinentry-mode", "loopback",
            "--passphrase", "", "--quick-generate-key", "Gooarchy transfer test", "ed25519", "sign", "0",
        ])
        listing = run([
            "gpg", "--homedir", str(self.key_home), "--batch", "--with-colons",
            "--list-secret-keys", "--with-fingerprint",
        ]).stdout
        self.fingerprint = next(line.split(":")[9].upper() for line in listing.splitlines() if line.startswith("fpr:"))
        public_key = run([
            "gpg", "--homedir", str(self.key_home), "--batch", "--armor", "--export", self.fingerprint,
        ]).stdout
        secret_key = run([
            "gpg", "--homedir", str(self.key_home), "--batch", "--armor", "--export-secret-keys", self.fingerprint,
        ]).stdout
        keys = self.checkout / "packaging/keys"
        keys.mkdir(parents=True)
        (keys / "gooarchy.asc").write_text(public_key)
        (keys / "gooarchy.fingerprint").write_text(self.fingerprint + "\n")
        self.secret_key.write_text(secret_key)
        self.secret_key.chmod(0o600)

    def create_checkout_and_transfer(self) -> None:
        repository = self.checkout / "packaging/repository"
        repository.mkdir(parents=True)
        for name in ("sign.sh", "upload.sh", "repository-protocol.py", "read-db.py",
                     "customer-check.py", "customer-check-allowlist.json"):
            shutil.copy2(ROOT / "packaging/repository" / name, repository / name)
        checker = repository / "customer-check.py"
        source = checker.read_text()
        self.assertEqual(source.count("HOST_NAMES = {\n"), 1)
        checker.write_text(source.replace("HOST_NAMES = {\n", f'HOST_NAMES = {{\n    "{HOST_DIGEST}",\n'))
        shutil.copy2(ROOT / "packaging/repository/release-api.py", repository / "release-api-real.py")
        (repository / "release-api.py").write_text("""#!/usr/bin/env python3
import argparse, hashlib, json, os, shutil, sys
from pathlib import Path
if sys.argv[1] == 'check-omarchy-install':
    os.execv(sys.executable, [sys.executable, str(Path(__file__).with_name('release-api-real.py')), *sys.argv[1:]])
parser = argparse.ArgumentParser()
sub = parser.add_subparsers(dest='command', required=True)
publish = sub.add_parser('publish')
for name in ('manifest', 'signatures', 'assets-dir', 'manifest-sha256', 'release-tag', 'source-commit', 'source-tree', 'signer-role', 'release-notes'):
    publish.add_argument('--' + name, required=True)
publish.add_argument('--omarchy-install-evidence', required=True)
args = parser.parse_args()
token = sys.stdin.buffer.read().decode('ascii').strip()
if token != 'synthetic-release-token': raise SystemExit('mock vault token mismatch')
with open(args.release_notes, encoding='utf-8') as stream:
    if not stream.read().strip(): raise SystemExit('release notes are empty')
manifest_path = args.manifest
with open(manifest_path, encoding='utf-8') as stream: manifest = json.load(stream)
digest = hashlib.sha256(open(manifest_path, 'rb').read()).hexdigest()
if digest != args.manifest_sha256: raise SystemExit('manifest hash mismatch')
if manifest['source_commit'] != args.source_commit or manifest['source_tree'] != args.source_tree:
    raise SystemExit('source mismatch')
state_path = os.environ['GOOARCHY_TEST_RELEASE_STATE']
drafts = os.environ['GOOARCHY_TEST_DRAFTS']
releases = os.environ['GOOARCHY_TEST_RELEASES']
try:
    with open(state_path, encoding='utf-8') as stream: state = json.load(stream)
except FileNotFoundError:
    state = {'latest': ''}
base = (manifest.get('base') or {}).get('release_tag', '')
if state['latest'] != base: raise SystemExit('base/latest mismatch')
expected = {'gooarchy.db', 'gooarchy.db.sig'}
for package in manifest['packages']:
    expected.add(package['filename'])
    expected.add(package['filename'] + '.sig')
source_dir = args.assets_dir
if set(os.listdir(source_dir)) != expected: raise SystemExit('asset set mismatch')
target = os.path.join(drafts, args.release_tag)
if os.path.exists(target): raise SystemExit('draft tag already exists')
os.mkdir(target)
names = sorted(expected)
if os.environ.get('GOOARCHY_TEST_FAIL_UPLOAD') == '1': names = names[:1]
if os.environ.get('GOOARCHY_TEST_OMIT_ASSET') == '1': names = names[:-1]
for name in names: shutil.copyfile(os.path.join(source_dir, name), os.path.join(target, name))
if set(os.listdir(target)) != expected: raise SystemExit('draft did not contain the complete release')
published = os.path.join(releases, args.release_tag)
shutil.move(target, published)
state['latest'] = args.release_tag
with open(state_path, 'w', encoding='utf-8') as stream: json.dump(state, stream)
""")
        (repository / "release-api.py").chmod(0o755)
        run(["git", "init", "-q", "-b", "main", str(self.checkout)])
        run(["git", "-C", str(self.checkout), "config", "user.name", "Transfer Test"])
        run(["git", "-C", str(self.checkout), "config", "user.email", "transfer-test@example.invalid"])
        run(["git", "-C", str(self.checkout), "add", "."])
        run(["git", "-C", str(self.checkout), "commit", "-qm", "signer fixture source"])
        self.commit = run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"]).stdout.strip()
        self.tree = run(["git", "-C", str(self.checkout), "rev-parse", "HEAD^{tree}"]).stdout.strip()
        self.create_transfer(self.customer_files)

    def create_transfer(self, customer_files: dict[str, bytes]) -> None:
        """Build the unsigned transfer from this checkout, with these customer-facing gooarchy files."""
        self.bundle.mkdir()
        payload = self.bundle / "payload"
        payload.mkdir()
        records = []
        packages = []
        for name in REQUIRED:
            filename = f"{name}-{VERSION}-any.pkg.tar.zst"
            path = payload / filename
            create_package(path, name, customer_files if name == "gooarchy" else self.other_files.get(name))
            records.append((name, VERSION, filename))
            packages.append({
                "name": name,
                "version": VERSION,
                "filename": filename,
                "sha256": digest(path),
                "architecture": "any",
                "source_revision": SOURCE_REVISION if name.startswith("scottland") else f"Gooarchy {self.commit}",
                "origin_kind": "source-build",
            })
        database = payload / "gooarchy.db"
        create_database(database, records)
        manifest = {
            "schema": "gooarchy-repository-transfer-v2",
            "repository": "clickety-clacks/gooarchy",
            "source_commit": self.commit,
            "source_tree": self.tree,
            "signing_fingerprint": self.fingerprint,
            "base": None,
            "packages": packages,
            "database": {"filename": "gooarchy.db", "sha256": digest(database)},
        }
        manifest_path = self.bundle / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n")
        checksum_files = ["gooarchy.db", *(entry["filename"] for entry in packages)]
        (self.bundle / "SHA256SUMS").write_text(
            "\n".join(f"{digest(payload / name)}  payload/{name}" for name in sorted(checksum_files)) + "\n",
            encoding="ascii",
        )
        self.manifest_hash = digest(manifest_path)

    def sign(self, role: str, output: Path, *, reference: str | None = None) -> subprocess.CompletedProcess[str]:
        env = self.base_env.copy()
        selected_reference = reference or (PRIMARY_REF if role == "primary" else BACKUP_REF)
        env["GOOARCHY_TEST_EXPECT_KEY_REF"] = selected_reference
        env["GOOARCHY_SIGNING_KEY_REF"] = PRIMARY_REF
        env["GOOARCHY_BACKUP_SIGNING_KEY_REF"] = BACKUP_REF
        return run([
            str(self.checkout / "packaging/repository/sign.sh"),
            "--signer-role", role,
            "--bundle", str(self.bundle),
            "--output", str(output),
            "--manifest-sha256", self.manifest_hash,
        ], env=env, check=False)

    def upload(
        self, signed: Path, *, fail_upload: bool = False, omit_asset: bool = False,
        evidence_mode: str = "valid", customer_check: str = "fresh",
    ) -> subprocess.CompletedProcess[str]:
        env = self.base_env.copy()
        if fail_upload:
            env["GOOARCHY_TEST_FAIL_UPLOAD"] = "1"
        if omit_asset:
            env["GOOARCHY_TEST_OMIT_ASSET"] = "1"
        env["GOOARCHY_RELEASE_UPLOAD_TOKEN_REF"] = "op://test/vault/release/credential"
        evidence_args = []
        if evidence_mode != "missing":
            evidence = self.root / "omarchy.json"
            receipt = make_receipt(signed / "manifest.json", signed / "SIGNATURES.json")
            if evidence_mode == "no-session":
                receipt["routes"]["readme"]["result"] = "fail"
            evidence.write_text(json.dumps(receipt), encoding="utf-8")
            evidence_args = ["--omarchy-install-evidence", str(evidence)]
        if customer_check == "fresh":
            self.check(signed)
        receipt_args = [] if customer_check == "missing" else ["--customer-check-receipt", str(self.receipt)]
        return run([
            str(self.checkout / "packaging/repository/upload.sh"),
            "--uploader-role", "primary",
            "--signed-bundle", str(signed),
            "--release-notes", str(self.release_notes),
            "--manifest-sha256", self.manifest_hash,
            *receipt_args,
            *evidence_args,
        ], env=env, check=False)

    def check(self, signed: Path) -> subprocess.CompletedProcess[str]:
        return run([
            str(self.checkout / "packaging/repository/customer-check.py"), "check",
            "--signed-bundle", str(signed),
            "--manifest-sha256", self.manifest_hash,
            "--release-notes", str(self.release_notes),
            "--receipt", str(self.receipt),
        ], env=self.base_env, check=False)

    def assert_refused(self, result: subprocess.CompletedProcess[str], message: str) -> None:
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertEqual(list(self.drafts.iterdir()), [])
        self.assertEqual(list(self.releases.iterdir()), [])

    def latest(self) -> str:
        if not self.state.exists():
            return ""
        return json.loads(self.state.read_text())["latest"]

    def test_backup_signs_all_assets_but_upload_is_separate(self) -> None:
        signed_backup = self.root / "signed-backup"
        result = self.sign("backup", signed_backup)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads((signed_backup / "SIGNATURES.json").read_text())
        self.assertEqual(receipt["signer_role"], "backup")
        self.assertEqual(receipt["signing_fingerprint"], self.fingerprint)
        self.assertEqual(len(receipt["signatures"]), len(REQUIRED) + 1)
        self.assertEqual(len(list((signed_backup / "signatures").iterdir())), len(REQUIRED) + 1)
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.drafts.iterdir()), [])

        # A distinct uploader invocation consumes the exact signed output.
        uploaded = self.upload(signed_backup)
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        self.assertTrue(self.latest())

    def test_primary_signs_all_assets_without_upload_then_uploads_complete_set(self) -> None:
        receipt = json.loads((self.signed_primary / "SIGNATURES.json").read_text())
        self.assertEqual(receipt["signer_role"], "primary")
        self.assertEqual(len(receipt["signatures"]), len(REQUIRED) + 1)
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.drafts.iterdir()), [])

        uploaded = self.upload(self.signed_primary)
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        latest = self.latest()
        self.assertTrue(latest)
        assets = set(os.listdir(self.releases / latest))
        expected = {"gooarchy.db", "gooarchy.db.sig"}
        for package in REQUIRED:
            filename = f"{package}-{VERSION}-any.pkg.tar.zst"
            expected.update({filename, f"{filename}.sig"})
        self.assertEqual(assets, expected)

    def test_omarchy_evidence_is_required_before_uploader_creates_a_draft(self) -> None:
        for mode, error in (("missing", "require exact signed-transfer"), ("no-session", "candidate Core running")):
            with self.subTest(mode=mode):
                result = self.upload(self.signed_primary, evidence_mode=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertEqual(list(self.drafts.iterdir()), [])
                self.assertEqual(list(self.releases.iterdir()), [])

    def test_upload_requires_a_customer_check_receipt_for_these_exact_bytes(self) -> None:
        self.assert_refused(self.upload(self.signed_primary, customer_check="missing"), "receipt is required")

        checked = self.check(self.signed_primary)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        good = json.loads(self.receipt.read_text())
        entry = next(row for row in good["archives"] if row["package"] == "gooarchy")
        self.assertIn({"path": SKILL, "sha256": hashlib.sha256(CUSTOMER_FILES[SKILL]).hexdigest()}, entry["surfaces"])
        first, *others = good["archives"]
        for name, changed in (
            ("manifest_sha256", {"release": {**good["release"], "manifest_sha256": "0" * 64}}),
            ("checker sha256", {"checker": {**good["checker"], "sha256": "0" * 64}}),
            ("archive set", {"archives": [{**first, "sha256": "0" * 64}, *others]}),
            ("archive set", {"archives": others}),
            ("release_notes_sha256", {"publication": {**good["publication"], "release_notes_sha256": "0" * 64}}),
        ):
            with self.subTest(name=name):
                self.receipt.write_text(json.dumps({**good, **changed}))
                result = self.upload(self.signed_primary, customer_check="saved")
                self.assert_refused(result, "receipt is for a different")
                self.assertIn(name, result.stderr)

        self.receipt.write_text(json.dumps(good))
        notes = self.release_notes.read_text()
        self.release_notes.write_text(notes + "Edited after the check.\n")
        self.assert_refused(self.upload(self.signed_primary, customer_check="saved"), "different release_notes_sha256")
        self.release_notes.write_text(notes)
        uploaded = self.upload(self.signed_primary, customer_check="saved")
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        self.assertTrue(self.latest())

    def test_uploader_fixes_an_internal_reference_found_by_the_customer_check_then_publishes(self) -> None:
        """Uploader journey: check the built transfer, get refused, rewrite the passage, rebuild, publish."""
        leaked = CUSTOMER_FILES[SKILL] + b"Background is in wi_0123abcd, on Quillfen.\n"
        shutil.rmtree(self.bundle)
        self.create_transfer({**CUSTOMER_FILES, SKILL: leaked})
        dirty = self.root / "signed-dirty"
        signed = self.sign("primary", dirty)
        self.assertEqual(signed.returncode, 0, signed.stdout + signed.stderr)

        checked = self.check(dirty)
        self.assertNotEqual(checked.returncode, 0)
        self.assertIn("wi_0123abcd", checked.stdout + checked.stderr)
        self.assertIn(HOST_DIGEST, checked.stdout + checked.stderr)
        self.assertNotIn(HOST, (checked.stdout + checked.stderr + self.receipt.read_text()).lower())
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["result"], "fail")
        found = {(archive["package"], row["file"], row["quote"])
                 for archive in receipt["archives"] for row in archive["findings"]}
        self.assertEqual(found, {("gooarchy", SKILL, "wi_0123abcd"), ("gooarchy", SKILL, HOST_DIGEST)})
        self.assertEqual(receipt["publication"]["findings"], [])
        self.assert_refused(self.upload(dirty, customer_check="saved"), "receipt is not clean")
        self.assertFalse(self.latest())

        # The passage is rewritten and a new transfer is built and signed; the old receipt no longer applies.
        # The skill still says "Quillfens" and "requillfened", which contain the name but are not it.
        shutil.rmtree(self.bundle)
        self.create_transfer(CUSTOMER_FILES)
        clean = self.root / "signed-clean"
        signed = self.sign("primary", clean)
        self.assertEqual(signed.returncode, 0, signed.stdout + signed.stderr)
        self.assert_refused(self.upload(clean, customer_check="saved"), "receipt is for a different release manifest_sha256")

        checked = self.check(clean)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["result"], "pass")
        self.assertEqual([row for archive in receipt["archives"] for row in archive["findings"]], [])
        uploaded = self.upload(clean, customer_check="saved")
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        latest = self.latest()
        self.assertTrue(latest)
        published = self.releases / latest / f"gooarchy-{VERSION}-any.pkg.tar.zst"
        with tarfile.open(published, "r:*") as archive:
            stream = archive.extractfile(SKILL)
            assert stream is not None
            self.assertEqual(stream.read(), CUSTOMER_FILES[SKILL])

    def test_upload_failures_never_advance_latest(self) -> None:
        failed_upload = self.upload(self.signed_primary, fail_upload=True)
        self.assertNotEqual(failed_upload.returncode, 0)
        self.assertEqual(self.latest(), "")

        failed_readback = self.upload(self.signed_primary, omit_asset=True)
        self.assertNotEqual(failed_readback.returncode, 0)
        self.assertEqual(self.latest(), "")
        self.assertEqual(len(list(self.drafts.iterdir())), 2)
        self.assertEqual(list(self.releases.iterdir()), [])

    def test_signer_rejects_wrong_manifest_digest_and_wrong_fingerprint(self) -> None:
        wrong_hash = run([
            str(self.checkout / "packaging/repository/sign.sh"),
            "--signer-role", "backup",
            "--bundle", str(self.bundle),
            "--output", str(self.root / "wrong-hash"),
            "--manifest-sha256", "0" * 64,
        ], env=self.base_env.copy(), check=False)
        self.assertNotEqual(wrong_hash.returncode, 0)

        env = self.base_env.copy()
        env["GOOARCHY_TEST_EXPECT_KEY_REF"] = BACKUP_REF
        env["GOOARCHY_BACKUP_SIGNING_KEY_REF"] = BACKUP_REF
        env["GOOARCHY_SIGNING_KEY_REF"] = PRIMARY_REF
        old_manifest_hash = self.manifest_hash
        manifest_path = self.bundle / "manifest.json"
        original = manifest_path.read_bytes()
        try:
            manifest = json.loads(original)
            manifest["signing_fingerprint"] = "A" * 40
            manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n")
            self.manifest_hash = digest(manifest_path)
            mismatch = self.sign("backup", self.root / "wrong-fingerprint", reference=BACKUP_REF)
        finally:
            manifest_path.write_bytes(original)
            self.manifest_hash = old_manifest_hash
        self.assertNotEqual(mismatch.returncode, 0)

    def test_uploader_rejects_tampered_payload_before_creating_a_draft(self) -> None:
        package = next((self.signed_primary / "payload").glob("*.pkg.tar.zst"))
        package.write_bytes(package.read_bytes() + b"tamper")
        result = self.upload(self.signed_primary)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.drafts.iterdir()), [])
        self.assertFalse(self.state.exists())


class CustomerCheckFindingTests(SignAndUploadTests):
    """The same signed transfer, with a skill that points at things customers do not have."""

    other_files = {"gooarchy-flavorings": {**OTHER_FILES["gooarchy-flavorings"],
                                           FLAVORINGS_HOST_FILE: b"Ask quillfen.\n"}}
    customer_files = {**CUSTOMER_FILES, **HOST_FILES, FETCH: FETCH_SCRIPT,
                      SKILL: CUSTOMER_FILES[SKILL] + b"Open http://1.1.1.1/help\n" + b"\n".join(DEAD_REFERENCES)}

    def test_findings_refuse_upload(self) -> None:
        web = HTTPServer(("127.0.0.1", 0), PublicWeb)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        self.base_env.update(http_proxy=f"http://127.0.0.1:{web.server_port}", no_proxy="")
        self.release_notes.write_text("Fixes art_89abcdef, tested on quillfen.\n")
        checked = self.check(self.signed_primary)
        self.assertNotEqual(checked.returncode, 0)
        receipt = json.loads(self.receipt.read_text())
        rows = [row for archive in receipt["archives"] for row in archive["findings"]]
        findings = {(row["file"], row["quote"]) for row in rows + receipt["publication"]["findings"]}
        self.assertEqual(findings, {(SKILL, quote) for quote in DEAD_REFERENCES.values()}
                         | {(FETCH, "http://1.1.1.1/refused-comment"), (FETCH, "http://1.1.1.1/refused-message")}
                         | {(file, HOST_DIGEST) for file in (*HOST_FILES, FLAVORINGS_HOST_FILE, "release-notes")}
                         | {("release-notes", "art_89abcdef")})
        self.assertNotIn(HOST, (checked.stdout + checked.stderr + self.receipt.read_text()).lower())
        self.assert_refused(self.upload(self.signed_primary, customer_check="saved"), "receipt is not clean")


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    """The finding case reuses the transfer fixture without repeating its tests."""
    return unittest.TestSuite([
        loader.loadTestsFromTestCase(SignAndUploadTests),
        CustomerCheckFindingTests("test_findings_refuse_upload"),
    ])


if __name__ == "__main__":
    unittest.main()

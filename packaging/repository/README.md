# Building and publishing the Gooarchy package repository

The package repository uses separate builder, signer, and uploader operations. On x86_64 Arch, the
package builder creates package archives, an **unsigned** repository database, and an immutable
manifest-bound transfer. Its responsibility ends with that unsigned transfer: it does not read
signing credentials, create signatures, or upload files. A separately credentialed signer verifies
the transfer and creates a detached signature for every package and the database. An independently
qualified uploader verifies the complete signed transfer and uploads the full GitHub Release through
GitHub's Releases REST API. Signing authority does not grant upload authority. Never run the retired
`publish.sh` command on a package builder.

The installer defaults to the full database URL `https://gooarchy.com/gooarchy.db`; an explicit
`GOOARCHY_REPOSITORY_URL` may select another full database URL ending in `/gooarchy.db` or an
existing Pacman Server directory override. The installer resolves either form to the Pacman Server
directory, so the default requests the database at `https://gooarchy.com/gooarchy.db` and package
files beside it. The matching public key and fingerprint are committed at
`packaging/keys/gooarchy.asc` and `packaging/keys/gooarchy.fingerprint`. Package production
verifies that pair before using the key to validate any existing release. Private signing material
is not part of the source tree.

## Produce the transfer

From a clean Gooarchy `main` checkout on x86_64 Arch, the package builder runs:

```sh
packaging/repository/produce.sh --output /path/to/new-transfer --all
```

Pass package names instead of `--all` to rebuild a selected set. The command checks each recipe's
`makedepends` and `checkdepends` against the builder's installed packages, then runs makepkg without
dependency installation. This distinction lets one transfer build packages whose runtime
`depends` refer to other packages in that same transfer; those runtime dependencies remain in each
resulting package's `.PKGINFO` and the repository database. Missing build-time tools stop the
producer before that recipe builds, with their package names reported for the builder environment.
It does not use `sudo` or ask pacman to install runtime packages. The command builds unsigned
packages, verifies the current public latest release and its detached signatures when one exists,
retains packages that were not rebuilt, and creates the next unsigned `gooarchy.db`. It reads only
the configured public key and fingerprint. It does not read signing credentials, make signatures,
or upload files.

makepkg writes the build and recipe directories into each package's public `.BUILDINFO`, so the
producer always works in a private `/var/tmp/gooarchy-produce.XXXXXX` directory, whatever `TMPDIR`
or `BUILDDIR` is set to. A `linux-gooarchy` build needs at least 35 GiB free there. The space at `/var/tmp` must be a real
directory, a mount, or a link to a neutral location, never a link into a home directory, because
makepkg records the physical path.
`tests/repository-produce-neutral-paths-e2e.sh` checks this in a disposable Arch container.

To import a built Flavorings package, pass the archive for the tag pinned by the current recipe:

```sh
packaging/repository/produce.sh --output /path/to/new-transfer \
  --flavorings-package "$FLAVORINGS_ARCHIVE" --all
```

Set `FLAVORINGS_ARCHIVE` to the package archive whose filename matches its package-input manifest.

That input is accepted only when it matches the package-input manifest named for the selected
source tag (for example, `packaging/gooarchy-flavorings/v0.2.0-input.json`) and the current
Flavorings recipe. The recipe keeps the final tag as its sole source selector and records the
expected upstream commit, tree, and source-archive SHA-256 for that tag. The package function checks
that the tag checkout resolves to the recorded commit and tree. A future package-input manifest
must record the built archive's SHA-256, package version and architecture, packager, PKGBUILD
SHA-256, and matching source tag, commit, tree, and source-archive SHA-256. The producer checks
those identities and the archive's `.PKGINFO` and `.BUILDINFO` before staging it. Create that
manifest only from an observed package build and its metadata; the source pin alone does not
establish package identity. The transfer source record retains the same provenance. If no
archive is supplied, the producer builds Flavorings from the pinned recipe as usual.

The output directory is a complete immutable transfer with this layout:

```text
manifest.json
SHA256SUMS
payload/
  gooarchy.db
  <every package archive listed by gooarchy.db>
```

The command prints the SHA-256 of `manifest.json` separately. Carry that value with the transfer
and verify it through the chosen transfer channel. The manifest binds the clean source commit and
tree, signing fingerprint, exact base release and asset hashes, package names/versions/source
revisions, and the unsigned database. `SHA256SUMS` and the signer independently verify every
payload byte and database record before signing.

## Sign

The primary signer uses its configured 1Password key item. Select the separately credentialed
backup signer only after confirming that the primary signer is unavailable and that backup signing
is authorized for this exact transfer. Keep upload custody qualified independently; backup signing
does not grant upload permission. No automatic fallback occurs. Both roles require a clean `main`
checkout whose commit and tree exactly match the transfer manifest and whose configured public
fingerprint matches the transfer:

```sh
GOOARCHY_SIGNING_KEY_REF='op://<approved-vault>/<approved-item>/<field>' \
  packaging/repository/sign.sh --signer-role primary \
  --bundle /path/to/new-transfer \
  --output /path/to/new-signed-transfer \
  --manifest-sha256 <64-hex-manifest-sha256>
```

The explicit backup command reads a separate 1Password item and writes signatures only:

```sh
GOOARCHY_BACKUP_SIGNING_KEY_REF='op://<approved-vault>/<approved-backup-item>/<field>' \
  packaging/repository/sign.sh --signer-role backup \
  --bundle /path/to/new-transfer \
  --output /path/to/new-signed-transfer \
  --manifest-sha256 <64-hex-manifest-sha256>
```

The selected signer imports the key directly from 1Password into a private temporary GnuPG home;
the command never prints the key or token. It verifies the configured public fingerprint, immutable
manifest and payload hashes, and exact source identity. It creates and verifies one detached `.sig`
for each package and `gooarchy.db`, then writes a separate signature receipt binding those bytes to
the manifest SHA-256 and signer role. It never calls GitHub. A backup signature transfer still
requires the independently qualified primary uploader below to publish it.

## Customer check

Before upload, run the customer check on the signed transfer and the release notes:

```sh
packaging/repository/customer-check.py check \
  --signed-bundle /path/to/new-signed-transfer \
  --manifest-sha256 <64-hex-manifest-sha256> \
  --release-notes /path/to/approved-release-notes.md \
  --receipt /path/outside/the/checkout/customer-check.json
```

It needs public web access and, beyond Python, `git`, `zstd`, `bsdtar` and `vercmp`. It verifies the transfer, then reads the customer-facing
text in every listed archive and the release notes: skills, docs, man pages, notices, desktop files,
configuration, install scripts, the text of shipped scripts, and the usage text inside compiled
programs. It never runs a shipped program. It prints each finding and exits nonzero when there is
one. It reports:

- internal record identifiers;
- internal machine names, as whole words in any case. The check holds only their SHA-256 digests and
  quotes a finding by digest; a longer word that contains a name is not a finding;
- web addresses that do not open without signing in or are on a private network;
- paths under `/usr`, `/etc` or `/opt` with one of our names in them, and relative file paths in docs,
  that the packages do not provide;
- our commands, subcommands and flags that the shipped command does not offer, also after `sudo`,
  `env`, `exec` or a variable assignment, and `make` targets without a shipped Makefile;
- skill, role, rule and bundle names that the packages do not contain.

These are not findings, by rule:

- Placeholders: `<name>`, `$VAR`, `{x}`, `...`, `%a` and `NAME`.
- Paths without one of our names, which belong to the base system, and files under `~` or an XDG
  directory, which the product creates as it runs. A bare file name counts as such a file when the
  same package also gives its full path there.
- `/usr/bin` names of `tools/base` programs, which installing the package links, and targets of shipped
  symbolic links.
- Loopback addresses and reserved example domains.
- Addresses that a program itself requests, when a public server answers 400, 403, 405 or 429: it
  wants the program's own request. Links in docs, configuration, comments, messages and help text get
  no such allowance.
- In program code, paths and commands outside comments, messages and help text.
- The `omarchy` skill, which Omarchy itself provides.

It does not read package build metadata, licence texts of bundled third-party components, kernel build trees, third-party library code,
shared libraries, images, the packaged source bundle, or the third-party program
`/usr/lib/cua-driver/cua-driver-upstream`. The receipt lists every file read and, with the reason, what was skipped.

Clear a finding by rewriting the passage and building a new transfer. Only the product owner adds
exceptions, in `packaging/repository/customer-check-allowlist.json`; each entry names the `package`,
`file`, `quote`, `reason` and `approved_by`. The list starts empty.

The receipt is JSON. `release` holds the manifest SHA-256 and the source commit and tree; `checker`
holds the commit and SHA-256 of the check itself. `archives` has one self-contained entry per
archive: filename, package, version, SHA-256, each file read with its SHA-256, what was skipped, and
findings. `resolution` lists the packages used to resolve references and the public addresses
checked. `publication` holds the release-notes SHA-256 and their findings. `result` is `pass` or
`fail`. Run the check from the same clean checkout that will upload. The receipt is private: keep it outside the checkout,
and never attach it to a release or quote it in public text.

## Upload

Only a separately qualified primary uploader runs this operation, regardless of which authorized
signer produced the signatures. Upload qualification and custody are separate from signing. The
uploader consumes the signed transfer; it does not read a private key or change the builder's
immutable manifest. Its repo-scoped GitHub token must be stored in the approved vault and granted
`Contents: write` for `clickety-clacks/gooarchy`; set only the vault item reference at execution time.
The reference is intentionally unset by default, so upload fails closed until the approved item is
provisioned and selected.
The uploader reads the token with `op read` and pipes it to the REST client on standard input. It does
not require GitHub CLI or SSH trust, and never places the token in a command argument or repository
file:

```sh
GOOARCHY_RELEASE_UPLOAD_TOKEN_REF='op://<approved-vault>/<repo-scoped-upload-token-item>/credential' \
packaging/repository/upload.sh --uploader-role primary \
  --signed-bundle /path/to/new-signed-transfer \
  --release-notes /path/to/approved-release-notes.md \
  --manifest-sha256 <64-hex-manifest-sha256> \
  --customer-check-receipt /path/outside/the/checkout/customer-check.json
```

Upload refuses, before it reads the token, when the customer check receipt is missing, is not clean,
or was written for a different manifest, set of archives or release notes, or by a different
version of the check.

The required UTF-8 release-notes file becomes the public release description exactly as supplied.
Write it in product terms, report observed failures plainly, and identify behavior that remains
unverified. Do not include private environment details or credentials.

The uploader verifies the configured public fingerprint, signature receipt, each detached package
and database signature, the exact source identity, and unchanged current latest release before it
reads the upload token. The REST client creates a release draft with `make_latest=false`, uploads the
complete package, signature, and database set, then checks the exact asset names, uploaded states,
sizes, and server SHA-256 digests when available. It downloads each draft asset through the release
asset API and compares its byte count and SHA-256 with the local file. Only after every asset passes
and the previous latest still matches the transfer base does one final API update mark the release
published and explicitly promote it to latest. It then reads back the release and latest record. A failed check leaves the
previous latest release in place; an incomplete draft remains unpublished. Backup signing alone does
not qualify an uploader, and backup signing does not confer upload custody.

The old `publish.sh` entry point now exits with a clear message directing operators to the two
role-specific commands. Do not restore the single-machine build/sign/upload flow.

## Checks and remaining acceptance

`tests/repository-config-source-test.sh` checks the default URL, explicit mirror override,
source selection, and committed public-key fingerprint. The Flavorings recipe checks exercise
the empty-tag refusal.
`tests/repository-transfer-test.py` also checks that primary and backup signature receipts bind the
same manifest hash, public fingerprint, and complete package-plus-database payload set, and that a
backup uploader role is rejected before vault or release-client access. Its synthetic signature
files exercise structural binding only; they are not cryptographic signatures.
`tests/repository-publish-test.sh` exercises the transfer, primary and backup signing, role separation,
and upload behavior with synthetic package/database records, a throwaway OpenPGP key, and a local
Releases-shaped fixture. `tests/repository-release-api-test.py` exercises the production release
promotion policy and exact release-notes forwarding against an in-process fake API without network
access or credentials. The tests
cover complete initial contents, manifest and payload hashes,
source/database identity, retained package bytes, version advancement, detached signatures for every
package and the database, and refusal to advance latest after an incomplete upload or failed
readback. It does not exercise a real Arch build, 1Password, GitHub, the production signing key,
installer, or redirect. Those checks require their separately admitted release route and must be
reported against the exact source tree and transfer.
`tests/repository-sign-upload-test.py` also runs the customer check on the synthetic transfer: a clean
receipt publishes, and a finding, a missing receipt, or a receipt for another manifest, archive or
release notes refuses before the vault is read. Its uploader journey checks a transfer whose skill
names an internal record and a machine name, is refused, rebuilds the transfer with the passage rewritten, and publishes
the corrected package. Machine names are tested with a synthetic name, whose digest the test adds to its
copy of the check. A local stand-in answers for public web
addresses; the test opens no real ones.
`tests/repository-build-dependencies-test.py` exercises the producer's build boundary with local
command fixtures: only `makedepends` and `checkdepends` are preflighted, missing build tools stop
before makepkg runs, and the build invocation does not ask pacman to install runtime dependencies.

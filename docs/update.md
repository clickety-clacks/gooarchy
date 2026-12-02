# System updates

Run `gooarchy update` to update Arch packages, installed AUR packages, and Gooarchy from its
configured package repository. The command asks once before it changes packages, holds a sleep
inhibitor during the update, refreshes `archlinux-keyring`, then performs a full `pacman -Syu`
transaction. It rebuilds installed AUR packages whose versions changed and refreshes AUR packages
built from Git or another VCS. Foreign packages that are not published in the AUR are left
unchanged. AUR info requests are split into small batches.

When Wayfire changes, Gooarchy keeps Scottland on its configured source. With the normal repository
package, it selects `gooarchy/scottland` in the same pacman transaction as Wayfire. With an explicit
local Scottland source pin, pacman temporarily skips dependency checks so the old exact Wayfire
dependency does not block the system update; Gooarchy then rebuilds and installs Scottland from that
same pin for the installed Wayfire version. Before changing packages, it requires archives matching
both installed versions in pacman's configured cache or the local Scottland build directory, and
copies them into its update recovery cache so a failed clone or clean build cannot remove them.
If either archive is missing, the update stops without changing packages and names the missing
version. On an Arch transaction or Scottland rebuild/install failure, it restores both archives
in one pacman transaction and checks the installed versions before reporting recovery. This works
on non-Btrfs roots too. Other packages already upgraded are not rolled back. If recovery itself
fails, it reports that separately with the archive paths and tells you not to log out or restart.
The local Scottland package is excluded from repository and AUR replacement. A
pacman hook blocks a Wayfire upgrade started outside `gooarchy update` and explains why the paired
update is needed.

Before package changes, Gooarchy checks that `/` has at least 10 GiB free. On a Btrfs root it takes
a snapshot first using the existing same-filesystem `/.snapshots` subvolume; if that layout is
missing, the update stops without changing packages. On another filesystem it explains that no
Btrfs snapshot was taken and continues after confirmation. The output gives the snapshot ID and
restore command when available. If the kernel changes, restart to use it. If Wayfire or Scottland
changes, log out of Wayfire and back in. Gooarchy also warns when it finds an initramfs error in the
new pacman log entries.

`gooarchy update` first applies any previously received system-tool source. If the package update
installs a different Gooarchy version, it then applies the newly received source through
`gooarchy source update`. With local edits this merges and rebuilds the tools. An ordinary package
upgrade with no local edits uses the packaged build. If the source merge or rebuild fails after
package updates, the updater reports that separately.

## First update from Gooarchy r263

Gooarchy `0.0.1.r263.g0e85edc-1` predates `gooarchy update`. Use this one-time package-manager
bootstrap before using the normal updater.

First confirm the installed versions and package sources:

```sh
pacman -Q gooarchy scottland wayfire
pacman -Qm scottland
pacman-conf --repo-list
pacman-conf SigLevel
pacman-conf --repo gooarchy SigLevel
pacman -Si gooarchy/gooarchy gooarchy/scottland
```

The starting packages must be Gooarchy `0.0.1.r263.g0e85edc-1`, Scottland `0.3.7-1`, and Wayfire
`0.11.0-1`. `pacman -Qm scottland` must not list Scottland as a foreign package, and `pacman -Si`
must show both target packages in the configured `[gooarchy]` repository. The global and `[gooarchy]`
signature policies must require packages and trusted signatures (`PackageRequired
PackageTrustedOnly`); keep the existing trusted Gooarchy signing key. Confirm the installed Scottland
and Wayfire package archives and their detached signatures are available in
`/var/cache/pacman/pkg/`; keep them until the updated desktop session is working. If any starting
version differs, Scottland is foreign, the repository is missing, either target package is not from
`gooarchy`, the signature policy or trusted key differs, package signatures fail, or either recovery
archive is unavailable, stop before changing packages.

Refresh Arch's signed keyring, then perform one full upgrade that explicitly selects the repository
Gooarchy and Scottland packages:

```sh
sudo pacman -Sy --needed archlinux-keyring
sudo pacman -Syu gooarchy/gooarchy gooarchy/scottland
```

Review the keyring transaction first. It must change only `archlinux-keyring`; stop if Pacman
proposes another package or reports a signature error. Then review the complete system-upgrade
transaction before confirming it. For the signed r373 repository, the selection must include Gooarchy
`0.0.1.r373.g671e10b-1` and Scottland `0.4.13-2`, with Wayfire resolved in the same transaction.
Cancel if the current repository offers different Gooarchy or Scottland versions, Scottland is not
selected from `gooarchy`, or Pacman reports a signature or dependency error. Do not use `--nodeps`,
`--overwrite`, `--noconfirm`, a signature override, or the installer for this migration.

The r263 package does not install the newer Wayfire guard, so this first transaction can update
Wayfire alongside Scottland. The incoming Gooarchy package hook adopts its source during the
transaction. After it completes, check `pacman -Q gooarchy scottland wayfire archlinux-keyring` and
`gooarchy source status`. Review Pacman's output for `.pacnew` or `.pacsave` files. Confirm your
user-specific Super+Space binding and other session configuration are still present before logging
out. Do not replace a missing or changed user setting with a default; stop and investigate it first.

If the transaction fails after Scottland or Wayfire changed, restore the saved pair together in one
signature-verified Pacman transaction before logging out:

```sh
sudo pacman -U \
  /var/cache/pacman/pkg/scottland-0.3.7-1-x86_64.pkg.tar.zst \
  /var/cache/pacman/pkg/wayfire-0.11.0-1-x86_64.pkg.tar.zst
```

Then confirm `pacman -Q scottland wayfire` shows the starting versions. If restoring the pair fails,
do not log out or restart; stop and recover from a verified system backup. Restoring this pair does
not roll back the other packages in the full system upgrade. Do not clear the package cache until the
updated session has been confirmed. If Wayfire or Scottland changed, log out of Wayfire and log in
again to start the updated desktop; if the kernel changed, restart after checking the package log.
Use `gooarchy update` for later updates.

## First update from the November 13, 2026 release

The updater that starts the transaction still comes from the previous release. If it fails with
Git's “detected dubious ownership” error for `/var/lib/gooarchy/source`, rerun it with Git's
ownership exception scoped to that repository and invocation:

```sh
GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory \
  GIT_CONFIG_VALUE_0=/var/lib/gooarchy/source gooarchy update
```

When the transaction succeeds, `gooarchy source status` reports the received release and the
active installed commit. Without local edits the package hook activates the packaged build. If
the package hook reports that local edits kept the new release pending, run the newly installed
package's source command as your regular user:

```sh
/usr/lib/gooarchy/tools/base/gooarchy-source update
gooarchy source status
```

The new source command merges and rebuilds the edited tools. Check that status shows the new
release as `base` and that every active tool reports the `installed` commit.

## Recover a source update

Run `gooarchy source status` first. If it reports an in-progress merge, resolve the conflicts in
the source checkout, stage the resolved files, and run `gooarchy source update --continue`
or use `gooarchy source update --abort` to abandon that merge. During the first update above,
use the newly installed package's source command for these operations.

When a build fails after the merge commit was created, fix the build problem first. The source
checkout can already contain the new release while the installed tools still run the previous
build. Check that the working tree is clean and that the pending commit at its tip is the merge
from the failed update. Its second parent must match the received release shown by
`gooarchy source status`. Save that merge on its own branch, then move the local branch back to
the merge's first parent, which still contains your edits:

```sh
source_checkout="${XDG_STATE_HOME:-$HOME/.local/state}/gooarchy/source"
git -C "$source_checkout" status --short --branch
git -C "$source_checkout" log -1 --format='%H%n%P%n%s'
merge_commit=$(git -C "$source_checkout" rev-parse HEAD)
git -C "$source_checkout" branch "gooarchy-retry-$merge_commit" "$merge_commit" &&
  git -C "$source_checkout" reset --keep "${merge_commit}^1"
```

Repeat the source update with the same source command. Check that the installed commit advanced,
the new release is the base, and your edit is still active. Keep the saved branch if you need
to recover any conflict resolutions from the original merge.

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
same pin for the installed Wayfire version; an installed `scottland-sunlight` companion is held
with it and rebuilt from the same pin. Before changing packages, it requires archives matching the
installed Wayfire and Scottland versions, and the installed Sunlight version when present, in
pacman's configured cache or the local Scottland build directory, and copies them into its update
recovery cache so a failed clone or clean build cannot remove them. If any archive is missing, the
update stops without changing packages and names the missing version. On an Arch transaction or
Scottland rebuild/install failure, including one after the rebuilt packages were installed, it
restores those archives in one pacman transaction, with pacman's normal dependency checks, and
checks the installed versions before reporting recovery. This works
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

## Headless updates over SSH

Use an existing passwordless sudo administrator account. Run the updater as that user,
with no SSH pseudo-terminal:

```sh
ssh -T admin@example-host 'gooarchy update --headless --yes' </dev/null
```

Both options are required. `--yes` authorizes the transaction and Pacman's default
answers. On a non-Btrfs root it also accepts updating without a Btrfs snapshot. The same
disk-space, snapshot layout, package-signature and update recovery checks apply.

The updater keeps the caller's source checkout, environment and update lock. It uses
noninteractive sudo to acquire the sleep inhibitor before changing packages. Sudo and
logind must permit that operation. The inhibitor is released when the updater exits.
Run plain `gooarchy update` on the desktop for its normal inhibitor and confirmation prompt.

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

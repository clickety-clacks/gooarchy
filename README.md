# Gooarchy

Pronounced "goo-ah-shee".

Gooarchy is a desktop Linux distribution built around [Scottland](https://github.com/clickety-clacks/scottland),
a spatial desktop on [Wayfire](https://wayfire.org/): no workspaces, windows scale down toward the
screen's edges, and a window dropped on a side rail becomes a widget. Gooarchy is patterned after
[Omarchy](https://omarchy.org/) (installer structure, package lists, update tooling) but starts
clean on plain Arch Linux. Nothing is borrowed to fill a gap: Gooarchy has no bar yet, so it has no
bar. Everything missing is listed in [DEFICIT.md](DEFICIT.md), found by using the built system.

**Already on Omarchy?** Use the [Scottland install guide](https://github.com/clickety-clacks/scottland#install-and-upgrade-on-omarchy)
to add Scottland and its adapter to your existing desktop. The signed Scottland packages
currently support x86_64.

The Gooarchy package installs the [Gooarchy agent skill](agents/skills/gooarchy/SKILL.md). The
Scottland package supplies its separate `scottland` skill. Gooarchy links both for the installing
user and at later logins; it does not install the Scottland Omarchy-adapter skill.

![Gooarchy in the VM test: a terminal in the center, Chromium scaled down in the periphery, Strata as a widget on the right rail](docs/screenshots/vm-desktop.webp)

## Current state: pre-alpha

The installer defaults to Gooarchy's signed package repository at `https://gooarchy.com/gooarchy.db`
and trusts the committed public key with fingerprint
`F56B5368815D6C607C41265A69FCC98C28CD08EC`. The endpoint and trust identity are configured.
The current [repository Release](https://github.com/clickety-clacks/gooarchy/releases/latest)
publishes package archives and the repository database with detached `.sig` assets. The stock Omarchy
enrollment and install route is below. There is no installer ISO or update channel, and no hardware
support beyond what Arch and Mesa give. It is for trying the desktop and for building the distro, not
for daily use.

What you get:

| | |
|---|---|
| Desktop | Scottland on Wayfire 0.11, built from Scottland's repository as the `scottland` package |
| Session | log in on tty1 and Scottland starts (no display manager); `--autologin` skips the password |
| Keyboard | the layout the system was installed with (Scottland's own default is `us`) |
| Terminal | Ghostty (Super+Enter) |
| Browser | Chromium (Super+Shift+B), with "Use system title bar and borders" on |
| Files | Strata (Super+Shift+F), the folder handler, from its AUR package |
| Theme and look | Watercolor Dream, light to start with; `gooarchy look` chooses the catalogue theme, wallpaper and installed monospace font, while `gooarchy-theme dark` switches Scottland's halos, Ghostty, GTK apps and wallpaper (Strata keeps its own theme for now). Scottland's Sunlight schedule is on by default: once it knows the location (GeoClue, saved coordinates, or an IP lookup to a public service) it switches light/dark with the sun every few seconds, also over a mode you picked. Turn it off in Scottland Settings (Super+comma) > Sunlight to keep one mode |
| Audio | PipeWire with WirePlumber; the volume keys work, with no on-screen indicator |
| Defaults | tmux titles read "session on host", mosh adds no title prefix, touchpad tap and tap-and-drag on, Print saves into your Pictures folder, Claude Code and Codex set to ring the terminal bell (Scottland shows a bell as attention) |

Foot was evaluated as the default terminal and is not it. In software and virgl VM comparisons,
Foot passed 30 of 31 terminal checks and Ghostty 29 of 31. The switch depended on every check
passing, and copying to the system clipboard from inside tmux did not pass: a program's OSC 52
copy inside tmux failed with both terminals under tmux's inherited `set-clipboard external` policy
([upstream behavior](https://github.com/tmux/tmux/wiki/Clipboard)). tmux's own copy worked with
Foot and failed with Ghostty. Ghostty stays the default. The Foot work and its comparison checks
are kept on the `foot` branch, which is not merged.

## Trying it

For behavior checks on an installed candidate, use the [end-to-end runbooks](docs/e2e/README.md). Each runbook can be run on its own; the [final distro pass](docs/e2e/final-release.md) collects all four and prompts an operator for the attended display-zones and Adapter B checks at release time.

### In a VM (recommended)

`tests/vm/run.sh` boots the official Arch Linux cloud image under QEMU/KVM, runs the installer in it
unattended, reboots into Scottland and checks the desktop, saving screenshots, logs and a manifest
of the run. Run it on a spare or test machine, not one you're using.

You need an x86_64 Linux machine with KVM (`/dev/kvm`), QEMU, python3, OpenSSH (`ssh`, `ssh-keygen`),
curl, git and tar. The default graphics (virgl) need QEMU's virtio-gpu support and a usable GPU render
node (`/dev/dri/renderD*`). Without those, set `GOOARCHY_VM_GPU=software`; it uses standard VGA with
the guest's software renderer and can use the supported `none` display backend or loopback VNC. On an
Arch-based machine without QEMU or root, `tests/vm/fetch-qemu.sh` unpacks a private copy first.

```sh
git clone https://github.com/clickety-clacks/gooarchy.git
cd gooarchy
tests/vm/run.sh            # everything; exits 1 if a check failed. Results: ~/.cache/gooarchy-vm-test/artifacts/<time>/
tests/vm/run.sh start      # boot the installed disk again afterwards (the run stops the VM)
tests/vm/run.sh ssh        # a shell in the guest
tests/vm/run.sh stop
```

To see the desktop, start the disk with software graphics and VNC, and point a VNC viewer at
port 5900 on that machine (from elsewhere: `ssh -L 5900:127.0.0.1:5900 <test machine>`):

```sh
GOOARCHY_VM_GPU=software GOOARCHY_VM_VNC=1 tests/vm/run.sh start
```

What the run does, in order: an install made to fail at one step and then rerun (it must recover);
rebuilding Scottland from another branch pin and returning to the fixed pin (the installed plugin
must follow); a reboot into the autologin session; the session check; password logins typed at the
consoles; a check that a newer Wayfire can't install over the Scottland built for this one; and the
Rust toolchain being optional: the install leaves none behind, and without one the `gooarchy`
package installs and its command runs.

The session check drives the desktop the way a person would, through Wayfire's virtual input, and
checks each step against Scottland's own model and against the screen: Super+Enter opens Ghostty,
Super+Shift+F Strata and Super+Shift+B Chromium; the window dragged to the side scales down; the
window dragged to the edge becomes a widget card on the rail; a bell in an unfocused terminal becomes
Scottland attention; the volume and Print keys work; the system's keyboard layout reaches the
session; "show in folder" opens Strata; the portal's file chooser opens and cancels; Sunlight behaves
as described above; two logouts each close the old login completely; a crashed compositor leaves a
shell on tty1 instead of a restart loop. Checks named "config:" only read configuration (Chromium's
title bar setting, tmux, touchpad, the agents' bell settings); they don't show the behavior. It also
records what's missing (notifications, lock, portals, ...) for [DEFICIT.md](DEFICIT.md). On
2026-10-05, fresh runs passed every check with virgl graphics (65) and with software graphics (66,
including the login check restoring autologin). `tests/vm/selftest.py` and
`tests/vm/process-guard-test.sh` check the harness, and `tests/flavorings-pkgbuild-source-test.sh`
checks the final-tag-only package source selector without a VM; the defaults tool's tests live in
gooarchy-flavorings.

What it doesn't show: it's the Arch cloud image (cloud-init gives it an SSH key and passwordless
sudo; the harness masks systemd's wait for network time and shares pacman's cache from the host),
not an archinstall minimal install; nothing is played or recorded through the sound card; and no
real hardware is involved. The default image is the latest one; to repeat a run exactly, use the
dated image and checksum from its `manifest.json` (`GOOARCHY_VM_IMAGE_URL`,
`GOOARCHY_VM_IMAGE_SHA256`). All settings are at the top of `tests/vm/run.sh`.

### On a machine

On a fresh Arch Linux install (archinstall's minimal profile is fine), as your user, with sudo:

```sh
sudo pacman -Syu --needed git
git clone https://github.com/clickety-clacks/gooarchy.git
cd gooarchy
./install.sh
```

Then reboot, or log in on tty1. Super+Enter opens a terminal; Super+L requests the
[session lock](docs/lock.md); Super+Shift+Escape logs out. Read [DEFICIT.md](DEFICIT.md) first:
there is no automatic idle, suspend or lid lock, no network or Bluetooth UI, no notifications
and no bar. [docs/uninstall.md](docs/uninstall.md) explains how to remove it, and
how to back out of an install that failed partway (running `./install.sh` again retries it).

How logging in works: any ordinary account that logs in on tty1 from a bash or zsh login shell gets
Scottland. Root on tty1 gets a plain console, and so does every other console and every SSH login.
Creating `~/.config/gooarchy/no-session` keeps tty1 a console for that account. Other login shells
(fish, ...) don't read the profile script, so for them tty1 stays a console. With `--autologin`, tty1
logs your account in at boot without a password; logging out logs straight back in, and after a
crash tty1 is left at your logged-in shell. Running the installer again without `--autologin` keeps
an existing autologin setting; [docs/uninstall.md](docs/uninstall.md) says how to remove it.

Keeping it current: `pacman -Syu` updates Arch's packages as usual. When Arch updates Wayfire,
pacman stops ("wayfire=… required by scottland"), because the Scottland plugin is built for one
Wayfire version. Once a matching Scottland package is published, `pacman -Syu` updates it with
Wayfire. To deliberately build Scottland locally, set `GOOARCHY_SCOTTLAND_REF` when running
`./install.sh`. Overrides accept final version tags (`vMAJOR.MINOR.PATCH`) or branches; the
2026.11 release line selects the Scottland `0.3` branch by name and resolves its exact head in
runner evidence, then must use a final Scottland tag before the distro tag. Raw commit overrides and
release-candidate tags are rejected.
Main selects Scottland's final `v0.3.1` tag, which contains the portal configuration required for
screen sharing and the safe concurrent agent-skill link hook. The empty Flavorings `_tag` remains
fail-closed until its qualifying final tag and acceptance are available; no consumer pin is inferred
from source eligibility alone.

### Enroll and trust Gooarchy on stock Omarchy

Scottland's Omarchy adapter uses the same `gooarchy-flavorings` package as Gooarchy. Before syncing
or installing packages, download the public key from the pinned Gooarchy source and check its
fingerprint:

```sh
curl --fail --location --output gooarchy.asc \
  https://raw.githubusercontent.com/clickety-clacks/gooarchy/85d94e7d426fe96b169a217805511080f6ad7b4b/packaging/keys/gooarchy.asc
gpg --show-keys --with-fingerprint gooarchy.asc
```

Proceed only when the displayed fingerprint is
`F56B5368815D6C607C41265A69FCC98C28CD08EC`, then add and locally sign the key:

```sh
sudo pacman-key --add gooarchy.asc
sudo pacman-key --lsign-key F56B5368815D6C607C41265A69FCC98C28CD08EC
```

Add this repository to `/etc/pacman.conf`:

```ini
[gooarchy]
Server = https://gooarchy.com
SigLevel = PackageRequired DatabaseOptional
```

#### Refresh the system through Omarchy

After enabling the Gooarchy repository, run Omarchy's supported full-system updater once before
installing the Scottland packages:

```sh
omarchy update
```

Use `omarchy update` for future full-system upgrades as well. Do not run a full-system upgrade
directly through pacman on Omarchy.

#### Flavorings in the package transaction

The [latest signed repository release](https://github.com/clickety-clacks/gooarchy/releases/latest)
shows the current Scottland core, adapter and Flavorings package versions. The install transaction
uses package names without version numbers. Pacman resolves `agentd` and
`agentd-attention` through Flavorings' declared dependencies, so do not add them as explicit targets.
Include Flavorings in the same transaction as Scottland, before adapter setup; there is no separate
Flavorings install afterward.

After the system update, follow Scottland's [Omarchy install and package verification
steps](https://github.com/clickety-clacks/scottland/blob/main/README.md#install-and-upgrade-on-omarchy).
That package-install transaction installs the Scottland core, its Omarchy adapter, and Flavorings
together; it does not run another full-system upgrade. Then follow Scottland's [adapter setup and
session steps](https://github.com/clickety-clacks/scottland/blob/main/README.md#running-it). Save
your work before switching sessions because the switch closes the current desktop and its windows.

## How it is put together

| Path | What |
|---|---|
| `install.sh`, `install/` | The installer, in ordered steps like Omarchy's: `preflight/` (checks), `packaging/` (Arch packages, the portal backend, Scottland, Strata and Gooarchy's own packages), `user/` (per-user defaults), `login/` (tty1 session, optional autologin), `post-install/` |
| `install/gooarchy-base.packages` | The Arch packages Gooarchy is made of |
| `install/sources.conf` | Scottland's final `v0.3.1` tag on main; the 2026.11 test line selects the `0.3` branch |
| `packaging/arch/xdg-desktop-portal-wlr/` | Gooarchy's screen-sharing backend, built from our own fork ([docs/xdg-desktop-portal-wlr.md](docs/xdg-desktop-portal-wlr.md)) |
| `packaging/arch/PKGBUILD` | Builds `gooarchy` (the session start; depends on `gooarchy-flavorings`) from this checkout |
| `packaging/arch/agentd/PKGBUILD` | Builds the `agentd` and optional `agentd-attention` packages from the pinned upstream v0.3.4 release; installing the bridge package does not enable its service |
| `packaging/gooarchy-flavorings/PKGBUILD` | Builds `gooarchy-flavorings` from the separate repository at its final version tag; its combined theme variants install under `/usr/share/gooarchy-flavorings/themes/<name>/` |
| `session/` | The tty1 session start (`/etc/profile.d/gooarchy-session.sh`), its cleanup helper, keyboard-layout config fragment, and Gooarchy's Super+L lock binding |
| `packaging/linux-gooarchy/` | Gooarchy's optional kernel package, built from Omarchy's pinned linux-omarchy sources. `./install.sh --kernel` installs it alongside the existing default kernel; messages-only VM acceptance and real-hardware validation are pending ([its README](packaging/linux-gooarchy/README.md)) |
| `system-tools/` | Gooarchy's system tools in Rust: one Cargo workspace with the `gooarchy` command (`gooarchy <tool> ...` runs `gooarchy-<tool>`; alone, it lists the tools), the library they share (`common/`), and one binary per subsystem, including [theme selection](docs/look.md), [the session lock](docs/lock.md), [software and web apps](docs/software.md), [system updates](docs/update.md), and [Btrfs snapshots](docs/boot.md). The package adopts Scottland's shared source mechanism; parts derived from Omarchy carry its MIT notice (`LICENSE-omarchy`) |
| `tests/vm/` | The VM test (`run.sh`), its in-guest checks, and a self-test of its own machinery (`selftest.py`) |
| `tests/clamshell-test.py` | Clamshell mode on the lid in a headless Scottland session (needs a Scottland checkout with output control, as at the pinned v0.3.1; run on a test machine) |
| `tools/privacy-check.py` | Looks for developer-network details in the whole history (or `--tree`), with a deny list kept outside the repository |

Gooarchy's programs, hooks, themes and default configuration all come from packages. Outside
packages, the installer writes only configuration state: the optional autologin drop-in (a replaced
one is reported), and per-user defaults in your home directory that `gooarchy-flavorings-apply`
fills in once each, only where nothing is set. A setting you already have is left alone and
reported, a symlinked config file is not touched, and files it does change keep their
permissions. Build records and logs go to `~/.local/state/gooarchy`.

## Plan

In order:

1. **Standalone Scottland**: Scottland runs on plain Arch without Omarchy. Done for this install
   path; the Scottland changes it still needs are in DEFICIT.md.
2. **Install script**: a fresh Arch install becomes Gooarchy (this repository today).
3. **Package repository**: Gooarchy's own signed pacman repository with Gooarchy's packages,
   Scottland and the portal and kernel packages. Arch and AUR repositories keep supplying
   everything else, including Strata.
4. **Defaults**: gooarchy-flavorings as its own package, and Gooarchy's own bar, notifications,
   launcher, automatic idle/suspend locking and the rest of the deficit.
5. **Hardware**: a supported hardware matrix with GPU, firmware, power and laptop quirks.
6. **ISO**: an installer image (partitioning, encryption, accounts) instead of "install Arch first".
7. **Updates**: an update command with migrations for user and system configuration.
8. **First run**: onboarding that respects Scottland's attention model.
9. **Releases**: versioned releases, release channels and support commitments.

## Creating a subproject

On a fleet client, `make check`, the host-safe check used by the PR and merge-group workflow,
automatically runs `make setup` when `ORG_E2E_RUNNER` is set or `org-e2e` is
on PATH. To prepare a checkout without running the checks, use `make setup`.

To declare an independent component, commit its executable native journey at
`components/<name>/tests/e2e/run`. Checkout setup finds these entries in
the selected Git revision, creates a harness alongside each component, and
stages its native command to run from the repository root. Component names
may include nested directories. Other directories are left alone.

Run `tools/setup-subproject` with no arguments during fleet checkout setup to
prepare the distro at the repository root, Ask at `ask/`, and the CLI workspace
at `system-tools/`. You can prepare these harnesses before reserving a VM.

On a fleet submission client, run `tools/setup-subproject DIRECTORY` to create
a component directory with its end-to-end harness. Set `ORG_E2E_RUNNER` to
the shared Python runner or install `org-e2e` on PATH. Setup stages committed
source from HEAD. Set `GOOARCHY_REVISION` to test another locally available
revision. Rerun setup after committing changes to refresh the source bundle.
Local edits to the generated journey and extra fixtures are preserved.

| Example setup | Run from the created directory |
| --- | --- |
| `tools/setup-subproject components/ask` | `sh org-e2e/run linux-vm --memory-mib 4608 --cpus 2` |
| `tools/setup-subproject components/system-tools` | `sh org-e2e/run linux` |
| `tools/setup-subproject components/distro` | `sh org-e2e/run linux-vm --memory-mib 6144 --cpus 4 --seconds 10800` |

Ask stages a shallow Git checkout so the agent records the selected commit
when Cargo builds it. The Arch guest checks that commit before running the
private Wayfire session suite. Distro
boots and installs from a clean Git checkout with the selected commit’s full history on a reserved KVM host. Before running either VM journey, repeat setup with the fleet's `GOOARCHY_TEST_IMAGE` (backing image filename) and
`GOOARCHY_VM_IMAGE_SHA256` in the environment. Distro also needs an available
loopback port in `GOOARCHY_VM_SSH_PORT`. For a shallow source checkout, setup retrieves missing ancestry from its origin into temporary staging. System Tools stages a shallow Git checkout of the selected commit, builds the CLI in a
disposable Linux guest and checks launcher installation and removal.

For a differently named directory, pass the profile as the second argument.
For a new component, pass its native command, for example
`tools/setup-subproject components/editor -- tests/editor/run` after committing
the journey. The command runs at the root of the staged revision. Select the
platform its dependencies require when invoking `org-e2e/run`.

Setup captures the current fixture settings in the managed source and command
bundle. After selecting or changing fixtures, rerun the same setup command.
The refresh preserves custom journey scripts, launchers and extra input files.

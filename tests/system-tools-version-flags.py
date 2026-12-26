#!/usr/bin/env python3
"""Check every Gooarchy system binary's source-version contract in isolation."""

import json
import os
from pathlib import Path
import subprocess
import tempfile


TOOLS = (
    "gooarchy",
    "gooarchy-boot",
    "gooarchy-agent",
    "gooarchy-hw",
    "gooarchy-lock",
    "gooarchy-look",
    "gooarchy-network",
    "gooarchy-software",
    "gooarchy-source",
    "gooarchy-update",
)


def check_revision_rebuilds(root, temporary, environment):
    # A private repository lets us move HEAD without touching the caller's refs.
    repository = temporary / "repository.git"
    checkout = temporary / "checkout"
    subprocess.run(["git", "init", "--bare", str(repository)], check=True)
    subprocess.run(
        ["git", "-C", str(repository), "fetch", "--depth=1", str(root),
         "HEAD:refs/heads/revision-test"], check=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "worktree", "add", str(checkout), "revision-test"], check=True,
    )

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=checkout, text=True).strip()

    def build(*packages, expect_fresh=False):
        command = ["cargo", "build", "--locked"]
        for package in packages:
            command.extend(["-p", package])
        build_env = {**environment, "GIT_CEILING_DIRECTORIES": str(checkout)}
        if expect_fresh:
            output = subprocess.check_output(
                [*command, "--message-format=json"], cwd=checkout / "system-tools",
                env=build_env, text=True,
            )
            for line in output.splitlines():
                event = json.loads(line)
                if event["reason"] == "compiler-artifact" and not event["fresh"]:
                    raise SystemExit(f"unrelated tag triggered a rebuild of {event['target']['name']}")
        else:
            subprocess.run(command, cwd=checkout / "system-tools", env=build_env, check=True)

    binaries = Path(environment["CARGO_TARGET_DIR"]) / "debug"

    def check_versions():
        build("gooarchy-source", "gooarchy-software")
        commit = git("rev-parse", "HEAD")
        source = subprocess.check_output(
            [binaries / "gooarchy-source", "--version"], cwd=checkout, env=environment, text=True
        )
        if source.split()[-1:] != [commit]:
            raise SystemExit(f"gooarchy-source --version expected {commit}, got {source!r}")

        software = subprocess.check_output(
            [binaries / "gooarchy-software", "version"], cwd=checkout, env=environment, text=True
        )
        if f"Gooarchy: not installed (commit {commit})" not in software.splitlines():
            raise SystemExit(f"gooarchy-software version expected {commit}, got {software!r}")

    def advance(message):
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-q", "--allow-empty", "-m", message)

    git("pack-refs", "--all")
    check_versions()
    for message in ("advance packed branch", "advance loose branch"):
        advance(message)
        build("gooarchy-common")
        check_versions()
    git("checkout", "--detach", "HEAD~2")
    check_versions()

    # Git branch names on Linux can contain arbitrary non-UTF-8 bytes.
    git("switch", "-q", "-c", b"revision-\xff")
    check_versions()
    advance("advance non-UTF-8 branch")
    build("gooarchy-common")
    check_versions()
    # A truncated HEAD path would watch the existing sibling and miss the commit.
    (temporary / "two").mkdir()
    checkout = temporary / "two\nlines"
    subprocess.run(["git", "clone", "--no-checkout", str(repository), str(checkout)], check=True)
    git("switch", "--detach", "origin/revision-test")
    check_versions()
    advance("advance detached HEAD in newline path")
    check_versions()

    # Reuse the standalone clone at an ordinary path for incremental freshness.
    checkout = checkout.rename(temporary / "ordinary")
    for state in ("detached", "loose"):
        if state == "loose":
            git("switch", "-c", "ordinary-branch")
        check_versions()
        git("tag", f"unrelated-{state}")
        build("gooarchy-source", "gooarchy-software", expect_fresh=True)
        advance(f"advance ordinary {state} HEAD")
        check_versions()

    # Trimming the active ref would watch its stationary sibling.
    git("switch", "-c", "ordinary-branch\u00a0")
    check_versions()
    advance("advance whitespace-suffixed branch")
    check_versions()


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = root / "system-tools" / "Cargo.toml"
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()

    with tempfile.TemporaryDirectory(prefix="gooarchy-version-flags-") as temporary:
        temporary_path = Path(temporary)
        fake_commands = temporary_path / "bin"
        fake_commands.mkdir()
        native_link_dir = temporary_path / "native"
        native_link_dir.mkdir()

        # The CI image has PAM's runtime library but not its unversioned linker name.
        pam_link = next(
            (
                Path(line.split("=>", 1)[1].strip())
                for line in subprocess.check_output(
                    ["ldconfig", "-p"], text=True
                ).splitlines()
                if "libpam.so.0 " in line and "=>" in line
            ),
            None,
        )
        if pam_link is None or not pam_link.is_file():
            raise SystemExit("the CI runner does not expose its PAM runtime library")
        (native_link_dir / "libpam.so").symlink_to(pam_link)

        call_log = temporary_path / "external-command-calls"
        for name in ("flock", "systemd-inhibit", "pacman", "sudo"):
            command = fake_commands / name
            command.write_text(
                '#!/bin/sh\nprintf "%s\\n" "${0##*/}" >>"$GOOARCHY_VERSION_TEST_CALL_LOG"\nexit 97\n',
                encoding="utf-8",
            )
            command.chmod(0o755)

        environment = os.environ.copy()
        original_home = Path(environment.get("HOME", str(Path.home())))
        environment.setdefault("RUSTUP_HOME", str(original_home / ".rustup"))
        environment.setdefault("CARGO_HOME", str(original_home / ".cargo"))
        rustflags = environment.get("RUSTFLAGS", "").strip()
        environment["RUSTFLAGS"] = f"{rustflags} -L native={native_link_dir}".strip()
        environment["GOOARCHY_VERSION_TEST_CALL_LOG"] = str(call_log)
        environment["PATH"] = f"{fake_commands}{os.pathsep}{environment.get('PATH', '')}"
        environment["HOME"] = str(temporary_path)
        environment["XDG_RUNTIME_DIR"] = str(temporary_path)
        environment["WAYLAND_DISPLAY"] = "gooarchy-version-test-no-display"

        subprocess.run(
            ["cargo", "build", "--manifest-path", str(manifest), "--workspace", "--locked"],
            cwd=root,
            env=environment,
            check=True,
        )
        target = Path(
            environment.get("CARGO_TARGET_DIR", root / "system-tools" / "target")
        ) / "debug"

        for name in TOOLS:
            result = subprocess.run(
                [str(target / name), "--version"],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
            )
            last_token = result.stdout.split()[-1] if result.stdout.split() else ""
            if result.returncode != 0 or result.stderr or last_token != commit:
                raise SystemExit(
                    f"{name} --version violated the source-commit contract "
                    f"(exit {result.returncode}, final token {last_token!r})"
                )

        if call_log.exists() and call_log.read_text(encoding="utf-8"):
            raise SystemExit("a --version command invoked a guarded external command")

        environment["CARGO_TARGET_DIR"] = str(temporary_path / "revision-target")
        check_revision_rebuilds(root, temporary_path, environment)

    print("all system-tool --version commands report the exact source commit")


if __name__ == "__main__":
    main()

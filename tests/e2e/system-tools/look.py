#!/usr/bin/env python3
"""Exercise the built front command and look CLI in a private bubblewrap filesystem.

Usage: look.py BUILD_BIN_DIR
Requires Linux, bubblewrap and Python 3. Helpers are fixtures, not desktop acceptance.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix="look-journey-") as directory:
    root = Path(directory)
    for name in ("bin", "helpers", "themes", "home", "lib"):
        (root / name).mkdir()
    for name in ("gooarchy", "gooarchy-look"):
        shutil.copy2(Path(sys.argv[1]) / name, root / "bin" / name)
    for name in ("example-light", "example-dark", "incomplete-dark"):
        (root / "themes" / name).mkdir()
    for library in Path("/usr/lib").iterdir():
        if library.name != "gooarchy-flavorings":
            (root / "lib" / library.name).symlink_to("/tmp/host-lib/" + library.name)
    (root / "lib/gooarchy-flavorings").mkdir()
    helpers = root / "helpers"

    def helper(name, body):
        path = helpers / ("gooarchy-" + name)
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    helper("theme-lookup", "echo /usr/share/gooarchy-flavorings/themes/example-dark")
    helper("theme-refresh", "echo refreshed; echo refresh-note >&2")
    for name in ("wallpaper", "theme-integrations"):
        helper(name, '''printf '%s\\n' "$@" >> /tmp/work/calls
case "$*" in
  list|"font list") printf 'First Choice\\nSecond Choice\\n';;
  *) printf 'helper-out\\n';;
esac
printf 'helper-note\\n' >&2''')

    def run(args, data=b""):
        return subprocess.run([
            "bwrap", "--ro-bind", "/", "/", "--unshare-all", "--die-with-parent", "--proc", "/proc", "--dev", "/dev",
            "--tmpfs", "/home", "--tmpfs", "/run", "--tmpfs", "/tmp",
            "--bind", str(root), "/tmp/work",
            "--ro-bind", "/usr/lib", "/tmp/host-lib",
            "--ro-bind", str(root / "lib"), "/usr/lib",
            "--ro-bind", str(helpers), "/usr/lib/gooarchy-flavorings",
            "--tmpfs", "/usr/share",
            "--ro-bind", str(root / "themes"), "/usr/share/gooarchy-flavorings/themes",
            "--clearenv", "--setenv", "HOME", "/tmp/work/home",
            "--setenv", "PATH", "/usr/bin:/bin", "--chdir", "/tmp/work",
            "/tmp/work/bin/gooarchy", "look", *args,
        ], input=data, capture_output=True, check=False)

    def expect(args, out, err=b"", code=0, data=b""):
        result = run(args, data)
        assert (result.returncode, result.stdout, result.stderr) == (code, out, err), (
            args, result.returncode, result.stdout, result.stderr)

    help_result = run(["--help"])
    assert help_result.returncode == 0 and help_result.stderr == b"", help_result
    help_text = help_result.stdout
    assert help_text.startswith(b"Usage: gooarchy look ")
    for args in ([], ["-h"], ["--help"]):
        expect(args, help_text)
    for args in (["unknown"], [b"\xff"], ["current", "extra"],
                 ["--help", "extra"], ["set"], ["set", "example", "extra"],
                 ["wallpaper"], ["wallpaper", b"\xff"], ["font", b"\xff"],
                 ["wallpaper", "next", "extra"], ["font", "current", "extra"]):
        result = run(args)
        assert result.returncode == 2 and result.stdout == b"" and result.stderr.endswith(help_text + b"\n"), (args, result)
    for args, reason in ((["set", b"\xff"], b"theme names"),
                         (["wallpaper", "set", b"\xff"], b"wallpaper names"),
                         (["font", "set", b"\xff"], b"font family names")):
        expect(args, b"", b"gooarchy-look: " + reason + b" must be UTF-8\n\n" + help_text + b"\n", 2)
    expect(["list"], b"example\n")
    expect(["current"], b"example (dark)\n")
    expect(["set", "example"], b"refreshed\nSelected theme: example\n", b"refresh-note\n")
    assert (root / "home/.config/gooarchy/theme").read_text().strip() == "example"
    expect(["pick"], b"1. example\nChoose a theme number (Enter or 0 cancels): refreshed\nSelected theme: example\n", b"refresh-note\n", data=b"1\n")
    for category, actions, prefix in (("wallpaper", ("current", "list", "next"), []),
                                      ("font", ("current", "list"), ["font"])):
        for action in actions:
            expected = b"First Choice\nSecond Choice\n" if action == "list" else b"helper-out\n"
            (root / "calls").write_text("")
            expect([category, action], expected, b"helper-note\n")
            assert (root / "calls").read_text().splitlines() == prefix + [action]
        (root / "calls").write_text("")
        expect([category, "set", "A Unicode \u2603 Choice"], b"helper-out\n", b"helper-note\n")
        assert (root / "calls").read_text().splitlines() == prefix + ["set", "A Unicode \u2603 Choice"]
        (root / "calls").write_text("")
        result = run([category, "pick"], b"2\n")
        assert result.returncode == 0 and result.stdout.startswith(b"1. First Choice\n2. Second Choice\n") and result.stdout.endswith(b"helper-out\n") and result.stderr == b"helper-note\nhelper-note\n", result
        assert (root / "calls").read_text().splitlines() == prefix + ["list"] + prefix + ["set", "Second Choice"]
    helper("wallpaper", "printf 'partial\\n'; printf 'failure-note\\n' >&2; exit 7")
    expect(["wallpaper", "next"], b"partial\n", b"failure-note\ngooarchy-look: /usr/lib/gooarchy-flavorings/gooarchy-wallpaper failed with exit status 7\n", 1)
    print("PASS: look CLI journey (fixture helpers; real front command and look executable)")

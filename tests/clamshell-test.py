#!/usr/bin/env python3
"""Test Gooarchy's clamshell mode (gooarchy-clamshell on the lid switch) in a headless Scottland.

Needs a Scottland checkout with its plugin and test helpers built (make test-hooks), whose
Scottland has output control (scottland-output, from v0.3.0, the pinned tag); run it on a test
machine, never on a desktop in use. Everything it creates is under this checkout's
build/clamshell-test/ and the session under the Scottland checkout's build/gooarchy-clamshell-test/
(where Scottland's harness keeps sessions), both removed at the start of the next run; the session
is stopped at the end.

  tests/clamshell-test.py /path/to/scottland      exits 1 if anything fails

The session runs Scottland's shipped config plus Gooarchy's lid fragment (35-gooarchy-lid) and
no other integration. Setup the test supplies, none of it Gooarchy's code: a laptop with a dock
(the first virtual output is named eDP-1 and outputs added later DP-1, by tests/output-names.c,
a copy of Scottland's; docking adds and removes DP-1 through Wayfire's headless-output IPC), the lid
(Scottland's test-only virtual switch takes Wayfire's own switch path, only libinput bypassed, and
/proc/acpi/button/lid/LID0/state is a file the test writes with each event, bound in place where
gooarchy-clamshell runs), the connected connectors (GOOARCHY_DRM_PATH), and the panel's configured scale
and position (an overrides.ini in the session's own config), and failing output control
(Scottland's scottland-output, wrapped to fail while the test holds a fault file: turning an
output on or off refused, a turn-off that applies but reports failure, an output list that fails
or is malformed), and a user's BASH_ENV file for the script's runs. gooarchy-clamshell is wrapped to see that
lid and those connectors and to record when it finished and its exit status; the script itself
runs unchanged.

Oracles: Wayfire's own output list (which outputs are on, and their layout geometry, where the
scale shows as logical size) and a screencopy of the panel (grim -o) for whether it renders.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "tests/headless.sh").exists():
    sys.exit(__doc__.split("\n\n")[1])
scottland = Path(sys.argv[1]).resolve()
root = repo / "build/clamshell-test"
failures, passes = [], 0


def check(name, ok, detail=""):
    global passes
    if not ok:
        failures.append(name)
    else:
        passes += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f": {detail}"), flush=True)
    return ok


def wait(predicate, timeout=15.0):
    """Poll predicate() until truthy; (ok, last value)."""
    deadline = time.monotonic() + timeout
    value = predicate()
    while not value and time.monotonic() < deadline:
        time.sleep(0.05)
        value = predicate()
    return bool(value), value


if root.exists():
    shutil.rmtree(root)
home, bin_dir, hooks = root / "home", root / "bin", root / "hooks"
for directory in (home, bin_dir, hooks, root / "tmp"):
    directory.mkdir(parents=True)

# Scottland's helpers with Gooarchy's lid fragment added; no other integration's generators (an
# Omarchy adapter's would import the test machine's own Hyprland config).
built = scottland / "build/hooks"
for entry in built.iterdir():
    if entry.name == "libexec":
        (hooks / "libexec").mkdir()
        for item in entry.iterdir():
            if item.name != "scottland-output":
                (hooks / "libexec" / item.name).symlink_to(item.resolve())
    elif entry.name in ("config.d", "autostart.d"):
        (hooks / entry.name).mkdir(parents=True)
        for item in entry.iterdir():
            if "omarchy" not in item.name:
                (hooks / entry.name / item.name).symlink_to(item.resolve())
    else:
        (hooks / entry.name).symlink_to(entry.resolve())
(hooks / "config.d/35-gooarchy-lid").symlink_to(repo / "session/35-gooarchy-lid")
(hooks / "autostart.d/45-gooarchy-clamshell").symlink_to(repo / "session/autostart.d/45-gooarchy-clamshell")

fault = root / "output-on-fails"
off_refused = root / "output-off-fails"            # the panel stays on and the change reports failure
off_misreported = root / "output-off-misreported"  # the panel goes off but the change reports failure
off_then_blind = root / "output-off-then-blind"    # the panel goes off, reports failure, and the list then fails
list_fails = root / "output-list-fails"
list_malformed = root / "output-list-malformed"
real_output = (built / "libexec/scottland-output").resolve()
(hooks / "libexec/scottland-output").write_text(f'''#!/bin/sh
# Test stand-in: Scottland's scottland-output, failing in the ways the test's fault files ask for.
if [ "$1" = list ]; then
  [ -e '{list_fails}' ] && {{ echo "scottland-output: no compositor (test fault)" >&2; exit 2; }}
  [ -e '{list_malformed}' ] && {{ echo 'not a list of outputs'; exit 0; }}
fi
if [ "$1" = set ]; then
  for arg; do
    if [ "$arg" = --on ] && [ -e '{fault}' ]; then
      echo "scottland-output: not applied (test fault)" >&2
      exit 1
    fi
    if [ "$arg" = --off ]; then
      if [ -e '{off_refused}' ]; then
        echo "scottland-output: not applied (test fault)" >&2
        exit 1
      fi
      if [ -e '{off_misreported}' ] || [ -e '{off_then_blind}' ]; then
        '{real_output}' "$@" >/dev/null
        [ -e '{off_then_blind}' ] && : >'{list_fails}'
        echo "scottland-output: not applied (test fault)" >&2
        exit 1
      fi
    fi
  done
fi
exec '{real_output}' "$@"
''')
(hooks / "libexec/scottland-output").chmod(0o755)

log = root / "calls.log"
log.touch()
lid_state = root / "lid-state"
lid_state.write_text("state:      open  \n")
drm = root / "drm"
user_bash_env = root / "user-bash-env"  # while present, the session's BASH_ENV names it
(bin_dir / "gooarchy-clamshell").write_text(f'''#!/bin/sh
# Test stand-in: run Gooarchy's script unchanged, seeing the test's lid and connectors, and record
# that it finished.
[ -e '{user_bash_env}' ] && export BASH_ENV='{user_bash_env}'
bwrap --dev-bind / / --tmpfs /proc/acpi --dir /proc/acpi/button/lid/LID0 \\
  --bind '{lid_state}' /proc/acpi/button/lid/LID0/state \\
  env GOOARCHY_DRM_PATH='{drm}' "{repo}/session/libexec/gooarchy-clamshell" "$@"; status=$?
printf 'gooarchy-clamshell-done\\t%s\\n' "$status" >>'{log}'
exit $status
''')
(bin_dir / "gooarchy-clamshell").chmod(0o755)

for connector in ("card0-eDP-1", "card0-DP-1"):
    (drm / connector).mkdir(parents=True)
(drm / "card0-eDP-1/status").write_text("connected\n")
(drm / "card0-DP-1/status").write_text("disconnected\n")
# The output names, compiled in: Scottland's harness starts Wayfire with a clean environment.
outputs_map = "HEADLESS-1=eDP-1," + ",".join(f"HEADLESS-{n}=DP-1" for n in range(2, 8))
(root / "output-names-map.c").write_text(
    "#include <stdlib.h>\n__attribute__((constructor)) static void names(void)\n"
    f'{{ setenv("SCOTTLAND_TEST_OUTPUT_NAMES", "{outputs_map}", 1); }}\n')
names = root / "output-names.so"
subprocess.run(["cc", "-shared", "-fPIC", "-O1", "-o", str(names), str(repo / "tests/output-names.c"),
                str(root / "output-names-map.c"), "-ldl"], check=True)

session_dir = scottland / "build/gooarchy-clamshell-test"
if session_dir.exists():
    shutil.rmtree(session_dir)
env = {**os.environ, "HOME": str(home), "SCOTTLAND_HEADLESS_DIR": str(session_dir),
       "SCOTTLAND_TEST_PATH": str(bin_dir), "SCOTTLAND_TEST_HOOKS": str(hooks),
       "SCOTTLAND_TEST_PRELOAD": str(names), "TMPDIR": str(root / "tmp")}


def harness(*args, timeout=60):
    return subprocess.run([str(scottland / "tests/headless.sh"), *args], env=env, text=True,
                          capture_output=True, timeout=timeout)


def ipc(method, data=None):
    reply = harness("ipc", method, json.dumps(data or {})).stdout.strip()
    try:
        return json.loads(reply)
    except ValueError:
        return reply


def run(*command):
    return harness("run", *command)


def outputs():
    reply = ipc("window-rules/list-outputs")
    return {o["name"]: {k: int(v) for k, v in o["geometry"].items()} for o in reply} \
        if isinstance(reply, list) else {}


def capture(output, name):
    path = root / f"{name}.ppm"
    result = run("timeout", "5", "grim", "-t", "ppm", "-o", output, str(path))
    if result.returncode != 0 or not path.exists():
        return None
    header = path.read_bytes()[:32].split()
    return int(header[1]), int(header[2])


def statuses():
    """gooarchy-clamshell's exit status for each run so far."""
    return [line.split("\t")[1] for line in log.read_text().splitlines()
            if line.startswith("gooarchy-clamshell-done\t")]


def done_count():
    return len(statuses())


def lid(closed):
    """The lid as the hardware reports it: the ACPI state file, then the switch event."""
    before = done_count()
    with open(lid_state, "r+") as handle:  # in place: gooarchy-clamshell's namespace binds this file
        handle.write("state:      closed\n" if closed else "state:      open  \n")
    ipc("scottland/test-switch", {"device": "Lid Switch", "state": closed})
    return wait(lambda: done_count() > before, timeout=30)


def dock(connected):
    (drm / "card0-DP-1/status").write_text("connected\n" if connected else "disconnected\n")
    if connected:
        return ipc("wayfire/create-headless-output", {"width": 1920, "height": 1080})
    return ipc("wayfire/destroy-headless-output", {"output": "DP-1"})


def output_tool(*args):
    return run(str(hooks / "libexec/scottland-output"), *args)


PANEL = {"x": 1920, "y": 0, "width": 853, "height": 480}  # 1280x720 at scale 1.5
DOCK = {"x": 0, "y": 0, "width": 1920, "height": 1080}
flag = session_dir / "state/gooarchy/clamshell/panel-off"

started = harness("start", timeout=120)
try:
    check("session starts", started.returncode == 0, started.stderr)
    config = (session_dir / "wayfire.ini").read_text()
    check("Gooarchy's lid fragment binds the lid (either way, also locked) to gooarchy-clamshell",
          "switch_command_gooarchy_lid = gooarchy-clamshell" in config and
          "switch_locked_gooarchy_lid = true" in config and "switch_state_gooarchy_lid = toggle" in config)

    # The user's display settings: the panel at scale 1.5 right of where the dock goes.
    (session_dir / "config/scottland/overrides.ini").write_text(
        "[output:eDP-1]\nscale = 1.5\nposition = 1920,0\n\n[output:DP-1]\nposition = 0,0\n")
    output_tool("reset")
    ok, seen = wait(lambda: outputs().get("eDP-1") == PANEL)
    check("setup: the panel at its configured scale 1.5 and position 1920,0", ok, seen)

    dock(True)
    ok, seen = wait(lambda: outputs().get("DP-1") == DOCK)
    check("setup: docked, DP-1 at 0,0", ok, seen)

    ok, _ = lid(True)
    check("closing the lid runs gooarchy-clamshell", ok)
    ok, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("docked lid close turns the laptop panel off", ok, seen)
    check("the external display stays on, in place", outputs().get("DP-1") == DOCK, outputs())
    check("the panel produces no frames (screencopy of eDP-1 fails)", capture("eDP-1", "closed") is None)
    check("the script records that it turned the panel off", flag.exists())

    ok, _ = lid(False)
    check("opening the lid runs gooarchy-clamshell", ok)
    ok, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("lid open brings the panel back at its scale (1.5) and position (1920,0)", ok, seen)
    shot = capture("eDP-1", "open")
    check("the panel produces frames again (screencopy of eDP-1 returns its 1280x720 mode)", shot == (1280, 720), shot)
    check("the record is gone", not flag.exists())
    check("every run so far succeeded", set(statuses()) == {"0"}, statuses())

    # Lid open while Scottland fails to turn the panel on: the record stays, so a later lid change
    # brings the panel back instead of taking it for one the user turned off.
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("setup: docked lid close turns the panel off again", ok and ok2 and flag.exists(), seen)
    fault.touch()
    ok, _ = lid(False)
    check("lid open with a failing output change reports the failure (nonzero exit)",
          ok and statuses()[-1] != "0", statuses()[-1:])
    check("the failed lid open leaves the panel off and keeps the record",
          "eDP-1" not in outputs() and flag.exists(), (outputs(), flag.exists()))
    ok, _ = lid(True)
    check("the next lid close keeps the record: the panel off is still the script's",
          ok and statuses()[-1] == "0" and "eDP-1" not in outputs() and flag.exists(),
          (statuses()[-1:], outputs(), flag.exists()))
    fault.unlink()
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("the retried lid open brings the panel back at its scale (1.5) and position (1920,0)",
          ok and ok2 and statuses()[-1] == "0", (seen, statuses()[-1:]))
    check("the record is gone once the panel is on", not flag.exists())
    after_fault = done_count()

    # A panel the user turned off stays off while docked.
    output_tool("set", "eDP-1", "--off")
    ok, seen = wait(lambda: "eDP-1" not in outputs())
    check("setup: the user turns the laptop display off", ok, seen)
    ok, _ = lid(True)
    check("lid close runs gooarchy-clamshell", ok)
    check("lid close leaves the user's choice alone", "eDP-1" not in outputs() and not flag.exists(),
          (outputs(), flag.exists()))
    ok, _ = lid(False)
    check("lid open runs gooarchy-clamshell", ok)
    check("lid open keeps the display the user turned off off while docked", "eDP-1" not in outputs(), outputs())

    # Undocking with the panel turned off by hand: nothing else shows the desktop, so it comes on.
    dock(False)
    ok, seen = wait(lambda: "DP-1" not in outputs())
    check("setup: undocked", ok, seen)
    ok, _ = lid(True)
    check("undocked lid close runs gooarchy-clamshell", ok)
    ok, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("with no external display, the panel turned off by hand comes back on, as configured", ok, seen)
    ok, _ = lid(False)
    check("undocked lid open: the panel stays on", ok and outputs().get("eDP-1") == PANEL, outputs())

    # Session start with the lid already closed on a dock: the panel starts off. The session's
    # start hook, run as Scottland's autostart does, inside the compositor.
    dock(True)
    ok, seen = wait(lambda: outputs().get("DP-1") == DOCK)
    check("setup: docked again", ok, seen)
    with open(lid_state, "r+") as handle:
        handle.write("state:      closed\n")
    before = done_count()
    ipc("stipc/run", {"cmd": str(hooks / "autostart.d/45-gooarchy-clamshell")})
    ok, _ = wait(lambda: done_count() > before, timeout=30)
    check("the session start hook runs gooarchy-clamshell", ok)
    ok, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("a session starting closed on a dock turns the panel off", ok, seen)
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("then opening the lid brings it back as configured", ok and ok2, seen)
    check("every run after the failure succeeded", set(statuses()[after_fault:]) == {"0"},
          statuses()[after_fault:])

    # The user's own display mode for the panel survives the lid: off and back at that mode.
    USER_PANEL = {"x": 1920, "y": 0, "width": 960, "height": 600}  # 1440x900 at scale 1.5
    output_tool("set", "eDP-1", "--mode", "1440x900")
    ok, seen = wait(lambda: outputs().get("eDP-1") == USER_PANEL)
    check("setup: the user picks 1440x900 for the panel", ok, seen)
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("docked lid close turns the panel at the user's mode off", ok and ok2 and flag.exists(), seen)
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == USER_PANEL, timeout=10)
    check("lid open brings the panel back at the user's mode (1440x900), scale and position",
          ok and ok2, seen)
    shot = capture("eDP-1", "user-mode")
    check("the panel renders at the user's mode (screencopy returns 1440x900)", shot == (1440, 900), shot)
    output_tool("set", "eDP-1", "--mode", "1280x720")
    ok, seen = wait(lambda: outputs().get("eDP-1") == PANEL)
    check("setup: the user goes back to 1280x720", ok, seen)

    # An external display the user turned off does not count: closing the lid keeps the panel on.
    output_tool("set", "DP-1", "--off")
    ok, seen = wait(lambda: "DP-1" not in outputs())
    check("setup: docked, the user turns the external display off", ok, seen)
    ok, _ = lid(True)
    check("lid close with the external display off leaves the panel on, the only display",
          ok and statuses()[-1] == "0" and outputs().get("eDP-1") == PANEL and not flag.exists(),
          (statuses()[-1:], outputs(), flag.exists()))
    output_tool("set", "DP-1", "--on")
    ok, seen = wait(lambda: outputs().get("DP-1") == DOCK)
    check("setup: the user turns the external display back on", ok, seen)
    ok, _ = lid(False)
    check("lid open: both displays stay on", ok and outputs().get("eDP-1") == PANEL and
          outputs().get("DP-1") == DOCK, outputs())
    check("every run with the user's choices succeeded", set(statuses()[after_fault:]) == {"0"},
          statuses()[after_fault:])

    # A refused turn-off: the panel is still on, so no record (it is not the script's to restore).
    off_refused.touch()
    ok, _ = lid(True)
    check("lid close whose turn-off is refused reports the failure (nonzero exit)",
          ok and statuses()[-1] != "0", statuses()[-1:])
    check("the refused turn-off leaves the panel on and no record",
          outputs().get("eDP-1") == PANEL and not flag.exists(), (outputs(), flag.exists()))
    off_refused.unlink(missing_ok=True)
    ok, _ = lid(False)
    check("lid open after it: the panel stays on, the run succeeds",
          ok and statuses()[-1] == "0" and outputs().get("eDP-1") == PANEL, (statuses()[-1:], outputs()))

    # A turn-off that reports failure but took effect: the script asks again, sees the panel off, and
    # keeps its record, so opening the lid brings the panel back.
    off_misreported.touch()
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("lid close whose turn-off reports failure but applies: nonzero exit, panel off, record kept",
          ok and ok2 and statuses()[-1] != "0" and flag.exists(), (statuses()[-1:], seen, flag.exists()))
    off_misreported.unlink(missing_ok=True)
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("lid open brings that panel back as configured and drops the record",
          ok and ok2 and statuses()[-1] == "0" and not flag.exists(), (seen, flag.exists()))

    # A turn-off that fails and then the panel's state cannot be read: unknown, so the record stays.
    off_then_blind.touch()
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("lid close whose turn-off fails with the state then unreadable: nonzero exit, record kept",
          ok and ok2 and statuses()[-1] != "0" and flag.exists(), (statuses()[-1:], seen, flag.exists()))
    off_then_blind.unlink(missing_ok=True)
    list_fails.unlink(missing_ok=True)
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("lid open brings the panel back as configured and drops the record",
          ok and ok2 and statuses()[-1] == "0" and not flag.exists(), (seen, flag.exists()))

    # A malformed output list changes nothing and loses no record; the next good run restores.
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("setup: docked lid close turns the panel off", ok and ok2 and flag.exists(), seen)
    list_malformed.touch()
    ok, _ = lid(False)
    check("lid open with a malformed output list changes nothing and keeps the record",
          ok and "eDP-1" not in outputs() and outputs().get("DP-1") == DOCK and flag.exists(),
          (outputs(), flag.exists()))
    list_malformed.unlink(missing_ok=True)
    before = done_count()
    ipc("stipc/run", {"cmd": str(hooks / "autostart.d/45-gooarchy-clamshell")})
    ok, _ = wait(lambda: done_count() > before, timeout=30)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("the next run with a good list brings the panel back and drops the record",
          ok and ok2 and statuses()[-1] == "0" and not flag.exists(), (seen, flag.exists()))

    # A user's BASH_ENV changes nothing: one that sets the field separator to tab and newline...
    user_bash_env.write_text("IFS=$'\\t\\n'\n")
    ok, _ = lid(True)
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("with the user's BASH_ENV, docked lid close turns the panel off with its record",
          ok and ok2 and statuses()[-1] == "0" and flag.exists(), (statuses()[-1:], seen, flag.exists()))
    ok, _ = lid(False)
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("with the user's BASH_ENV, lid open brings the panel back and drops the record",
          ok and ok2 and statuses()[-1] == "0" and not flag.exists(), (seen, flag.exists()))
    # ...and one that defines a shell function named false that succeeds.
    user_bash_env.write_text("false() { return 0; }\n")
    output_tool("set", "eDP-1", "--off")
    ok, seen = wait(lambda: "eDP-1" not in outputs())
    check("setup: the user turns the laptop display off", ok, seen)
    ok, _ = lid(True)
    check("with the user's BASH_ENV, docked lid close leaves the user's choice alone (no record)",
          ok and statuses()[-1] == "0" and "eDP-1" not in outputs() and not flag.exists(),
          (statuses()[-1:], outputs(), flag.exists()))
    ok, _ = lid(False)
    check("with the user's BASH_ENV, lid open keeps the display the user turned off off",
          ok and "eDP-1" not in outputs() and not flag.exists(), (outputs(), flag.exists()))
    user_bash_env.unlink()
    output_tool("set", "eDP-1", "--on")
    ok, seen = wait(lambda: outputs().get("eDP-1") == PANEL)
    check("setup: the user turns the laptop display back on", ok, seen)

    # Lid events in quick succession: runs take turns, and the last lid position wins.
    def flurry(states):
        before = done_count()
        for closed in states:
            with open(lid_state, "r+") as handle:
                handle.write("state:      closed\n" if closed else "state:      open  \n")
            ipc("scottland/test-switch", {"device": "Lid Switch", "state": closed})
        return wait(lambda: done_count() >= before + len(states), timeout=60)

    ok, _ = flurry([True, False, True, False, True])
    ok2, seen = wait(lambda: "eDP-1" not in outputs(), timeout=10)
    check("quick lid changes ending closed: every change runs, the panel ends off with its record",
          ok and ok2 and flag.exists() and outputs().get("DP-1") == DOCK, (seen, flag.exists()))
    ok, _ = flurry([False, True, False, True, False])
    ok2, seen = wait(lambda: outputs().get("eDP-1") == PANEL, timeout=10)
    check("quick lid changes ending open: the panel ends on as configured, no record",
          ok and ok2 and not flag.exists(), (seen, flag.exists()))
    check("every quick-succession run succeeded", set(statuses()[-10:]) == {"0"}, statuses()[-10:])
finally:
    if (session_dir / "wayfire.log").exists():  # evidence outlives the session directory
        shutil.copy(session_dir / "wayfire.log", root / "wayfire.log")
    harness("stop")

print(f"\n{passes} passed, {len(failures)} failed")
sys.exit(1 if failures else 0)

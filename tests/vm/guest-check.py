#!/usr/bin/env python3
"""Check a Gooarchy session from inside the guest (tests/vm/run.sh copies and runs this).

  guest-check.py OUTDIR [--gpu virgl|software]
  guest-check.py OUTDIR --install-observation fresh-install|ordinary-rerun

Waits for the Scottland session the boot started on tty1, enters its environment, then uses it
the way a person would, through Wayfire's virtual input (stipc): Super+Enter for a terminal, the
flavorings' keys for Strata and Chromium, Super+drag to move windows into the periphery and onto
a rail. Each step is checked against Scottland's own model (scottland/layout-state) and against
the screen (grim). Checks named "config: ..." only read configuration or state; the others
exercise behavior. Observations record what the built system lacks (DEFICIT.md) and never fail.

Writes results.json, screenshots and session logs to OUTDIR, also when something breaks midway;
exits 1 if a check fails. Every compositor call has a deadline, and so does the whole run.
"""
import configparser
import glob
import http.server
import json
import os
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

OUT = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "/tmp/gooarchy-check/out"
GPU = sys.argv[sys.argv.index("--gpu") + 1] if "--gpu" in sys.argv else "virgl"
RUNTIME = f"/run/user/{os.getuid()}"
HOME = os.path.expanduser("~")
WAYFIRE_LOG = f"{HOME}/.local/state/scottland/wayfire.log"
IPC_TIMEOUT = 10
IPC_MAX_REPLY = 16 * 1024 * 1024
RUN_DEADLINE = 1800
results = []
observations = []
failures = 0
screenshots_failed = []
software_command_results = []


class Deadline(Exception):
    pass


def log(message):
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def check(name, ok, detail=""):
    global failures
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    failures += 0 if ok else 1
    log(f"{'PASS' if ok else 'FAIL'} {name}{': ' + str(detail) if detail else ''}")
    return ok


def observe(name, value):
    """A fact about the built system recorded for DEFICIT.md; never fails the run."""
    observations.append({"observation": name, "value": value})
    log(f"OBSERVED {name}: {value}")


def run(*command, timeout=20):
    try:
        r = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except Exception as error:
        return f"({error})"


def run_rc(*command, timeout=20):
    try:
        r = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip()
    except Exception as error:
        return -1, f"({error})"


def software_command(*command, input_text=None, env=None, timeout=60):
    """Run one Gooarchy software command and preserve its output in the VM evidence."""
    try:
        result = subprocess.run(
            command, input=input_text, capture_output=True, text=True, timeout=timeout, env=env
        )
        output = (result.stdout + result.stderr).strip()
        record = {
            "command": list(command),
            "exit_code": result.returncode,
            "output": output if len(output) <= 12000 else output[:6000] + "\n... output truncated ...\n" + output[-6000:],
        }
        software_command_results.append(record)
        return result.returncode, output
    except Exception as error:
        detail = f"{type(error).__name__}: {error}"
        software_command_results.append({"command": list(command), "error": detail})
        return -1, detail


def software_picker_command(*command, selection, timeout=180):
    """Choose a package first, then answer pacman after its confirmation appears."""
    process = None
    output = bytearray()
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        process.stdin.write(f"{selection}\n".encode())
        process.stdin.flush()

        deadline = time.monotonic() + timeout
        confirmation_sent = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            ready, _, _ = select.select([process.stdout], [], [], min(remaining, 0.25))
            if ready:
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    break
                output.extend(chunk)
                if not confirmation_sent and b"[Y/n]" in output:
                    process.stdin.write(b"y\n")
                    process.stdin.flush()
                    process.stdin.close()
                    confirmation_sent = True
            if process.poll() is not None and not ready:
                break

        process.wait(timeout=max(0, deadline - time.monotonic()))
        while select.select([process.stdout], [], [], 0)[0]:
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            output.extend(chunk)
        rendered = output.decode("utf-8", errors="replace").strip()
        stored_output = (
            rendered
            if len(rendered) <= 12000
            else rendered[:6000] + "\n... output truncated ...\n" + rendered[-6000:]
        )
        software_command_results.append({
            "command": list(command),
            "exit_code": process.returncode,
            "output": stored_output,
        })
        return process.returncode, rendered
    except Exception as error:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        detail = f"{type(error).__name__}: {error}\n{output.decode('utf-8', errors='replace')}"
        software_command_results.append({"command": list(command), "error": detail})
        return -1, detail
    finally:
        if process is not None:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()


def wait_for(predicate, timeout=30, interval=0.25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except Deadline:
            raise
        except Exception:
            pass
        time.sleep(interval)
    return None


# ---- talking to Wayfire ---------------------------------------------------------------------

def recv_exactly(sock, size):
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError(f"the compositor closed the connection after {len(data)} of {size} bytes")
        data += chunk
    return data


def ipc(method, data=None, path=None):
    """One Wayfire IPC call, with a deadline, EOF and size checks."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(IPC_TIMEOUT)
        s.connect(path or os.environ["WAYFIRE_SOCKET"])
        body = json.dumps({"method": method, "data": data or {}}).encode()
        s.sendall(struct.pack("<I", len(body)) + body)
        size = struct.unpack("<I", recv_exactly(s, 4))[0]
        if size > IPC_MAX_REPLY:
            raise ConnectionError(f"reply of {size} bytes is too large")
        return json.loads(recv_exactly(s, size))


def session_env():
    """The running session's environment, as Scottland recorded it (autostart.d/01-record-environment)."""
    for path in sorted(glob.glob(f"{RUNTIME}/scottland/*.env")):
        env = {}
        with open(path, "rb") as f:
            for entry in f.read().split(b"\0"):
                key, sep, value = entry.decode(errors="replace").partition("=")
                if sep:
                    env[key] = value
        sock = env.get("WAYFIRE_SOCKET")
        if sock and os.path.exists(sock):
            try:
                ipc("scottland/layout-state", path=sock)
                return env
            except (OSError, ValueError):
                pass
    return None


def views():
    return ipc("scottland/layout-state").get("views", [])


def view(view_id):
    return next((v for v in views() if v.get("id") == view_id), None)


def find(app_id_part):
    for v in views():
        if app_id_part.lower() in (v.get("app_id") or "").lower():
            return v
    return None


def all_views():
    return ipc("window-rules/list-views")


def focused_view_state():
    focused = next((item for item in all_views() if item.get("activated")), None)
    if focused is None:
        return None
    state = {field: focused[field] for field in ("id", "app-id", "app_id") if field in focused}
    state["activated"] = True
    state["mapped"] = focused.get("mapped")
    return state


def settings_shortcut_context(layout, binding, modifiers, focus):
    return {
        "layout": layout,
        "binding_option": "command/binding_scottland_settings",
        "active_binding": binding,
        "modifiers_at_press": list(modifiers),
        "focused_view": focus,
    }


def settings_shortcut_after_layout(layout, binding, send):
    """Send the Settings chord only when the keyboard-layout premise is confirmed."""
    if layout != "us":
        return False, None
    return True, send(layout, binding)


def press_settings_shortcut(layout, binding):
    """Capture the input state after Super is down and immediately before comma is sent."""
    pressed = []
    context = None
    try:
        key("KEY_LEFTMETA", True)
        pressed.append("KEY_LEFTMETA")
        time.sleep(0.1)
        try:
            focus = focused_view_state()
        except Exception as error:
            focus = {"capture_error": str(error)}
        context = settings_shortcut_context(layout, binding, ["KEY_LEFTMETA"], focus)
        log(f"Settings shortcut input state at comma press: {json.dumps(context, sort_keys=True)}")
        key("KEY_COMMA", True)
        pressed.append("KEY_COMMA")
        time.sleep(0.1)
    finally:
        for name in reversed(pressed):
            key(name, False)
            time.sleep(0.1)
    return context


def key(name, down):
    ipc("stipc/feed_key", {"key": name, "state": down})


def press(*names):
    for n in names:
        key(n, True)
        time.sleep(0.1)
    for n in reversed(names):
        key(n, False)
        time.sleep(0.1)


def open_with(keys, app_id, timeout):
    """Press a shortcut and wait for the app's window; press it once more if nothing came (the
    retry is recorded in the check's detail)."""
    press(*keys)
    v = wait_for(lambda: find(app_id), timeout=timeout)
    if v:
        return v, ""
    press(*keys)
    v = wait_for(lambda: find(app_id), timeout=timeout)
    return v, " (needed a second press)" if v else ""


def super_drag(v, x2, y2=None, steps=30):
    """Super+left-drag a window from its center (Scottland's move binding) to (x2, y2)."""
    box = v.get("scene_frame") or v["frame"]
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    y2 = y if y2 is None else y2
    ipc("stipc/move_cursor", {"x": x, "y": y})
    time.sleep(0.1)
    key("KEY_LEFTMETA", True)
    time.sleep(0.05)
    ipc("stipc/feed_button", {"combo": "BTN_LEFT", "mode": "press"})
    time.sleep(0.1)
    for i in range(1, steps + 1):
        ipc("stipc/move_cursor", {"x": x + (x2 - x) * i / steps, "y": y + (y2 - y) * i / steps})
        time.sleep(0.02)
    time.sleep(0.3)
    ipc("stipc/feed_button", {"combo": "BTN_LEFT", "mode": "release"})
    time.sleep(0.05)
    key("KEY_LEFTMETA", False)


# ---- the screen -----------------------------------------------------------------------------

def shot(name):
    """A grim screenshot; a missing or invalid file fails the screenshots check at the end."""
    path = os.path.join(OUT, name)
    rc = subprocess.run(["grim", path], capture_output=True, timeout=30).returncode
    ok = rc == 0 and os.path.exists(path) and open(path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    if not ok:
        screenshots_failed.append(name)
    log(f"screenshot {path}{'' if ok else ' FAILED'}")
    return ok


def grab_ppm(x, y, w, h):
    return subprocess.run(["grim", "-t", "ppm", "-g", f"{x},{y} {w}x{h}", "-"], capture_output=True,
                          timeout=30, check=True).stdout


def looks_drawn(ppm):
    """True if a PPM region shows a picture (varied, not black): the wallpaper rather than nothing."""
    parts = ppm.split(b"\n", 3)
    if len(parts) < 4 or parts[0] != b"P6":
        return False
    pixels = parts[3]
    values = pixels[::7]  # a sample of channel values
    if not values:
        return False
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return mean > 20 and var > 100


def sunlight_no_location_premise(geoclue_available, ip_lookup_allowed, saved_location):
    """Sunlight has no location only when every configured or automatic source is absent."""
    return not geoclue_available and not ip_lookup_allowed and not saved_location


def sunlight_no_location_fallback(premise, output, selected_mode, current_mode):
    """The documented fallback reports missing coordinates and preserves the selected mode."""
    return (premise and "set fallback coordinates in Settings" in output
            and current_mode == selected_mode)


def view_rectangle(item):
    """Return a mapped, non-background Wayfire view's rectangle when the API supplies one."""
    if (not isinstance(item, dict) or item.get("mapped") is False or item.get("minimized") is True
            or item.get("layer") == "background"):
        return None
    for key in ("scene_frame", "frame", "geometry"):
        box = item.get(key)
        if not isinstance(box, dict):
            continue
        try:
            rect = {name: float(box[name]) for name in ("x", "y", "width", "height")}
        except (KeyError, TypeError, ValueError):
            continue
        if rect["width"] > 0 and rect["height"] > 0:
            return rect
    return None


def rectangles_overlap(left, right):
    return (left["x"] < right["x"] + right["width"] and
            right["x"] < left["x"] + left["width"] and
            left["y"] < right["y"] + right["height"] and
            right["y"] < left["y"] + left["height"])


def uncovered_wallpaper_region(screen, views, sample_size=240, step=120):
    """Find a screen sample that does not intersect a mapped window or widget."""
    try:
        x0, y0 = int(screen["x"]), int(screen["y"])
        width, height = int(screen["width"]), int(screen["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if sample_size <= 0 or step <= 0 or width < sample_size or height < sample_size:
        return None
    covered = [rect for rect in (view_rectangle(item) for item in views) if rect]
    xmax, ymax = x0 + width - sample_size, y0 + height - sample_size
    xs = list(range(x0, xmax + 1, step))
    ys = list(range(y0, ymax + 1, step))
    if not xs or xs[-1] != xmax:
        xs.append(xmax)
    if not ys or ys[-1] != ymax:
        ys.append(ymax)
    for y in ys:
        for x in xs:
            candidate = {"x": x, "y": y, "width": sample_size, "height": sample_size}
            if not any(rectangles_overlap(candidate, rect) for rect in covered):
                return x, y, sample_size, sample_size
    return None


# ---- parsing helpers (also exercised by tests/vm/selftest.py) -------------------------------

def volume_of(text):
    """The number in wpctl's "Volume: 0.40" (None if absent)."""
    for word in text.replace("Volume:", " ").split():
        try:
            return float(word)
        except ValueError:
            continue
    return None


def sink_present(rc, inspect_output):
    """wpctl inspect @DEFAULT_AUDIO_SINK@ succeeded and describes a node."""
    return rc == 0 and "node.name" in inspect_output


def package_has_repository_signature(info, packager):
    """pacman -Qi reports the signing mechanism in Validated By, alongside the Packager."""
    fields = {}
    for line in info.splitlines():
        label, separator, value = line.partition(":")
        if separator:
            fields[label.strip()] = value.strip()
    return (
        fields.get("Packager") == packager
        and "Signature" in fields.get("Validated By", "").split()
    )


def night_longitude(now=None):
    """A longitude where it is local solar midnight right now (the sun is down at the equator)."""
    now = now or datetime.now(timezone.utc)
    hours = now.hour + now.minute / 60
    return ((-hours * 15 + 180) % 360) - 180


def helpers(pattern="/usr/lib/scottland/", session=None):
    """PIDs whose command line contains PATTERN (optionally only in login session SESSION)."""
    found = []
    for p in os.listdir("/proc"):
        if not p.isdigit() or int(p) == os.getpid():
            continue
        try:
            cmd = open(f"/proc/{p}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if pattern in cmd and not cmd.startswith(("sh -c", "/bin/sh -c")):
            if session is None or session_of(p) == session:
                found.append(int(p))
    return found


def session_gone(sid):
    return run_rc("loginctl", "show-session", sid, "-p", "State", "--value")[0] != 0


def color_scheme():
    return run("gsettings", "get", "org.gnome.desktop.interface", "color-scheme").strip("'")


def wayfire_pid():
    return run("pgrep", "-xo", "wayfire")


def session_of(pid):
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            for line in f:
                if line.startswith("0::") and "session-" in line:
                    return line.strip().rsplit("session-", 1)[1].split(".scope")[0]
    except OSError:
        pass
    return None


def session_state(sid):
    return run("loginctl", "show-session", sid, "-p", "State", "--value")


def enter_session(timeout=90):
    """Use the session running now (after a logout): its environment, and the test's virtual input."""
    env = wait_for(session_env, timeout=timeout, interval=1)
    if not env:
        return False
    os.environ.update(env)
    plugins = ipc("wayfire/get-config-option", {"option": "core/plugins"}).get("value", "")
    if "stipc" not in plugins.split():
        ipc("wayfire/set-config-options", {"core/plugins": plugins + " stipc"})
    ready = wait_for(lambda: "error" not in ipc("stipc/move_cursor", {"x": 10, "y": 10}), timeout=15)
    if ready:
        prime_keyboard()
    return ready


def prime_keyboard():
    """Wayfire's virtual keyboard (stipc) can drop the first modifier chord after it appears; a
    harmless Shift tap first keeps that test artifact out of the results."""
    press("KEY_LEFTSHIFT")
    time.sleep(0.5)


def save_session_log(name):
    try:
        shutil.copy(WAYFIRE_LOG, os.path.join(OUT, name))
    except OSError:
        pass


# ---- the checks -----------------------------------------------------------------------------

def software_system_tool_checks(*, packages_only=False):
    """Exercise the installed software tool in the live Scottland user session."""
    webapp_id = None
    server = None
    server_thread = None
    aur_package_owned = False
    xterm_restore_required = None
    try:
        gooarchy_rc, gooarchy_package = run_rc("pacman", "-Q", "gooarchy")
        scottland_rc, scottland_package = run_rc("pacman", "-Q", "scottland")
        version_rc, version = software_command("gooarchy", "software", "version")
        check(
            "gooarchy software version reports installed Gooarchy and Scottland packages",
            gooarchy_rc == 0 and scottland_rc == 0 and version_rc == 0
            and f"Gooarchy: {gooarchy_package} (commit " in version
            and f"Scottland: {scottland_package}" in version,
            version,
        )
        alias_rc, alias = software_command("gooarchy", "version")
        check("gooarchy version reports the same installed software versions",
              alias_rc == 0 and alias == version, alias)

        source_rc, source_status = software_command("gooarchy-source", "status")
        check(
            "the installed Gooarchy source bundle is adopted through Scottland's source mechanism",
            source_rc == 0 and "release:" in source_status and "installed:" in source_status
            and "running source: clean" in source_status,
            source_status,
        )

        present_rc, present = software_command("gooarchy", "software", "pkg", "present", "gooarchy")
        check("pkg present recognizes the installed Gooarchy package", present_rc == 0, present)
        missing_name = f"gooarchy-wi026-missing-{os.getpid()}"
        missing_rc, missing = software_command("gooarchy", "software", "pkg", "missing", missing_name)
        check("pkg missing recognizes a package absent from the fresh guest", missing_rc == 0, missing)

        for action in ("add", "drop"):
            usage_rc, usage = software_command("gooarchy", "software", "pkg", action)
            check(f"pkg {action} requires an explicit package name",
                  usage_rc == 2 and "PACKAGE" in usage, usage)

        aur_rc, aur = software_command("gooarchy", "software", "pkg", "aur", "accessible", timeout=60)
        check("pkg aur accessible reaches the AUR RPC", aur_rc == 0 and "AUR is accessible" in aur, aur)

        def package_choice_number(command, package):
            rc, listing = run_rc(*command, timeout=60)
            if rc != 0:
                return None, listing
            choices = []
            seen = set()
            for line in listing.splitlines():
                name = line.strip()
                if name and name not in seen:
                    seen.add(name)
                    choices.append(name)
            try:
                return choices.index(package) + 1, listing
            except ValueError:
                return None, listing

        def displayed_choice_number(listing, package):
            for line in listing.splitlines():
                line = line.removeprefix("Search AUR packages: ")
                number, separator, name = line.strip().partition(". ")
                if separator and number.isdigit() and name == package:
                    return int(number)
            return None

        install_rc, install_picker = software_command(
            "gooarchy", "software", "pkg", "install", input_text="\n"
        )
        check("pkg install lists official packages and accepts picker cancellation",
              install_rc == 0 and "Select packages to install:" in install_picker
              and "1. " in install_picker, install_picker[-500:])
        remove_rc, remove_picker = software_command(
            "gooarchy", "software", "pkg", "remove", input_text="\n"
        )
        check("pkg remove lists installed packages and accepts picker cancellation",
              remove_rc == 0 and "Select packages to remove:" in remove_picker
              and "1. " in remove_picker, remove_picker[-500:])
        aur_picker_rc, aur_picker = software_command(
            "gooarchy", "software", "pkg", "aur", "install",
            input_text="paru-bin\n\n", timeout=60
        )
        aur_picker_index = displayed_choice_number(aur_picker, "paru-bin")
        check("pkg aur install lists paru-bin and accepts picker cancellation",
              aur_picker_rc == 0 and "Select AUR packages to install:" in aur_picker
              and aur_picker_index is not None, aur_picker[-500:])

        def stage_xterm(action):
            if run_rc("pacman", "-Q", "xterm")[0] == 0:
                return True
            stage_rc, stage = software_command(
                "sudo", "-n", "pacman", "-S", "--needed", "--noconfirm", "xterm",
                timeout=180,
            )
            ready = stage_rc == 0 and run_rc("pacman", "-Q", "xterm")[0] == 0
            check(f"xterm fixture is installed before {action}", ready, stage[-500:])
            return ready

        xterm_restore_required = run_rc("pacman", "-Q", "xterm")[0] == 0
        picker_fixture_ready = stage_xterm("picker removal")
        remove_picker_index, remove_picker_choices = package_choice_number(
            ("pacman", "-Qqe"), "xterm"
        )
        install_picker_index, install_picker_choices = package_choice_number(
            ("pacman", "-Slq"), "xterm"
        )
        check("the test-only Arch package is installed and listed in both pickers",
              picker_fixture_ready and remove_picker_index is not None
              and install_picker_index is not None,
              f"fixture_ready={picker_fixture_ready}; remove_choice={remove_picker_index}; "
              f"install_choice={install_picker_index}; "
              f"remove_list_rc={0 if remove_picker_choices else 1}; "
              f"install_list_rc={0 if install_picker_choices else 1}")

        if picker_fixture_ready and remove_picker_index is not None and install_picker_index is not None:
            picker_remove_rc, picker_remove = software_picker_command(
                "gooarchy", "software", "pkg", "remove",
                selection=str(remove_picker_index), timeout=180,
            )
            picker_removed_rc, picker_removed = software_command(
                "gooarchy", "software", "pkg", "missing", "xterm"
            )
            check("pkg remove picker removes the selected official package with reason and undo",
                  picker_remove_rc == 0 and "Remove packages: xterm." in picker_remove
                  and "Reason:" in picker_remove and "Undo:" in picker_remove
                  and picker_removed_rc == 0,
                  f"{picker_remove[-500:]}\nmissing: {picker_removed}")

            picker_install_rc, picker_install = software_picker_command(
                "gooarchy", "software", "pkg", "install",
                selection=str(install_picker_index), timeout=180,
            )
            picker_installed_rc, picker_installed = software_command(
                "gooarchy", "software", "pkg", "present", "xterm"
            )
            check("pkg install picker installs the selected official package with reason and undo",
                  picker_install_rc == 0 and "Install official packages: xterm." in picker_install
                  and "Reason:" in picker_install and "Undo:" in picker_install
                  and picker_installed_rc == 0,
                  f"{picker_install[-500:]}\npresent: {picker_installed}")

        if stage_xterm("direct drop"):
            direct_drop_rc, direct_drop = software_command(
                "gooarchy", "software", "pkg", "drop", "xterm",
                input_text="y\n", timeout=180,
            )
            direct_missing_rc, direct_missing = software_command(
                "gooarchy", "software", "pkg", "missing", "xterm"
            )
            check("pkg drop removes the official test package and explains undo",
                  direct_drop_rc == 0 and "Remove packages: xterm." in direct_drop
                  and "Reason:" in direct_drop and "Undo:" in direct_drop
                  and direct_missing_rc == 0,
                  f"{direct_drop[-500:]}\nmissing: {direct_missing}")

        direct_add_rc, direct_add = software_command(
            "gooarchy", "software", "pkg", "add", "xterm",
            input_text="y\n", timeout=180,
        )
        direct_present_rc, direct_present = software_command(
            "gooarchy", "software", "pkg", "present", "xterm"
        )
        check("pkg add installs the official test package and explains undo",
              direct_add_rc == 0 and "Install official packages: xterm." in direct_add
              and "Reason:" in direct_add and "Undo:" in direct_add
              and direct_present_rc == 0,
              f"{direct_add[-500:]}\npresent: {direct_present}")

        aur_missing_rc, aur_missing = software_command(
            "gooarchy", "software", "pkg", "missing", "paru-bin"
        )
        check("paru-bin is absent before the AUR lifecycle smoke",
              aur_missing_rc == 0, aur_missing)
        if aur_missing_rc == 0:
            aur_add_rc, aur_add = software_command(
                "gooarchy", "software", "pkg", "aur", "add", "paru-bin", timeout=480
            )
            aur_present_rc, aur_present = software_command(
                "gooarchy", "software", "pkg", "present", "paru-bin"
            )
            aur_package_owned = aur_present_rc == 0
            check("pkg aur add builds and installs paru-bin with reason and undo",
                  aur_add_rc == 0 and "Build and install AUR packages: paru-bin." in aur_add
                  and "Reason:" in aur_add and "Undo:" in aur_add
                  and aur_present_rc == 0,
                  f"{aur_add[-700:]}\npresent: {aur_present}")

            if aur_package_owned:
                aur_drop_rc, aur_drop = software_command(
                    "gooarchy", "software", "pkg", "drop", "paru-bin",
                    input_text="y\n", timeout=180,
                )
                aur_dropped_rc, aur_dropped = software_command(
                    "gooarchy", "software", "pkg", "missing", "paru-bin"
                )
                check("the AUR smoke package is removed before picker installation",
                      aur_drop_rc == 0 and aur_dropped_rc == 0,
                      f"{aur_drop[-500:]}\nmissing: {aur_dropped}")
                aur_package_owned = aur_dropped_rc != 0
                if aur_dropped_rc == 0 and aur_picker_index is not None:
                    aur_picker_install_rc, aur_picker_install = software_command(
                        "gooarchy", "software", "pkg", "aur", "install",
                        input_text=f"paru-bin\n{aur_picker_index}\n", timeout=480,
                    )
                    aur_picker_present_rc, aur_picker_present = software_command(
                        "gooarchy", "software", "pkg", "present", "paru-bin"
                    )
                    aur_package_owned = aur_picker_present_rc == 0
                    check("AUR picker selection builds and installs paru-bin",
                          aur_picker_install_rc == 0
                          and "Build and install AUR packages: paru-bin." in aur_picker_install
                          and aur_picker_present_rc == 0,
                          f"{aur_picker_install[-700:]}\npresent: {aur_picker_present}")

                    if aur_package_owned:
                        aur_picker_drop_rc, aur_picker_drop = software_command(
                            "gooarchy", "software", "pkg", "drop", "paru-bin",
                            input_text="y\n", timeout=180,
                        )
                        aur_picker_missing_rc, aur_picker_missing = software_command(
                            "gooarchy", "software", "pkg", "missing", "paru-bin"
                        )
                        check("the AUR picker smoke package is removed after selection",
                              aur_picker_drop_rc == 0 and aur_picker_missing_rc == 0,
                              f"{aur_picker_drop[-500:]}\nmissing: {aur_picker_missing}")
                        aur_package_owned = aur_picker_missing_rc != 0

        if packages_only:
            return

        with tempfile.TemporaryDirectory(prefix="gooarchy-software-smoke-") as data_home:
            web_env = os.environ.copy()
            web_env["XDG_DATA_HOME"] = data_home
            applications = os.path.join(data_home, "applications")
            os.makedirs(applications, exist_ok=True)

            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    body = b"<!doctype html><title>Gooarchy software check</title>ok"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *_args):
                    pass

            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            url = f"http://127.0.0.1:{server.server_address[1]}/"
            suffix = str(os.getpid())
            launch_name = f"WI026 Smoke {suffix}"
            launch_id = f"gooarchy-webapp-wi026-smoke-{suffix}"
            webapp_id = "chrome-127.0.0.1__-Default"
            launch_path = os.path.join(applications, f"{launch_id}.desktop")
            install_app_rc, install_app = software_command(
                "gooarchy", "software", "webapp", "install", launch_name, url, env=web_env
            )
            check("webapp install writes a Gooarchy launcher in the user's XDG applications directory",
                  install_app_rc == 0 and os.path.isfile(launch_path)
                  and "X-Gooarchy-WebApp=true" in open(launch_path, errors="replace").read(), install_app)

            first_launch_rc, first_launch = software_command(
                "gooarchy", "software", "webapp", "launch", "--focus", launch_id, url, env=web_env
            )

            def app_window_ids():
                rc, windows = run_rc("scottland-ctl", "windows")
                if rc != 0:
                    return []
                found = []
                for line in windows.splitlines():
                    fields = line.split()
                    if len(fields) >= 2 and fields[1] == webapp_id and fields[0].isdigit():
                        found.append(fields[0])
                return found

            first_window = wait_for(lambda: app_window_ids(), timeout=45)
            check("webapp launch opens Chromium in app mode",
                  first_launch_rc == 0 and "Opened " in first_launch and first_window
                  and len(first_window) == 1, first_launch)

            focus_rc, focus = software_command(
                "gooarchy", "software", "webapp", "launch", "--focus", launch_id, url, env=web_env
            )
            after_focus = wait_for(lambda: (lambda ids: ids if len(ids) == 1 else None)(app_window_ids()), timeout=20)
            check("webapp focus presents the existing Scottland Chromium window",
                  focus_rc == 0 and "Focused the existing Chromium app window" in focus
                  and after_focus == first_window, focus)

            launch_present_before_remove = os.path.isfile(launch_path)
            remove_app_rc, remove_app = software_command(
                "gooarchy", "software", "webapp", "remove", launch_name, env=web_env
            )
            remains_after_remove = app_window_ids()
            check("webapp remove deletes its launcher and leaves the running window open",
                  remove_app_rc == 0 and launch_present_before_remove and not os.path.exists(launch_path)
                  and remains_after_remove == first_window, remove_app)

            picker_name = f"WI026 Picker {suffix}"
            picker_id = f"gooarchy-webapp-wi026-picker-{suffix}"
            picker_path = os.path.join(applications, f"{picker_id}.desktop")
            picker_install_rc, picker_install = software_command(
                "gooarchy", "software", "webapp", "install", picker_name, url, env=web_env
            )
            picker_present_before_remove = os.path.isfile(picker_path)
            picker_remove_rc, picker_remove = software_command(
                "gooarchy", "software", "webapp", "remove", input_text="1\n", env=web_env
            )
            check("webapp remove picker removes the selected Gooarchy launcher",
                  picker_install_rc == 0 and picker_present_before_remove
                  and picker_remove_rc == 0 and "Select a web app to remove:" in picker_remove
                  and not os.path.exists(picker_path), picker_remove)

            all_name = f"WI026 Remove All {suffix}"
            all_id = f"gooarchy-webapp-wi026-remove-all-{suffix}"
            all_path = os.path.join(applications, f"{all_id}.desktop")
            all_install_rc, all_install = software_command(
                "gooarchy", "software", "webapp", "install", all_name, url, env=web_env
            )
            all_present_before_remove = os.path.isfile(all_path)
            unmanaged_path = os.path.join(applications, "wi026-unmanaged.desktop")
            with open(unmanaged_path, "w") as unmanaged:
                unmanaged.write("[Desktop Entry]\nType=Application\nName=Unmanaged test entry\n")
            remove_all_rc, remove_all = software_command(
                "gooarchy", "software", "webapp", "remove-all", env=web_env
            )
            check("webapp remove-all removes Gooarchy launchers and preserves other launchers",
                  all_install_rc == 0 and all_present_before_remove and remove_all_rc == 0
                  and not os.path.exists(all_path) and os.path.isfile(unmanaged_path), remove_all)

    except Exception as error:
        check("Gooarchy software VM checks complete", False, f"{type(error).__name__}: {error}")
    finally:
        if aur_package_owned:
            aur_installed_rc, _ = run_rc("pacman", "-Q", "paru-bin")
            if aur_installed_rc == 0:
                cleanup_rc, cleanup = software_command(
                    "gooarchy", "software", "pkg", "drop", "paru-bin",
                    input_text="y\n", timeout=180,
                )
                cleanup_missing_rc, cleanup_missing = software_command(
                    "gooarchy", "software", "pkg", "missing", "paru-bin"
                )
                check("AUR smoke cleanup removes its temporary package",
                      cleanup_rc == 0 and cleanup_missing_rc == 0,
                      f"{cleanup[-500:]}\nmissing: {cleanup_missing}")
        if xterm_restore_required:
            xterm_installed_rc, _ = run_rc("pacman", "-Q", "xterm")
            if xterm_installed_rc != 0:
                restore_rc, restore = software_command(
                    "gooarchy", "software", "pkg", "add", "xterm",
                    input_text="y\n", timeout=180,
                )
                check("software smoke restores its preinstalled xterm package",
                      restore_rc == 0 and run_rc("pacman", "-Q", "xterm")[0] == 0,
                      restore[-500:])
        elif xterm_restore_required is False and run_rc("pacman", "-Q", "xterm")[0] == 0:
            cleanup_rc, cleanup = software_command(
                "gooarchy", "software", "pkg", "drop", "xterm",
                input_text="y\n", timeout=180,
            )
            check("software smoke removes its temporary xterm package",
                  cleanup_rc == 0 and run_rc("pacman", "-Q", "xterm")[0] != 0,
                  cleanup[-500:])
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=5)
        if webapp_id:
            def app_window_ids():
                rc, windows = run_rc("scottland-ctl", "windows")
                if rc != 0:
                    return []
                return [
                    fields[0] for line in windows.splitlines()
                    if len(fields := line.split()) >= 2
                    and fields[1] == webapp_id and fields[0].isdigit()
                ]

            try:
                for window in app_window_ids():
                    present_rc, _ = run_rc("scottland-ctl", "present", window)
                    if present_rc == 0:
                        press("KEY_LEFTALT", "KEY_F4")
                closed = wait_for(lambda: not app_window_ids(), timeout=15) is not None
            except Exception as error:
                closed = False
                log(f"temporary Chromium app cleanup failed: {type(error).__name__}: {error}")
            check("software smoke closes its temporary Chromium app window", closed,
                  "window closed" if closed else "temporary web-app window remains open")
        with open(os.path.join(OUT, "software-tool-results.json"), "w") as evidence:
            json.dump(software_command_results, evidence, indent=1)

def main():
    portal_info = run("pacman", "-Qi", "xdg-desktop-portal-wlr-gooarchy")
    check("the Gooarchy portal provider is installed from the signed repository",
          package_has_repository_signature(portal_info, "Gooarchy"),
          portal_info[:240])
    installed_packages_rc, installed_packages = run_rc("pacman", "-Qq")
    arch_portal_installed = "xdg-desktop-portal-wlr" in installed_packages.splitlines()
    check("Arch's portal package is absent after Gooarchy installs its provider",
          installed_packages_rc == 0 and not arch_portal_installed,
          f"pacman -Qq rc={installed_packages_rc}, exact package present={arch_portal_installed}")

    log("waiting for the Scottland session on tty1")
    env = wait_for(session_env, timeout=180, interval=2)
    if not check("a Scottland session is running (autologin on tty1 -> start-scottland)", env):
        return
    os.environ.update(env)
    save_session_log("wayfire-session1.log")
    state = wait_for(lambda: ipc("scottland/layout-state"), timeout=60)
    check("the Scottland plugin answers (scottland/layout-state)", state and "views" in state)
    plugins = ipc("wayfire/get-config-option", {"option": "core/plugins"}).get("value", "")
    check("config: Wayfire runs Scottland's config with the scottland plugin", "scottland" in plugins.split(), plugins)
    try:
        screen = ipc("window-rules/list-outputs")[0]["geometry"]
    except Exception:
        screen = {"x": 0, "y": 0, "width": 1920, "height": 1080}
    log(f"screen {screen}")

    # Renderer: the expected one for the VM's graphics, and Scottland's goo on it.
    wlog = open(WAYFIRE_LOG, errors="replace").read()
    renderer = next((l.split("GL renderer:", 1)[1].strip() for l in wlog.splitlines() if "GL renderer:" in l), "")
    expected = {"virgl": "virgl", "software": "llvmpipe"}.get(GPU, GPU)
    check(f"Wayfire renders with {expected} ({GPU} graphics)", expected in renderer, renderer)
    goo = [l.split(" - ", 1)[-1] for l in wlog.splitlines() if "scottland goo:" in l]
    check("Scottland's goo renderer starts on GL", any("OpenGL ES" in l for l in goo), " | ".join(goo))

    # Test-only: Wayfire's virtual input plugin, loaded into the running session (not into
    # Gooarchy's config).
    if "stipc" not in plugins.split():
        ipc("wayfire/set-config-options", {"core/plugins": plugins + " stipc"})
    check("virtual input (stipc) loaded for the test",
          wait_for(lambda: "error" not in ipc("stipc/move_cursor", {"x": 10, "y": 10}), timeout=15))
    prime_keyboard()

    wait_for(lambda: run("pgrep", "-x", "swaybg"), timeout=20)
    time.sleep(2)
    shot("01-desktop.png")
    wallpaper_region = uncovered_wallpaper_region(screen, (all_views() or []) + (views() or []))
    wallpaper = grab_ppm(*wallpaper_region) if wallpaper_region else b""
    check("the wallpaper is visible in an uncovered screen region",
          wallpaper_region is not None and looks_drawn(wallpaper), str(wallpaper_region))

    # A terminal: Super+Enter (Scottland's shipped binding, Ghostty).
    term, note = open_with(("KEY_LEFTMETA", "KEY_ENTER"), "ghostty", 20)
    check("Super+Enter opens a terminal (Ghostty)", term, term and f"{term.get('app_id')}{note}")
    time.sleep(2)
    shot("02-terminal.png")

    # An X11-only app (no native Wayland support) actually starts, through Xwayland. xterm is the
    # smallest one available from Arch's repos; test-only, not part of Gooarchy's package list.
    run("sudo", "pacman", "-S", "--noconfirm", "--needed", "xterm", timeout=120)
    subprocess.Popen(["xterm"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    xterm = wait_for(lambda: find("xterm"), timeout=20)
    check("Xwayland starts an X11-only app on the desktop (xterm)", xterm, xterm and xterm.get("app_id"))
    time.sleep(1)
    shot("02a-xterm-x11-app.png")
    if xterm:
        run("pkill", "-x", "xterm")

    # linux-firmware: installed for every machine (no vendor detection), so its files are actually
    # on disk for the kernel to load, not just recorded as an installed package.
    firmware_rc, _ = run_rc("pacman", "-Q", "linux-firmware")
    firmware_files = run("sh", "-c", "find /usr/lib/firmware -mindepth 1 -maxdepth 1 | head -1")
    check("linux-firmware is installed with its files on disk", firmware_rc == 0 and bool(firmware_files),
          f"pacman -Q rc={firmware_rc}, /usr/lib/firmware has files: {bool(firmware_files)}")

    # Strata: Super+Shift+F (flavorings).
    strata, note = open_with(("KEY_LEFTMETA", "KEY_LEFTSHIFT", "KEY_F"), "strata", 20)
    check("Super+Shift+F opens Strata", strata, strata and f"{strata.get('app_id')}{note}")
    time.sleep(2)
    shot("03-strata.png")

    # Chromium: Super+Shift+B (flavorings). Arch's Chromium opens a placeholder "Additional Terms
    # of Service" dialog (no app-id) on its first run; accept it with Enter as a user would.
    def chromium_or_terms():
        return find("chromium") or next((v for v in views() if "Terms of Service" in (v.get("title") or "")), None)
    press("KEY_LEFTMETA", "KEY_LEFTSHIFT", "KEY_B")
    first = wait_for(chromium_or_terms, timeout=30)
    note = ""
    if not first:
        press("KEY_LEFTMETA", "KEY_LEFTSHIFT", "KEY_B")
        first, note = wait_for(chromium_or_terms, timeout=30), " (needed a second press)"
    if first and "Terms of Service" in (first.get("title") or ""):
        time.sleep(2)
        shot("04a-chromium-first-run-terms.png")
        press("KEY_ENTER")
        note += "; accepted the first-run terms dialog"
    chromium = wait_for(lambda: find("chromium"), timeout=30)
    check("Super+Shift+B opens Chromium", chromium, chromium and f"{chromium.get('app_id')}: {chromium.get('title')}{note}")
    wait_for(lambda: "New Tab" in (find("chromium") or {}).get("title", ""), timeout=20)
    shot("04-chromium.png")
    prefs = f"{HOME}/.config/chromium/Default/Preferences"
    frame = wait_for(lambda: json.load(open(prefs)).get("browser", {}).get("custom_chrome_frame", "unset") is False
                     and "false", timeout=15)
    check("config: Chromium prefers the system title bar (browser.custom_chrome_frame = false)", frame)

    # Exercise the software commands installed by the Gooarchy package in this real session. The
    # web-app checks use a temporary XDG data directory and a loopback-only page, then remove their
    # launcher files and close their temporary Chromium app window.
    software_system_tool_checks()

    # The periphery: the window dragged away from the center scales down (that window, by id).
    if chromium:
        ipc("scottland/present", {"window": chromium["id"]})  # setup: Chromium centered, on top
        before = wait_for(lambda: (lambda v: v if v and v.get("zone") == "center" else None)(view(chromium["id"])),
                          timeout=10) or view(chromium["id"])
        super_drag(before, screen["x"] + screen["width"] * 0.82)
        after = wait_for(lambda: (lambda v: v if v and (v.get("applied_scale") or 1) < 0.95 else None)(
            view(chromium["id"])), timeout=10) or view(chromium["id"])
        check("the window dragged into the periphery scales down (Chromium, by id)",
              before and after and before.get("zone") == "center" and after.get("zone") != "center"
              and (after.get("applied_scale") or 1) < 0.95,
              f"{before.get('zone')} {round(before.get('applied_scale') or 0, 3)} -> "
              f"{after.get('zone')} {round(after.get('applied_scale') or 0, 3)}" if before and after else "")
        shot("05-periphery.png")

    # A rail: the window dragged to the screen's edge becomes a widget there (Strata, by id).
    strata = find("strata")
    if strata:
        ipc("scottland/present", {"window": strata["id"]})
        time.sleep(1)
        super_drag(view(strata["id"]), screen["x"] + screen["width"] - 4, screen["y"] + screen["height"] * 0.4, steps=40)
        widget = wait_for(lambda: (lambda v: v if v and v.get("widgetized") else None)(view(strata["id"])), timeout=15)
        card = wait_for(lambda: next((v for v in all_views() if v.get("title") == "Scottland widget: Strata"
                                      and v.get("mapped")), None), timeout=15)
        edge = None
        if card:
            g = card.get("geometry") or card.get("bbox") or {}
            edge = g.get("x", 0) + g.get("width", 0)
        on_rail = edge is not None and edge >= screen["x"] + screen["width"] * 0.9
        check("the window dragged to the edge becomes a widget card on the right rail (Strata, by id)",
              widget and widget.get("zone") == "widget" and on_rail,
              f"zone {widget and widget.get('zone')}, card right edge {edge} of {screen['width']}")
        time.sleep(2)
        shot("06-rail-widget.png")

    with open(os.path.join(OUT, "layout-state.json"), "w") as f:
        json.dump(ipc("scottland/layout-state"), f, indent=1)

    # Strata as org.freedesktop.FileManager1 ("Show in folder"), with Strata closed and running.
    pictures = run("xdg-user-dir", "PICTURES")
    target = next(iter(sorted(glob.glob(f"{pictures}/*") + glob.glob(f"{HOME}/*"))), HOME)
    run("pkill", "-x", "strata")
    wait_for(lambda: not find("strata"), timeout=10)
    rc, out = run_rc("gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
                     "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems",
                     f"['file://{target}']", "")
    shown = wait_for(lambda: find("strata"), timeout=20)
    check("FileManager1.ShowItems opens Strata when it isn't running", rc == 0 and shown, out or rc)
    rc, out = run_rc("gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
                     "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowFolders",
                     f"['file://{HOME}']", "")
    check("FileManager1.ShowFolders answers while Strata runs", rc == 0, out or rc)
    shot("07-filemanager1.png")

    # The portal's file chooser (xdg-desktop-portal-gtk): opens, and cancels.
    rc, out = run_rc("gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop", "--object-path",
                     "/org/freedesktop/portal/desktop", "--method", "org.freedesktop.portal.FileChooser.OpenFile",
                     "", "Gooarchy check", "{}")
    dialog = wait_for(lambda: next((v for v in all_views() if v.get("title") == "Gooarchy check" and v.get("mapped")),
                                   None), timeout=20)
    shot("08-file-chooser.png")
    if dialog:
        press("KEY_ESC")
    gone = dialog and wait_for(lambda: not any(v.get("title") == "Gooarchy check" for v in all_views()), timeout=10)
    check("the portal's file chooser opens a dialog and cancels", rc == 0 and dialog and gone, out[:120])

    # Configuration the session should carry.
    env_wayfire = open(f"/proc/{wayfire_pid()}/environ", "rb").read().split(b"\0")
    check("config: MOSH_TITLE_NOPREFIX=1 in the session", b"MOSH_TITLE_NOPREFIX=1" in env_wayfire)
    tmux = run("tmux", "-L", "gooarchy-check", "-f", "/etc/tmux.conf", "start-server", ";",
               "show-options", "-g", "set-titles", ";", "show-options", "-g", "set-titles-string")
    run("tmux", "-L", "gooarchy-check", "kill-server")
    check("config: tmux titles on, reading \"session on host\"", "set-titles on" in tmux and "#S on #h" in tmux,
          tmux.replace("\n", "; "))
    for option in ("input/tap_to_click", "input/tap_and_drag", "input/drag_lock"):
        value = ipc("wayfire/get-config-option", {"option": option}).get("value")
        check(f"config: touchpad {option} on", str(value).lower() in ("true", "1"), value)
    scheme = run("busctl", "--user", "call", "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                 "org.freedesktop.portal.Settings", "ReadOne", "ss", "org.freedesktop.appearance", "color-scheme")
    check("the settings portal reports the color scheme (2 = light)", scheme.endswith("2"), scheme)
    folder = run("xdg-mime", "query", "default", "inode/directory")
    check("config: folders open in Strata", "Strata" in folder, folder)
    claude = json.load(open(f"{HOME}/.claude.json")).get("preferredNotifChannel")
    check("config: Claude Code set to ring the terminal bell", claude == "terminal_bell", claude)
    codex = open(f"{HOME}/.codex/config.toml").read()
    check("config: Codex set to ring the terminal bell", 'notification_method = "bel"' in codex)
    check("config: private settings files stay private (0600)",
          all(oct(os.stat(p).st_mode & 0o777) == "0o600" for p in (f"{HOME}/.claude.json", f"{HOME}/.codex/config.toml")),
          {p: oct(os.stat(p).st_mode & 0o777) for p in (f"{HOME}/.claude.json", f"{HOME}/.codex/config.toml")})
    for scope, unit in (("--user", "pipewire"), ("--user", "wireplumber"), ("--user", "pipewire-pulse.socket"),
                        ("--system", "rtkit-daemon")):
        active = run("systemctl", scope, "is-active", unit)
        check(f"{unit} running", active == "active", active)
    rc, inspect = run_rc("wpctl", "inspect", "@DEFAULT_AUDIO_SINK@")
    sink = next((l.split("=", 1)[1].strip() for l in inspect.splitlines() if "node.name" in l), "")
    check("PipeWire has a default audio sink (QEMU's sound card; nothing was played)", sink_present(rc, inspect), sink)

    # Keyboard layout: Scottland ships "us"; Gooarchy takes the system's layout when it has one.
    layout = ipc("wayfire/get-config-option", {"option": "input/xkb_layout"}).get("value")
    check("config: keyboard layout is us when the system sets none", layout == "us", layout)
    run("sudo", "localectl", "set-x11-keymap", "de")
    build = "/usr/lib/scottland/libexec/scottland-build-config"
    run(build)  # what the next login (or Scottland's config watcher) does
    layout = wait_for(lambda: (lambda v: v if v == "de" else None)(
        ipc("wayfire/get-config-option", {"option": "input/xkb_layout"}).get("value")), timeout=15)
    check("the system's keyboard layout (localectl set-x11-keymap de) reaches the session", layout == "de", layout)
    run("sudo", "localectl", "set-x11-keymap", "us")
    run(build)
    settled_layout = wait_for(lambda: (lambda value: value if value == "us" else None)(
        ipc("wayfire/get-config-option", {"option": "input/xkb_layout"}).get("value")), timeout=15)
    observed_layout = settled_layout
    if settled_layout is None:
        try:
            observed_layout = ipc("wayfire/get-config-option", {"option": "input/xkb_layout"}).get("value")
        except Exception:
            observed_layout = "unavailable"

    # Keys Scottland's shipped config binds.
    rc1, before = run_rc("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
    press("KEY_VOLUMEUP")
    after = wait_for(lambda: (lambda t: t if volume_of(t[1]) != volume_of(before) else None)(
        run_rc("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")), timeout=5) or (1, "")
    check("the volume-up key raises the volume", rc1 == 0 and after[0] == 0 and volume_of(before) is not None
          and volume_of(after[1]) is not None and volume_of(after[1]) > volume_of(before), f"{before} -> {after[1]}")
    shots_before = set(os.listdir(pictures)) if os.path.isdir(pictures) else set()
    press("KEY_PRINT")
    new = wait_for(lambda: set(os.listdir(pictures)) - shots_before, timeout=10)
    check(f"Print saves a screenshot in the Pictures folder ({pictures})", new, sorted(new or []))
    # A moved (or localized) Pictures folder.
    dirs = f"{HOME}/.config/user-dirs.dirs"
    saved = open(dirs).read()
    with open(dirs, "w") as f:
        f.write(saved.replace('XDG_PICTURES_DIR="$HOME/Pictures"', 'XDG_PICTURES_DIR="$HOME/Bilder"'))
    press("KEY_PRINT")
    moved = wait_for(lambda: os.listdir(f"{HOME}/Bilder"), timeout=10)
    check("Print follows a moved Pictures folder (~/Bilder)", moved, moved)
    with open(dirs, "w") as f:
        f.write(saved)

    # Scottland Settings is a layer-shell overlay, not a window in Scottland's model. Only send
    # the chord after Wayfire confirms the rebuilt US layout, and capture its input context.
    binding = None
    if settled_layout == "us":
        binding = ipc("wayfire/get-config-option", {"option": "command/binding_scottland_settings"}).get("value")
    shortcut_sent, input_state = settings_shortcut_after_layout(settled_layout, binding, press_settings_shortcut)
    if not shortcut_sent:
        check("premise failure: the keyboard layout settles at us before the Settings shortcut",
              False, f"us was not observed within 15 seconds; current layout={observed_layout!r}; Super+comma was not sent")
        settings = None
    else:
        settings = wait_for(
            lambda: [v for v in all_views() if v.get("app-id") == "scottland-settings" and v.get("mapped")],
            timeout=30)
        check("Super+comma opens Scottland Settings", settings, input_state)
    if settings:
        time.sleep(2)
        shot("09-scottland-settings.png")
        run("pkill", "-f", "qs -n -p /usr/share/scottland/settings")

    # A terminal bell in a window you're not using becomes Scottland attention (what coding agents
    # ring when they need you). The bell rings when the check says so, once the window is unfocused.
    fifo = "/tmp/gooarchy-check/bell"
    if os.path.exists(fifo):
        os.unlink(fifo)
    os.mkfifo(fifo)
    subprocess.Popen(["ghostty", "--gtk-single-instance=false", "--title=bell-check", "-e", "sh", "-c",
                      f"while read x < {fifo}; do printf '\\a'; done"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    bell = wait_for(lambda: next((v for v in views() if "bell-check" in (v.get("title") or "")), None), timeout=60)
    other = find("chromium")
    steps, rings, lit = [], 0, None
    if bell and other:
        steps.append("window up")
        ipc("scottland/present", {"window": other["id"]})
        unfocused = wait_for(lambda: not (view(bell["id"]) or {}).get("focused"), timeout=10)
        steps.append("unfocused" if unfocused else "still focused")
        for rings in (1, 2):
            with open(fifo, "w") as f:
                f.write("ring\n")
            lit = wait_for(lambda: (lambda v: v if v and v.get("attention") else None)(view(bell["id"])), timeout=15)
            if lit:
                break
        v = view(bell["id"]) or {}
        steps.append(f"title {v.get('title')!r}")
    else:
        steps.append("bell window up" if bell else "bell window never appeared")
    check("a bell in an unfocused terminal lights it up (Scottland attention)", lit,
          "; ".join(steps) + (f"; lit after {rings} ring(s)" if lit else ""))
    shot("10-bell-attention.png")

    # Scottland tries GeoClue, saved coordinates, then an opted-in IP lookup. Set the
    # no-location case explicitly instead of assuming this networked guest cannot reach IP lookup.
    solar = f"{HOME}/.config/scottland/solar.ini"
    os.makedirs(os.path.dirname(solar), exist_ok=True)
    with open(solar, "w") as f:
        f.write("[solar]\nenabled = true\nallow_ip = false\nlocation_set = false\n")
    package_rc, installed_packages = run_rc("pacman", "-Qq")
    bus_rc, bus_names = run_rc("busctl", "--system", "list", "--no-pager")
    geo_package = "geoclue" in installed_packages.splitlines()
    geo_service = "org.freedesktop.GeoClue2" in bus_names
    solar_config = configparser.ConfigParser()
    solar_config.read(solar)
    solar_section = solar_config["solar"]
    no_location = sunlight_no_location_premise(
        geo_package or geo_service,
        solar_section.getboolean("allow_ip", fallback=True),
        solar_section.getboolean("location_set", fallback=False),
    )
    check("the no-location premise is established: GeoClue absent, IP lookup disabled, no saved coordinates",
          package_rc == 0 and bus_rc == 0 and no_location,
          f"GeoClue package={geo_package}, D-Bus service={geo_service}, "
          f"allow_ip={solar_section.getboolean('allow_ip', fallback=True)}, "
          f"location_set={solar_section.getboolean('location_set', fallback=False)}")
    light_rc, _ = run_rc("gooarchy-theme", "light")
    light_ready = wait_for(lambda: color_scheme() == "prefer-light", timeout=10)
    selected_mode = color_scheme()
    check("the no-location fallback starts from the selected light mode", light_rc == 0 and light_ready,
          selected_mode)
    no_location_result = run("/usr/lib/scottland/libexec/scottland-solar-theme", "once", timeout=30)
    observe("Sunlight no-location fallback result", no_location_result)
    fallback_mode = color_scheme()
    check("Sunlight reports its Settings fallback and leaves the selected mode unchanged",
          sunlight_no_location_fallback(no_location, no_location_result, selected_mode, fallback_mode),
          f"selected={selected_mode}, current={fallback_mode}, output={no_location_result}")

    # Contrast no location with saved coordinates; network lookup remains disabled.
    with open(solar, "w") as f:
        f.write(f"[solar]\nenabled = true\nallow_ip = false\nlocation_set = true\nlatitude = 0\n"
                f"longitude = {night_longitude():.2f}\n")
    solar_config.read(solar)
    solar_section = solar_config["solar"]
    has_saved_location = solar_section.getboolean("location_set", fallback=False)
    check("the location-present premise uses saved coordinates with IP lookup disabled",
          has_saved_location and not solar_section.getboolean("allow_ip", fallback=True),
          f"allow_ip={solar_section.getboolean('allow_ip', fallback=True)}, location_set={has_saved_location}")
    # The schedule re-reads its location when settings change; allow its next pass.
    dark = wait_for(lambda: color_scheme() == "prefer-dark", timeout=120)
    check("with saved coordinates where it's night, Sunlight switches to dark", dark, color_scheme())
    shot("11-sunlight-dark.png")
    warning = subprocess.run(["gooarchy-theme", "light"], capture_output=True, text=True).stderr
    check("gooarchy-theme warns that Sunlight is on", "Sunlight" in warning, warning.strip()[:100])
    back = wait_for(lambda: color_scheme() == "prefer-dark", timeout=30)
    check("Sunlight overrides a manual light choice at night (documented)", back, color_scheme())
    with open(solar, "w") as f:
        f.write("[solar]\nenabled = false\n")
    run("gooarchy-theme", "light")
    stays = not wait_for(lambda: color_scheme() == "prefer-dark", timeout=25)
    check("with Sunlight off, a manual light choice stays", stays and color_scheme() == "prefer-light", color_scheme())
    os.unlink(solar)

    # Paired calibration runs after application windows are open, so sample a small exposed margin
    # instead of requiring another 240x240 region that may no longer exist.
    calibration_region = uncovered_wallpaper_region(
        screen, (all_views() or []) + (views() or []), sample_size=32, step=32)
    calibration_wallpaper = grab_ppm(*calibration_region) if calibration_region else b""
    check("calibration positive control sees wallpaper in an uncovered region",
          calibration_region is not None and looks_drawn(calibration_wallpaper), str(calibration_region))
    run("pkill", "-f", "gooarchy-wallpaper")
    run("pkill", "-x", "swaybg")
    time.sleep(2)
    blank = grab_ppm(*calibration_region) if calibration_region else b""
    check("calibration negative control rejects a desktop whose wallpaper is gone",
          calibration_region is not None and not looks_drawn(blank), str(calibration_region))

    # The `gooarchy` front command (system-tools/). The gooarchy package ships its Rust tools in
    # /usr/lib/gooarchy/tools/base; its install hook runs `gooarchy-source adopt`, which builds the
    # adopted copy under /var/lib/gooarchy/builds/<commit>/bin and puts /usr/bin/gooarchy on PATH.
    # `gooarchy <tool>` runs gooarchy-<tool> from that directory with its arguments and exit
    # status; alone it lists the tools there. gooarchy-theme is a separate command from
    # gooarchy-flavorings, not one of these tools; `gooarchy look` is the theme tool.
    base = "/usr/lib/gooarchy/tools/base"
    owner = run("pacman", "-Qqo", f"{base}/gooarchy")
    resolved = run("readlink", "-f", "/usr/bin/gooarchy")
    commit = run("cat", "/usr/share/gooarchy/source/base.commit")
    adopted = f"/var/lib/gooarchy/builds/{commit}/bin/gooarchy"
    check("the gooarchy command is the gooarchy package's tool, adopted for the installed commit",
          owner == "gooarchy" and bool(commit) and resolved == adopted and os.access(resolved, os.X_OK),
          f"{base}/gooarchy owned by {owner}; /usr/bin/gooarchy -> {resolved}; base.commit {commit}")
    packaged = sorted(name[len("gooarchy-"):] for name in (os.listdir(base) if os.path.isdir(base) else [])
                      if name.startswith("gooarchy-"))
    rc, listing = run_rc("gooarchy")
    listed = sorted(line[2:] for line in listing.split("Tools:\n", 1)[-1].split("\n\n", 1)[0].splitlines()
                    if line.startswith("  ") and "Tools:\n" in listing)
    check("gooarchy lists the installed tools", rc == 0 and bool(packaged) and listed == packaged
          and "look" in listed, f"listed {listed}; packaged {packaged}")
    def invoke(*command):
        # A missing or unrunnable command is a failed check here, not the end of the guest checks.
        try:
            r = subprocess.run(command, capture_output=True, text=True, timeout=20)
            return r.returncode, r.stdout, r.stderr
        except (OSError, subprocess.SubprocessError) as error:
            return None, "", f"({error})"

    look = f"{os.path.dirname(resolved)}/gooarchy-look"
    direct = invoke(look, "no-such-choice")
    routed = invoke("gooarchy", "look", "no-such-choice")
    check("gooarchy look runs gooarchy-look with its arguments and exit status",
          direct[0] is not None and routed == direct and direct[0] != 0,
          f"{routed[0]} {routed[2].strip()[:100]}; direct {look}: {direct[0]}")
    unknown = invoke("gooarchy", "loo")
    check("an unknown gooarchy tool exits 127 and suggests the one meant",
          unknown[0] == 127 and "Did you mean: gooarchy look ?" in unknown[2],
          f"{unknown[0]} {unknown[2].strip()[:120]}")
    check("Omarchy's MIT notice ships with the system tools",
          "David Heinemeier Hansson" in run("cat", "/usr/share/licenses/gooarchy/LICENSE-omarchy"))

    # What isn't there (DEFICIT.md), recorded from the running system.
    observe("desktop notifications", run("gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                                         "--object-path", "/org/freedesktop/Notifications", "--method",
                                         "org.freedesktop.Notifications.GetServerInformation"))
    bus = run("busctl", "--user", "list")
    observe("status tray (StatusNotifierWatcher)", "present" if "StatusNotifierWatcher" in bus else "absent")
    observe("secret service (keyring)", "present" if "org.freedesktop.secrets" in bus else "absent")
    observe("polkit authentication agent", "present" if run("pgrep", "-f", "polkit.*agent") else "absent")
    observe("lock screen client", run("sh", "-c", "command -v swaylock hyprlock gtklock waylock || echo none"))
    observe("idle settings (Wayfire idle plugin)", {o: ipc("wayfire/get-config-option", {"option": f"idle/{o}"}).get("value")
                                                   for o in ("screensaver_timeout", "dpms_timeout")})
    observe("portal interfaces", sorted(set(
        w for w in run("busctl", "--user", "introspect", "org.freedesktop.portal.Desktop",
                       "/org/freedesktop/portal/desktop").split() if w.startswith("org.freedesktop.portal."))))
    observe("network stack", run("sh", "-c", "for s in NetworkManager iwd systemd-networkd; do "
                                              "printf '%s=%s ' $s $(systemctl is-enabled $s 2>/dev/null || echo absent); done"))
    observe("packages not installed", [p for p in ("bluez", "upower", "power-profiles-daemon", "cups", "networkmanager",
                                                   "iwd", "xdg-desktop-portal-wlr", "xorg-xwayland", "linux-firmware",
                                                   "gnome-keyring", "zram-generator", "noto-fonts-cjk")
                                       if subprocess.run(["pacman", "-Q", p], capture_output=True).returncode])
    observe("launcher, bar, notification daemon processes",
            run("sh", "-c", "pgrep -a -x 'waybar|wofi|fuzzel|rofi|mako|dunst|swaync|walker' || echo none"))
    observe("swap and OOM policy", run("sh", "-c", "swapon --show --noheadings; systemctl is-enabled systemd-oomd 2>&1"))
    observe("Wayfire errors in its log", sorted(set(
        l.split(" - ", 1)[-1].strip() for l in open(WAYFIRE_LOG, errors="replace") if l.startswith("EE"))))

    # Last, because they end sessions. Logging out (Super+Shift+Escape) ends the session and
    # autologin starts a new one, twice; the old login must actually close (no session left
    # "closing", no Scottland watchers left over). Then a crashed compositor must leave a shell on
    # tty1 in that same login, with the session's units stopped and no restart loop.
    for cycle in (1, 2):
        old_pid = wayfire_pid()
        old_sid = session_of(old_pid)
        save_session_log(f"wayfire-before-logout-{cycle}.log")
        try:
            press("KEY_LEFTMETA", "KEY_LEFTSHIFT", "KEY_ESC")
        except OSError:
            pass  # Wayfire quit before the keys were released: the logout worked
        new_pid = wait_for(lambda: (lambda p: p if p and p != old_pid else None)(wayfire_pid()), timeout=30)
        note = ""
        if not new_pid and wayfire_pid() == old_pid:
            try:
                press("KEY_LEFTMETA", "KEY_LEFTSHIFT", "KEY_ESC")
            except OSError:
                pass
            new_pid = wait_for(lambda: (lambda p: p if p and p != old_pid else None)(wayfire_pid()), timeout=60)
            note = " (needed a second press)"
        check(f"logout {cycle}: Super+Shift+Escape ends the session and autologin starts a new one",
              new_pid, f"wayfire {old_pid} -> {new_pid}{note}")
        closed = wait_for(lambda: session_gone(old_sid), timeout=30)
        entered = new_pid and enter_session()
        # The new session starts its own watchers; exactly one set must be running.
        watchers = wait_for(lambda: (lambda w: w if w == [1, 1] else None)(
            [len(helpers("libexec/scottland-color-scheme")), len(helpers("libexec/scottland-solar-theme"))]),
            timeout=60) or [len(helpers("libexec/scottland-color-scheme")), len(helpers("libexec/scottland-solar-theme"))]
        check(f"logout {cycle}: the old login closes (no session left closing, one set of watchers)",
              closed and watchers == [1, 1],
              f"session {old_sid}: {'gone' if closed else session_state(old_sid)}; "
              f"color-scheme and solar watchers running: {watchers}; new session entered: {bool(entered)}")
    pid = wayfire_pid()
    sid = session_of(pid)
    save_session_log("wayfire-before-crash.log")
    time.sleep(3)
    os.kill(int(pid), signal.SIGSEGV)
    gone = wait_for(lambda: not wayfire_pid(), timeout=20)
    time.sleep(15)
    restarted = wayfire_pid()
    target = run("systemctl", "--user", "is-active", "scottland-session.target")
    leftovers = helpers("/usr/lib/scottland/", session=sid)
    check("a crashed session leaves a shell on tty1 in the same login (no restart loop)",
          gone and not restarted and session_state(sid) == "active" and target != "active" and not leftovers,
          f"session {sid}: {session_state(sid)}; restarted wayfire: {restarted or 'none'}; "
          f"scottland-session.target {target}; helpers left: {leftovers or 'none'}")


def install_observation(phase):
    """Verify X11 and firmware setup at one installer boundary, without running the full suite."""
    if phase not in {"fresh-install", "ordinary-rerun"}:
        check("the install observation phase is recognized", False, phase)
        return

    log(f"observing Xwayland and stock firmware after {phase}")
    env = wait_for(session_env, timeout=180, interval=2)
    if not check(f"{phase}: a Scottland session is available", bool(env)):
        return
    os.environ.update(env)

    firmware_rc, firmware_installed = run_rc("pacman", "-Q", "linux-firmware")
    firmware_package_count = sum(
        1 for line in firmware_installed.splitlines()
        if line.split() and line.split()[0] == "linux-firmware"
    )
    installed_version = firmware_installed.split()[1] if firmware_package_count == 1 else ""
    repo_rc, firmware_repo = run_rc("pacman", "-Si", "linux-firmware")
    repo_fields = {
        line.partition(":")[0].strip(): line.partition(":")[2].strip()
        for line in firmware_repo.splitlines() if ":" in line
    }
    repo_version = repo_fields.get("Version", "")
    repo_name = repo_fields.get("Repository", "")
    check(f"{phase}: exactly one stock linux-firmware package matches Arch repo metadata",
          firmware_rc == 0 and firmware_package_count == 1 and repo_rc == 0 and
          bool(repo_name) and installed_version == repo_version,
          f"installed_package_count={firmware_package_count}; installed_version={installed_version or 'missing'}; "
          f"repository={repo_name or 'missing'}; repository_version={repo_version or 'missing'}")

    firmware_files_output = run(
        "sh", "-c", "find /usr/lib/firmware -type f -print 2>/dev/null | wc -l"
    )
    try:
        firmware_file_count = int(firmware_files_output)
    except ValueError:
        firmware_file_count = -1
    check(f"{phase}: linux-firmware files are present on disk", firmware_file_count > 0,
          f"regular_firmware_files={firmware_file_count}")

    xterm_rc, xterm_installed = run_rc("pacman", "-Q", "xterm")
    if xterm_rc != 0:
        try:
            installed = subprocess.run(
                ["sudo", "pacman", "-S", "--noconfirm", "--needed", "xterm"],
                capture_output=True, text=True, timeout=180,
            )
            check(f"{phase}: test-only xterm dependency installs from Arch repositories",
                  installed.returncode == 0,
                  f"exit={installed.returncode}; {(installed.stdout + installed.stderr).strip()[-500:]}")
        except Exception as error:
            check(f"{phase}: test-only xterm dependency installs from Arch repositories", False,
                  f"{type(error).__name__}: {error}")
        xterm_rc, xterm_installed = run_rc("pacman", "-Q", "xterm")
    xterm_package_count = sum(
        1 for line in xterm_installed.splitlines()
        if line.split() and line.split()[0] == "xterm"
    )
    check(f"{phase}: exactly one xterm test package is installed",
          xterm_rc == 0 and xterm_package_count == 1,
          f"installed_package_count={xterm_package_count}; package_record={xterm_installed or 'missing'}")

    def xterm_windows():
        try:
            return [v for v in views() if "xterm" in (v.get("app_id") or "").lower()]
        except Exception:
            return []

    before_count = len(xterm_windows())
    check(f"{phase}: xterm starts with zero stale mapped windows", before_count == 0,
          f"mapped_xterm_windows_before_launch={before_count}")
    process = None
    try:
        process = subprocess.Popen(["xterm"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_for(lambda: len(xterm_windows()) or None, timeout=20)
        mapped_count = len(xterm_windows())
        check(f"{phase}: Xwayland maps exactly one xterm window", mapped_count == 1,
              f"mapped_xterm_windows={mapped_count}; app_ids=" + ",".join(
                  v.get("app_id") or "" for v in xterm_windows()
              ))
    except Exception as error:
        check(f"{phase}: Xwayland maps exactly one xterm window", False,
              f"{type(error).__name__}: {error}")
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        no_windows = wait_for(lambda: 0 if not xterm_windows() else None, timeout=10)
        remaining_count = 0 if no_windows is not None else len(xterm_windows())
        check(f"{phase}: the test xterm window is cleaned up", remaining_count == 0,
              f"mapped_xterm_windows_after_cleanup={remaining_count}")


def finish():
    if "--install-observation" not in sys.argv:
        if screenshots_failed:
            check("screenshots are taken", False, screenshots_failed)
        else:
            check("screenshots are taken", True, len(glob.glob(os.path.join(OUT, "*.png"))))
    with open(os.path.join(OUT, "results.json"), "w") as f:
        json.dump({"failures": failures, "results": results, "observations": observations}, f, indent=1)
    log(f"{len(results) - failures}/{len(results)} checks passed")
    return 1 if failures else 0


def on_deadline(signum, frame):
    raise Deadline(f"the whole check took longer than {RUN_DEADLINE}s")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    signal.signal(signal.SIGALRM, on_deadline)
    signal.alarm(RUN_DEADLINE)
    try:
        if "--install-observation" in sys.argv:
            phase_index = sys.argv.index("--install-observation") + 1
            phase = sys.argv[phase_index] if phase_index < len(sys.argv) else ""
            install_observation(phase)
        else:
            main()
    except BaseException as error:  # a broken session must still leave results behind
        check("the check ran to the end", False, f"{type(error).__name__}: {error}")
    finally:
        signal.alarm(0)
        code = finish()
    sys.exit(code)

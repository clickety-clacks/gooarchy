#!/usr/bin/env python3
"""Record numeric observations for Scottland's standalone headless software fixture."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

POLL_SECONDS = 0.01
STABLE_NS = 80_000_000
MS = 1_000_000
WIDTH = 1600
HEIGHT = 1000


def wayfire():
    # headless.sh clears the invoking desktop's environment before calling this stand-in.
    env = {
        **os.environ,
        "WLR_RENDERER": "pixman",
        "GSK_RENDERER": "cairo",
    }
    stamp = Path(env["SCOTTLAND_TEST_STATE"]) / "wayfire-exec-ns"
    stamp.write_text(str(time.monotonic_ns()), encoding="utf-8")
    os.execve("/usr/bin/wayfire", sys.argv[1:], env)


def receive(peer, size):
    reply = bytearray()
    while len(reply) < size:
        chunk = peer.recv(size - len(reply))
        if not chunk:
            raise ConnectionError("Wayfire disconnected")
        reply.extend(chunk)
    return reply


def request(peer, method, data=None):
    payload = json.dumps({"method": method, "data": data or {}}).encode()
    peer.sendall(struct.pack("<I", len(payload)) + payload)
    size, = struct.unpack("<I", receive(peer, 4))
    return json.loads(receive(peer, size))


def wait_until(predicate, description, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"timed out waiting for {description}")


def memory(pid):
    fields = {}
    for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition(":")
        if name in ("VmRSS", "VmHWM"):
            fields[name] = int(value.split()[0]) * 1024
    return fields["VmRSS"], fields["VmHWM"]


class Observations:
    def __init__(self, run, trial):
        self.run = run
        self.trial = trial
        self.state = run / "session" / "state"

    def record(self, journey, event, **fields):
        entry = {"trial": self.trial, "journey": journey, "event": event, **fields}
        with (self.run / "events").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, allow_nan=False) + "\n")

    def sample(self, journey, metric, unit, value):
        with (self.run / "samples").open("a", encoding="utf-8") as stream:
            stream.write(f"{journey}\t{metric}\t{unit}\t{value}\n")

    def elapsed(self, journey, metric, start, end):
        self.sample(journey, metric, "ms", round((end - start) / MS, 6))

    def rss(self, journey, pid):
        current, high_water = memory(pid)
        self.record(journey, "compositor_memory", monotonic_ns=time.monotonic_ns(),
                    rss_bytes=current, high_water_rss_bytes=high_water)
        self.sample(journey, "compositor_rss", "bytes", current)
        self.sample(journey, "compositor_high_water_rss", "bytes", high_water)

    def buffer_commits(self):
        data = (self.state / "buffer-commits").read_bytes()
        return [stamp for stamp, in struct.iter_unpack("=Q", data[:len(data) // 8 * 8])]

    def pacing(self, journey, start, end):
        stamps = [stamp for stamp in self.buffer_commits() if start <= stamp <= end]
        self.record(journey, "output_buffer_commits", start_monotonic_ns=start,
                    end_monotonic_ns=end, commit_monotonic_ns=stamps)
        self.sample(journey, "buffer_commits", "count", len(stamps))
        for earlier, later in zip(stamps, stamps[1:]):
            self.elapsed(journey, "buffer_commit_interval", earlier, later)


def cold_readiness(observations):
    # The outer namespace sees the backing directory of headless.sh's runtime bind.
    # A short descriptor-relative socket name also works in a deep checkout.
    runtime = observations.run / "session" / "runtime"

    def probe():
        for path in runtime.glob("wayfire-*.socket"):
            directory = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with socket.socket(socket.AF_UNIX) as peer:
                    peer.settimeout(0.15)
                    peer.connect(f"/proc/self/fd/{directory}/{path.name}")
                    if "active" in request(peer, "scottland/hints"):
                        ready = time.monotonic_ns()
                        pid, _, _ = struct.unpack("3i", peer.getsockopt(
                            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
                        return ready, pid
            except (ConnectionError, FileNotFoundError, TimeoutError):
                pass
            finally:
                os.close(directory)

    ready, pid = wait_until(probe, "Scottland IPC readiness", timeout=12)
    launched = int((observations.state / "wayfire-exec-ns").read_text(encoding="utf-8"))
    journey = "cold_process_launch"
    observations.record(journey, "ipc_ready", exec_monotonic_ns=launched,
                        ready_monotonic_ns=ready)
    observations.elapsed(journey, "exec_to_scottland_ipc", launched, ready)
    observations.rss(journey, pid)


class Desktop:
    def __init__(self, peer, source):
        self.peer = peer
        self.source = source
        self.clients = []

    def ipc(self, method, data=None):
        reply = request(self.peer, method, data)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']}")
        return reply

    def key(self, key, down):
        self.ipc("stipc/feed_key", {"key": "KEY_" + key, "state": down})

    def hints(self):
        return self.ipc("scottland/hints")

    def views(self):
        return self.ipc("window-rules/list-views")

    def layout(self, ids):
        return {view["id"]: view for view in self.ipc("scottland/layout-state")["views"]
                if view["id"] in ids}

    def launch(self, name, width, height):
        # Request the scenario's dimensions at map time so a delayed initial configure
        # cannot replace the intended size immediately before a measurement.
        self.clients.append(subprocess.Popen(
            [sys.executable, self.source / "tests/sized-window-app.py",
             name, str(width), str(height)], stdout=subprocess.DEVNULL))
        return wait_until(lambda: next((v["id"] for v in self.views() if v["title"] == name
                                       and v["geometry"]["width"] == width
                                       and v["geometry"]["height"] == height), None),
                          "fixture window mapping at requested size")

    def place(self, identifier, x, y, width, height):
        geometry = {"x": x, "y": y, "width": width, "height": height}

        def configured():
            self.ipc("window-rules/configure-view", {"id": identifier, "geometry": geometry})
            return next(v["geometry"] for v in self.views() if v["id"] == identifier) == geometry

        wait_until(configured, "fixture window configure")

    def focus(self, identifier):
        def focused():
            self.ipc("window-rules/focus-view", {"id": identifier})
            info = self.ipc("window-rules/get-focused-view").get("info") or {}
            return info.get("id") == identifier

        wait_until(focused, "fixture focus")

    def close(self):
        for process in self.clients:
            process.terminate()
        for process in self.clients:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.clients.clear()


def signature(layout, ids):
    return tuple((round(layout[i]["applied_scale"], 4),
                  *(round(layout[i]["frame"][coordinate], 2) for coordinate in
                    ("x", "y", "width", "height"))) for i in ids)


def settle(desktop, ids, previous, complete, description):
    first_change = last_change = None

    def settled():
        nonlocal first_change, last_change, previous
        state = desktop.layout(ids)
        if len(state) != len(ids):
            return
        current = signature(state, ids)
        now = time.monotonic_ns()
        if current != previous:
            first_change = first_change or now
            last_change = now
            previous = current
        done = complete(state)
        if done and last_change and now - last_change >= STABLE_NS:
            return first_change, last_change, now, current

    return wait_until(settled, description)


def enter_window_mode(desktop):
    start = time.monotonic_ns()
    desktop.key("LEFTALT", True)
    hints = wait_until(lambda: (state if (state := desktop.hints())["active"]
                                and any(hint["visible"] for hint in state["hints"]) else None), "Window mode hints")
    return start, time.monotonic_ns(), hints


def leave_window_mode(desktop):
    desktop.key("LEFTALT", False)
    wait_until(lambda: not desktop.hints()["active"], "Window mode exit")


def pair_scale(desktop, observations, pid, ids, hints):
    journey = "window_mode_pair_scale"
    before = signature(desktop.layout(ids), ids)
    widths = {v["id"]: v["geometry"]["width"] for v in desktop.views() if v["id"] in ids}
    if sum(widths.values()) <= WIDTH:
        raise RuntimeError("Pair fixture must span more than the output width to exercise scaling")
    target = WIDTH / sum(widths.values())
    hint = next(h["hint"] for h in hints["hints"] if h["window"] == ids[1])
    for letter in hint[:-1]:
        desktop.key(letter.upper(), True)
        desktop.key(letter.upper(), False)
    key = hint[-1].upper()
    desktop.focus(ids[0])

    start = time.monotonic_ns()
    desktop.key(key, True)
    try:
        first, last, confirmed, after = settle(
            desktop, ids, before,
            lambda state: all(abs(state[i]["applied_scale"] - target) < 0.02 for i in ids),
            "held hint pair at shared fit scale")
    except RuntimeError:
        observations.record(journey, "pair_incomplete", input_monotonic_ns=start,
                            expected_scale=target, before=before,
                            observed=signature(desktop.layout(ids), ids))
        raise
    finally:
        desktop.key(key, False)

    observations.record(journey, "scaled_pair", input_monotonic_ns=start,
                        first_change_monotonic_ns=first, last_change_monotonic_ns=last,
                        stable_confirmed_monotonic_ns=confirmed, expected_scale=target,
                        before=before, after=after)
    observations.elapsed(journey, "hint_down_to_scale_settled", start, last)
    observations.pacing(journey, first, confirmed)
    observations.rss(journey, pid)


def gather(desktop, observations, pid, ids):
    journey = "window_mode_gather"
    before = signature(desktop.layout(ids), ids)
    solves = desktop.ipc("scottland/spread-state")["solves"]
    solver_done = None
    moves = {}

    def complete(state):
        nonlocal solver_done, moves
        if solver_done is None:
            spread = desktop.ipc("scottland/spread-state")
            if (spread["solves"] <= solves or spread["running"]
                    or spread["last"].get("purpose") != "gather"):
                return False
            solver_done = time.monotonic_ns()
            moves = {move["id"]: move for move in spread["last"]["moves"]}
            if set(moves) != set(ids[:2]):
                raise RuntimeError("Gather did not plan moves for both periphery windows")
            observations.record(journey, "gather_solved", monotonic_ns=solver_done,
                                move_count=len(moves), solver_work=spread["last"]["work"])
        for identifier, move in moves.items():
            view = state[identifier]
            frame = view["frame"]
            if (abs(view["applied_scale"] - move["scale"]) >= 0.02
                    or abs(frame["x"] + frame["width"] / 2 - move["x"]) >= 2
                    or abs(frame["y"] + frame["height"] / 2 - move["y"]) >= 2):
                return False
        return True

    start = time.monotonic_ns()
    desktop.key("BACKSLASH", True)
    desktop.key("BACKSLASH", False)
    first, last, confirmed, after = settle(desktop, ids, before, complete, "Gather layout")
    observations.record(journey, "gather_settled", input_monotonic_ns=start,
                        solver_observed_monotonic_ns=solver_done, first_change_monotonic_ns=first,
                        last_change_monotonic_ns=last, stable_confirmed_monotonic_ns=confirmed,
                        before=before, after=after)
    # Metric names keep Gather's earlier key so reports stay comparable with older baselines.
    observations.elapsed(journey, "space_down_to_solver_completed", start, solver_done)
    observations.elapsed(journey, "space_down_to_layout_settled", start, last)
    observations.pacing(journey, start, confirmed)
    observations.rss(journey, pid)


def interact(observations, source):
    pid = int((observations.run / "session" / "compositor.pid").read_text(encoding="utf-8"))
    launched = int((observations.state / "wayfire-exec-ns").read_text(encoding="utf-8"))
    first_commit = wait_until(lambda: observations.buffer_commits(), "headless buffer commits")[0]
    journey = "cold_process_launch"
    observations.record(journey, "first_buffer_commit", exec_monotonic_ns=launched,
                        commit_monotonic_ns=first_commit)
    observations.elapsed(journey, "exec_to_first_buffer_commit", launched, first_commit)

    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(2)
        peer.connect(os.environ["WAYFIRE_SOCKET"])
        desktop = Desktop(peer, source)
        try:
            desktop.ipc("wayfire/set-config-options", {
                "output:HEADLESS-1/mode": f"{WIDTH}x{HEIGHT}@60000",
                "scottland/sounds": False,
                "scottland/alt_hold_delay": 300,
                "scottland/window_hold_delay": 500,
                "scottland/window_avoidance_always": False,
                "scottland/center_width": 30.0,
            })
            wait_until(lambda: any(o["geometry"]["width"] == WIDTH and
                                   o["geometry"]["height"] == HEIGHT
                                   for o in desktop.ipc("window-rules/list-outputs")), "fixture output mode")
            a = desktop.launch("PerfA", 1000, 600)
            b = desktop.launch("PerfB", 900, 520)
            desktop.place(b, 650, 270, 900, 520)
            desktop.place(a, 100, 100, 1000, 600)
            desktop.focus(a)
            pair = (a, b)
            start, ready, hints = enter_window_mode(desktop)
            journey = "window_mode_entry"
            observations.record(journey, "hints_active", input_monotonic_ns=start,
                                hints_monotonic_ns=ready, hint_count=len(hints["hints"]))
            observations.elapsed(journey, "alt_down_to_hints", start, ready)
            observations.rss(journey, pid)
            pair_scale(desktop, observations, pid, pair, hints)
            leave_window_mode(desktop)

            desktop.close()
            wait_until(lambda: not any(v["id"] in pair for v in desktop.views()),
                       "pair fixture window teardown")
            a = desktop.launch("PerfGatherA", 300, 200)
            b = desktop.launch("PerfGatherB", 300, 200)
            c = desktop.launch("PerfGatherC", 300, 200)
            desktop.place(a, 74, 360, 300, 200)
            desktop.place(b, 1226, 360, 300, 200)
            desktop.place(c, 650, 360, 300, 200)
            desktop.focus(a)
            enter_window_mode(desktop)
            gather(desktop, observations, pid, (a, b, c))
            leave_window_mode(desktop)
        finally:
            desktop.close()


def main():
    mode = sys.argv[1]
    if mode == "wayfire":
        wayfire()
    observations = Observations(Path(sys.argv[2]), int(sys.argv[3]))
    if mode == "ready":
        observations.record("fixture", "configuration", display="headless",
                            renderer="pixman", cold_output_mode="shipped default",
                            interaction_width=WIDTH, interaction_height=HEIGHT,
                            interaction_refresh_hz=60, pair_windows=2, gather_windows=3,
                            alt_hold_ms=300, hint_hold_ms=500,
                            poll_ms=POLL_SECONDS * 1000, stability_confirmation_ms=STABLE_NS / MS,
                            frame_measurement="successful wlroots output buffer commits",
                            interval_availability="requires two commits within the input phase")
        cold_readiness(observations)
    elif mode == "interact":
        interact(observations, Path(sys.argv[4]))


if __name__ == "__main__":
    main()

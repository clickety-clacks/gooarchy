#!/usr/bin/env python3
"""Check VM transport deadlines and first-run evidence decisions without booting a VM."""
import hashlib
import importlib.util
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("guest_check", os.path.join(here, "guest-check.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
gate_spec = importlib.util.spec_from_file_location(
    "omarchy_first_run_gate", os.path.join(here, "omarchy_first_run_gate.py"))
gate = importlib.util.module_from_spec(gate_spec)
sys.modules[gate_spec.name] = gate
gate_spec.loader.exec_module(gate)
failures = 0


def expect(name, ok, detail=""):
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} {name}{': ' + str(detail) if detail else ''}")


def fake_peer(path, behavior):
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen(1)

    def serve():
        conn, _ = server.accept()
        conn.recv(65536)
        if behavior == "truncated":
            conn.sendall(struct.pack("<I", 100) + b'{"res')
            conn.close()
        elif behavior == "huge":
            conn.sendall(struct.pack("<I", 1 << 30))
            conn.close()
        elif behavior == "silent":
            time.sleep(5)
            conn.close()
        elif behavior == "qmp-silent":
            time.sleep(5)
            conn.close()
    threading.Thread(target=serve, daemon=True).start()
    return server


with tempfile.TemporaryDirectory() as tmp:
    g.IPC_TIMEOUT = 1
    for behavior, error in (("silent", OSError), ("truncated", ConnectionError), ("huge", ConnectionError)):
        path = os.path.join(tmp, behavior)
        fake_peer(path, behavior)
        start = time.monotonic()
        try:
            g.ipc("scottland/layout-state", path=path)
            raised = None
        except Exception as e:
            raised = e
        took = time.monotonic() - start
        expect(f"ipc gives up on a {behavior} compositor", isinstance(raised, error) and took < 3,
               f"{type(raised).__name__} after {took:.1f}s")

    path = os.path.join(tmp, "qmp")
    fake_peer(path, "qmp-silent")
    start = time.monotonic()
    r = subprocess.run([sys.executable, os.path.join(here, "qmp.py"), path, "query-status"],
                       env={**os.environ, "QMP_TIMEOUT": "1"}, capture_output=True, text=True)
    expect("qmp.py gives up on a silent QEMU", r.returncode == 2 and time.monotonic() - start < 4, r.stdout.strip())


# These synthetic records exercise the gate's decision logic only. They are
# not screenshots or negative-screen evidence from an Omarchy guest.
def n5_capture():
    return {
        "image_sha256": gate.EXPECTED_IMAGE_SHA256,
        "image_size_bytes": gate.EXPECTED_IMAGE_BYTES,
        "boot_helper_commit": gate.EXPECTED_HELPER_COMMIT,
        "boot_helper_sha256": gate.EXPECTED_HELPER_SHA256,
        "qemu_version": "QEMU emulator version 8.2.2",
        "qemu_img_version": "qemu-img version 8.2.2",
        "qmp_running": True,
        "capture_method": "qmp-screendump",
        "screendump_count": 1,
        "run_isolation": {name: True for name in gate.ISOLATION_CHECKS},
        "network": {"recorded": True, "qemu_network_flags": []},
    }


def n5_review(frame_sha256, panel_sha256):
    review = {
        "method": "human-attended-full-frame",
        "capture_sha256": frame_sha256,
        "panel_rgb_sha256": panel_sha256,
        "uncertain": False,
        "cards": [],
    }
    review.update({name: True for name in gate.REVIEW_CHECKS})
    for spec in gate.CARD_SPECS:
        card = {
            "title": spec["title"],
            "body": list(spec["body"]),
            "bounds": list(spec["bounds"]),
        }
        card.update({name: True for name in gate.CARD_CHECKS})
        review["cards"].append(card)
    return review


def png_chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


png_width, png_height = 1280, 800
png_raw = (b"\0" + bytes(png_width * 3)) * png_height
png_bytes = (b"\x89PNG\r\n\x1a\n"
             + png_chunk(b"IHDR", struct.pack(">IIBBBBB", png_width, png_height, 8, 2, 0, 0, 0))
             + png_chunk(b"IDAT", zlib.compress(png_raw))
             + png_chunk(b"IEND", b""))
n5_frame_sha256 = hashlib.sha256(png_bytes).hexdigest()
left, top, right, bottom = gate.PANEL_BOUNDS
n5_panel_sha256 = hashlib.sha256(bytes((right - left) * (bottom - top) * 3)).hexdigest()
n5_png_info = gate.decode_png_rgb8(png_bytes)
expect("N5 decoder accepts a synthetic 1280x800 RGB8 PNG",
       n5_png_info.width == png_width and n5_png_info.height == png_height
       and n5_png_info.pixel_format == "RGB8" and n5_png_info.panel_rgb_sha256 == n5_panel_sha256)
n5_positive = gate.evaluate_parsed(
    n5_capture(), n5_png_info, n5_frame_sha256, n5_review(n5_frame_sha256, n5_panel_sha256))
expect("N5 complete synthetic review returns screen classification only",
       n5_positive["decision"] == "ACCEPT_FIRST_RUN_SCREEN"
       and n5_positive["input_authorized"] is False
       and n5_positive["next_action_authorized"] is False)
n5_uncertain = n5_review(n5_frame_sha256, n5_panel_sha256)
n5_uncertain["uncertain"] = True
expect("N5 uncertain attended recognition stops unknown",
       gate.evaluate_parsed(n5_capture(), n5_png_info, n5_frame_sha256, n5_uncertain)["decision"]
       == "STOP_UNKNOWN")
n5_wrong_text = n5_review(n5_frame_sha256, n5_panel_sha256)
n5_wrong_text["cards"][1]["title"] = "Set your agent"
expect("N5 changed card text stops unknown",
       gate.evaluate_parsed(n5_capture(), n5_png_info, n5_frame_sha256, n5_wrong_text)["decision"]
       == "STOP_UNKNOWN")
n5_wrong_panel_digest = n5_review(n5_frame_sha256, n5_panel_sha256)
n5_wrong_panel_digest["panel_rgb_sha256"] = "d" * 64
expect("N5 panel diagnostic must bind to the current decoded frame",
       gate.evaluate_parsed(n5_capture(), n5_png_info, n5_frame_sha256,
                            n5_wrong_panel_digest)["decision"] == "STOP_UNKNOWN")
n5_bad_identity = n5_capture()
n5_bad_identity["image_sha256"] = "0" * 64
expect("N5 image identity mismatch stops unknown",
       gate.evaluate_parsed(n5_bad_identity, n5_png_info, n5_frame_sha256,
                            n5_review(n5_frame_sha256, n5_panel_sha256))["decision"] == "STOP_UNKNOWN")
n5_invalid_png = gate.evaluate(
    n5_capture(), b"not a PNG", n5_review(n5_frame_sha256, n5_panel_sha256))
expect("N5 undecodable capture stops unknown",
       n5_invalid_png["decision"] == "STOP_UNKNOWN"
       and "png_decode_or_validation_failed" in n5_invalid_png["reason_codes"])

print(f"{'all passed' if not failures else f'{failures} failed'}")
sys.exit(1 if failures else 0)

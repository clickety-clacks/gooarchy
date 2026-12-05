"""Build synthetic v1 receipts for offline publisher tests."""
import hashlib
import json

CORE_MODULE = b"synthetic candidate Core module"
SOURCE_COMMIT = "c" * 40
SOURCE_TAG = "v0.4.16-rc1"
SOURCE_REVISION = f"Scottland tag:{SOURCE_TAG} (resolved {SOURCE_COMMIT})"


def make_receipt(manifest_path, signatures_path):
    manifest_bytes = manifest_path.read_bytes()
    receipt_bytes = signatures_path.read_bytes()
    signature_hashes = {
        row["filename"]: row["signature_sha256"] for row in json.loads(receipt_bytes)["signatures"]
    }
    archives = [
        {
            "package": row["name"],
            "version": row["version"],
            "architecture": row["architecture"],
            "archive_sha256": row["sha256"],
            "signature_sha256": signature_hashes[row["filename"]],
        }
        for row in json.loads(manifest_bytes)["packages"]
        if row["name"] in {"scottland", "scottland-omarchy", "scottland-sunlight"}
    ]
    installed = [row for row in archives if row["package"] != "scottland-sunlight"]
    adapter = next(row for row in installed if row["package"] == "scottland-omarchy")
    return {
        "schema": "scottland.omarchy-install.v1",
        "candidate": {"scottland_commit": SOURCE_COMMIT, "scottland_tag": SOURCE_TAG, "release_id": "test"},
        "vm": {
            "architecture": "x86_64", "omarchy_version": "4.5.0-3",
            "wayfire_version": "0.11.0-1", "image_sha256": "1" * 64,
        },
        "payloads": {
            "gooarchy-signed-repo": {
                "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "signature_receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
                "archives": archives,
            },
        },
        "routes": {
            route: {
                "result": "pass",
                "install_evidence": {"sha256": "2" * 64},
                "desktop_evidence": {"sha256": "3" * 64},
                "installed_packages": [row.copy() for row in installed],
                "loaded_core_sha256": hashlib.sha256(CORE_MODULE).hexdigest(),
                "adapter_version": adapter["version"],
            }
            for route in ("readme", "one_line_installer", "github_pacman_u", "add_plugin")
        },
        "run_evidence": {"sha256": "4" * 64},
    }

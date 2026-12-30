#!/usr/bin/env python3
"""What a release holds, with sizes and checksums: the desktop app pins this file."""

import hashlib
import json
import sys
from pathlib import Path

folder, version = Path(sys.argv[1]), sys.argv[2]


def entry(name):
    path = folder / name
    with open(path, "rb") as f:
        return {"file": name, "size": path.stat().st_size, "sha256": hashlib.file_digest(f, "sha256").hexdigest()}


out = {
    "version": version,
    "android": json.loads((Path(__file__).parent.parent / "versions.json").read_text())["android"],
    "engines": {p.name[len("engine-") : -len(".tar.gz")]: entry(p.name) for p in sorted(folder.glob("engine-*.tar.gz"))},
    "images": {
        arch: {
            "system": entry(f"android-{arch}.qcow2"),
            "files": entry(f"files-{arch}.img"),
            "efi_vars": entry(f"efi-vars-{arch}.qcow2"),
        }
        for arch in ("aarch64", "x86_64")
    },
}
(folder / "manifest.json").write_text(json.dumps(out, indent=2) + "\n")
print(json.dumps(out, indent=2))

#!/usr/bin/env python3
"""Runs the image, for tests: the desktop app has its own way to do this.

    vm.py start aarch64 out/ run/      starts it and waits until it is ready
    vm.py sh run/ 'id'                 runs a command in it
    vm.py picture run/ screen.png
    vm.py tap run/ 0.5 0.5
    vm.py stop run/

Needs: pip install adb-shell, and qemu (QEMU_BIN names its folder).
"""

import json
import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

PORT = int(os.environ.get("ADB_PORT", "15555"))


def tool(name):
    folder = os.environ.get("QEMU_BIN")
    return str(Path(folder) / name) if folder else name


def accel():
    want = os.environ.get("ACCEL")
    return want or {"Darwin": "hvf", "Linux": "kvm", "Windows": "whpx"}[platform.system()]


def device(run, wait=3.0):
    from adb_shell.adb_device import AdbDeviceTcp
    from adb_shell.auth.keygen import keygen
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    key = run / "adbkey"
    if not key.exists():
        keygen(str(key))
    signer = PythonRSASigner((run / "adbkey.pub").read_text(), key.read_text())
    d = AdbDeviceTcp("127.0.0.1", PORT, default_transport_timeout_s=wait)
    d.connect(rsa_keys=[signer], auth_timeout_s=wait)
    return d


def sh(run, command, wait=3.0, limit=60.0):
    # Android restarts its end of ADB now and then.
    for left in (3, 2, 1, 0):
        try:
            d = device(run, wait)
            break
        except Exception:
            if not left:
                raise
            time.sleep(1)
    try:
        return d.shell(command, read_timeout_s=limit, transport_timeout_s=limit).strip()
    finally:
        d.close()


def qmp(run, command, **args):
    port = int((run / "qmp-port").read_text())
    with socket.create_connection(("127.0.0.1", port), 10) as s:
        f = s.makefile("rw")
        f.readline()
        for c in ({"execute": "qmp_capabilities"}, {"execute": command, "arguments": args}):
            f.write(json.dumps(c) + "\n")
            f.flush()
            while "event" in (answer := json.loads(f.readline())):
                pass
        return answer


def picture(run, to):
    """The screen as a PNG. QEMU gives plain points, as ours has no libpng."""
    raw = run / "screen.ppm"
    said = qmp(run, "screendump", filename=str(raw.resolve()), format="ppm")
    if "error" in said:
        sys.exit(str(said))
    _, size, _, points = raw.read_bytes().split(b"\n", 3)
    width, height = map(int, size.split())
    rows = b"".join(b"\0" + points[y * width * 3 : (y + 1) * width * 3] for y in range(height))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    Path(to).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    raw.unlink()


def tap(run, x, y):
    """In parts of the screen: 0.5 0.5 is the middle."""
    finger = lambda kind, axis, v: {"type": "mtt", "data": {"type": kind, "slot": 0, "tracking-id": -1 if kind == "end" else 0, "axis": axis, "value": int(v * 32767)}}
    press = lambda down: {"type": "btn", "data": {"down": down, "button": "touch"}}
    for events in ([finger("begin", "x", 0), press(True), finger("data", "x", x), finger("data", "y", y)], [finger("end", "x", 0), press(False)]):
        qmp(run, "input-send-event", events=events)
        time.sleep(0.1)


def start(arch, image, run):
    run.mkdir(parents=True, exist_ok=True)
    try:
        device(run, 0.2)
    except Exception:  # only for the key it makes
        pass
    (run / "key.img").write_bytes((run / "adbkey.pub").read_bytes().strip().ljust(4096, b"\0"))
    if not (run / "system.qcow2").exists():
        base = (image / f"android-{arch}.qcow2").resolve()
        subprocess.run([tool("qemu-img"), "create", "-q", "-f", "qcow2", "-b", base, "-F", "qcow2", run / "system.qcow2"], check=True)
        subprocess.run([tool("qemu-img"), "create", "-q", "-f", "qcow2", run / "data.qcow2", "32G"], check=True)
        shutil.copy(image / f"efi-vars-{arch}.qcow2", run / "efi-vars.qcow2")
    share = Path(os.environ.get("QEMU_SHARE") or Path(tool("qemu-img")).parent / "share")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (run / "qmp-port").write_text(str(port))
    disk = lambda i, file, id, more="": ["-drive", f"file={file},if=none,id={id}{more}", "-device", f"virtio-blk-pci,drive={id},serial=strobes-{id},bootindex={i}"]
    kind = accel()
    args = [
        tool(f"qemu-system-{arch}"), "-L", share, "-nodefaults", "-no-user-config",
        "-machine", "virt" if arch == "aarch64" else "q35", "-accel", kind,
        "-cpu", "max" if kind == "tcg" else os.environ.get("CPU", "host"),
        "-m", "4096", "-smp", str(min(4, os.cpu_count() or 2)),
        "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={share / f'edk2-{arch}-code.fd'}",
        "-drive", f"if=pflash,unit=1,format=qcow2,file={run / 'efi-vars.qcow2'}",
        *disk(0, run / "system.qcow2", "system"),
        *disk(1, run / "data.qcow2", "data", ",discard=unmap"),
        *disk(2, image / f"files-{arch}.img", "files", ",format=raw,readonly=on"),
        *disk(3, run / "key.img", "key", ",format=raw,readonly=on"),
        "-device", "virtio-net-pci,netdev=net,romfile=", "-netdev", f"user,id=net,hostfwd=tcp:127.0.0.1:{PORT}-:5555",
        "-device", "virtio-gpu-pci,xres=720,yres=1280", "-display", "none",
        "-device", "virtio-multitouch-pci", "-device", "virtio-keyboard-pci",
        "-device", "virtio-rng-pci",
        "-serial", f"file:{run / 'serial.log'}", "-qmp", f"tcp:127.0.0.1:{port},server=on,wait=off",
    ]
    log = open(run / "qemu.log", "w")
    p = subprocess.Popen([str(a) for a in args], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    (run / "pid").write_text(str(p.pid))
    began = time.time()
    limit = float(os.environ.get("LIMIT", "180"))
    while time.time() - began < limit:
        if p.poll() is not None:
            sys.exit("qemu ended: " + (run / "qemu.log").read_text()[-2000:])
        try:
            d = device(run)
            try:
                is_ready = d.shell("getprop strobes.ready").strip() == "1"
            finally:
                d.close()
            if is_ready:
                print(f"ready in {time.time() - began:.0f} s")
                return
        except Exception:
            pass
        time.sleep(1)
    sys.exit("not ready in time")


def main():
    what, *rest = sys.argv[1:]
    if what == "start":
        start(rest[0], Path(rest[1]).resolve(), Path(rest[2]).resolve())
    elif what == "sh":
        print(sh(Path(rest[0]), rest[1]))
    elif what == "picture":
        picture(Path(rest[0]), rest[1])
    elif what == "tap":
        tap(Path(rest[0]), float(rest[1]), float(rest[2]))
    elif what == "stop":
        try:
            qmp(Path(rest[0]), "quit")
        except (OSError, ValueError):
            pass  # Gone before it could say so.


if __name__ == "__main__":
    main()

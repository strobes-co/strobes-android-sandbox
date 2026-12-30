#!/usr/bin/env python3
"""Makes the Android disk for one kind of processor: LineageOS as its authors
built it, with Magisk and our start-up script in the boot image.

    build_image.py aarch64 out/

Needs qemu-img and qemu-io (QEMU_BIN names their folder if not in PATH). On a
Mac also Docker, as Magisk's tool for boot images runs on Linux only.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
ABI = {"aarch64": "arm64-v8a", "x86_64": "x86_64"}


def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)


def tool(name):
    folder = os.environ.get("QEMU_BIN")
    return str(Path(folder) / name) if folder else name


def fetch(what):
    """Downloads once, and only what versions.json vouches for."""
    path = WORK / "downloads" / what["url"].rsplit("/", 1)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        part = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(what["url"]) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.rename(path)
    with open(path, "rb") as f:
        found = hashlib.file_digest(f, "sha256").hexdigest()
    if found != what["sha256"]:
        raise SystemExit(f"{path.name} is not the file versions.json names: {found}")
    return path


def partition(disk, name):
    """Start and size of a partition, in bytes."""
    head = WORK / "gpt.bin"
    head.unlink(missing_ok=True)
    run(tool("qemu-img"), "dd", "-f", "qcow2", "-O", "raw", "bs=512", "count=64", f"if={disk}", f"of={head}")
    table = head.read_bytes()
    assert table[512:520] == b"EFI PART"
    for i in range(struct.unpack_from("<I", table, 512 + 80)[0]):
        entry = table[1024 + i * 128 : 1152 + i * 128]
        if len(entry) == 128 and entry[56:].decode("utf-16le").rstrip("\0") == name:
            first, last = struct.unpack_from("<QQ", entry, 32)
            return first * 512, (last - first + 1) * 512
    raise SystemExit(f"no partition {name}")


def patch_boot(boot, magisk, arch):
    """The steps of Magisk's boot_patch.sh, plus our files in overlay.d."""
    at = WORK / f"boot-{arch}"
    shutil.rmtree(at, ignore_errors=True)
    at.mkdir()
    host = {"arm64": "arm64-v8a", "aarch64": "arm64-v8a", "x86_64": "x86_64", "AMD64": "x86_64"}[platform.machine()]
    with zipfile.ZipFile(magisk) as z:
        for name in ("magisk", "magiskinit", "init-ld"):
            (at / name).write_bytes(z.read(f"lib/{ABI[arch]}/lib{name}.so"))
        (at / "magiskboot").write_bytes(z.read(f"lib/{host}/libmagiskboot.so"))
    (at / "magiskboot").chmod(0o755)
    shutil.copy(boot, at / "boot.img")
    for name in ("strobes.rc", "strobes.sh"):
        shutil.copy(ROOT / "guest" / name, at)
    (at / "patch.sh").write_text(
        r"""set -e
./magiskboot unpack boot.img
cp ramdisk.cpio ramdisk.cpio.orig
./magiskboot compress=xz magisk magisk.xz
./magiskboot compress=xz init-ld init-ld.xz
printf 'KEEPVERITY=true\nKEEPFORCEENCRYPT=true\nRECOVERYMODE=false\nVENDORBOOT=false\nSHA1=%s\n' "$(./magiskboot sha1 boot.img)" > config
export KEEPVERITY=true KEEPFORCEENCRYPT=true
./magiskboot cpio ramdisk.cpio \
    'add 0750 init magiskinit' \
    'mkdir 0750 overlay.d' \
    'mkdir 0750 overlay.d/sbin' \
    'add 0644 overlay.d/sbin/magisk.xz magisk.xz' \
    'add 0644 overlay.d/sbin/init-ld.xz init-ld.xz' \
    'add 0644 overlay.d/strobes.rc strobes.rc' \
    'add 0755 overlay.d/sbin/strobes.sh strobes.sh' \
    'patch' \
    'backup ramdisk.cpio.orig' \
    'mkdir 000 .backup' \
    'add 000 .backup/.magisk config'
# Unchanged, and kept as it was.
rm -f kernel
./magiskboot repack boot.img new-boot.img
"""
    )
    if platform.system() == "Linux":
        run("sh", "patch.sh", cwd=at)
    else:
        run("docker", "run", "--rm", "-v", f"{at}:/w", "-w", "/w", "alpine:3.22", "sh", "patch.sh")
    return at / "new-boot.img"


def files_disk(config, arch, magisk, version, to):
    """The tar strobes.sh unpacks. Same input, same bytes."""
    at = WORK / f"files-{arch}"
    shutil.rmtree(at, ignore_errors=True)
    at.mkdir()
    (at / "version").write_text(version + "\n")
    shutil.copy(magisk, at / "magisk.apk")
    shutil.copy(fetch(config["bridge"]), at / "bridge.apk")
    shutil.copy(ROOT / "guest" / "certs.sh", at)
    if arch == "x86_64":
        with tarfile.open(fetch(config["arm_translator"])) as t:
            t.extractall(WORK / "arm", filter="data")
        shutil.copytree(WORK / "arm" / "digitalis-prebuilts" / "system", at / "arm" / "system")
        shutil.copy(WORK / "arm" / "digitalis-prebuilts" / "LICENSE", at / "arm")
        (at / "arm" / "module.prop").write_text(
            "id=strobes_arm\nname=ARM apps\nversion=1\nversionCode=1\nauthor=Digitalis\n"
            "description=Runs apps made for ARM on Intel and AMD computers.\n"
        )
        (at / "arm" / "system.prop").write_text(
            "ro.dalvik.vm.native.bridge=libberberis_arm64.so\n"
            "ro.dalvik.vm.isa.arm64=x86_64\n"
            "ro.enable.native.bridge.exec=1\n"
            "ro.product.cpu.abilist=x86_64,arm64-v8a\n"
            "ro.product.cpu.abilist64=x86_64,arm64-v8a\n"
            "ro.system.product.cpu.abilist=x86_64,arm64-v8a\n"
            "ro.system.product.cpu.abilist64=x86_64,arm64-v8a\n"
        )

    def plain(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        return info

    with tarfile.open(to, "w", format=tarfile.USTAR_FORMAT) as t:
        # First, so reading the version doesn't go through the rest.
        for path in [at / "version", *sorted(p for p in at.rglob("*") if p.name != "version")]:
            t.add(path, path.relative_to(at), recursive=False, filter=plain)
    # A disk is whole sectors.
    size = to.stat().st_size
    with open(to, "ab") as f:
        f.truncate((size + 4095) // 4096 * 4096)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("arch", choices=ABI)
    p.add_argument("out", type=Path)
    p.add_argument("--version", default="dev")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    config = json.loads((ROOT / "versions.json").read_text())

    magisk = fetch(config["magisk"])
    disk = WORK / f"system-{a.arch}.qcow2"
    with zipfile.ZipFile(fetch(config["lineage"][a.arch])) as z:
        names = {n.rsplit("/", 1)[1]: n for n in z.namelist() if not n.endswith("/")}
        with z.open(names["vda.qcow2"]) as src, open(disk, "wb") as f:
            shutil.copyfileobj(src, f, 1 << 20)
        (a.out / f"efi-vars-{a.arch}.qcow2").write_bytes(z.read(names["efi_vars.fd"]))
        data = WORK / "vdb.qcow2"
        data.write_bytes(z.read(names["vdb.qcow2"]))
        info = json.loads(run(tool("qemu-img"), "info", "--output=json", data, capture_output=True).stdout)
        print("data disk:", info["virtual-size"], "used", info["actual-size"])

    start, size = partition(disk, "boot")
    boot = WORK / f"boot-{a.arch}.img"
    boot.unlink(missing_ok=True)
    # Its count includes what it skips.
    run(tool("qemu-img"), "dd", "-f", "qcow2", "-O", "raw", "bs=1M", f"skip={start >> 20}", f"count={(start + size) >> 20}", f"if={disk}", f"of={boot}")
    assert start % (1 << 20) == 0
    patched = patch_boot(boot, magisk, a.arch)
    assert patched.stat().st_size <= size
    run(tool("qemu-io"), "-f", "qcow2", "-c", f"write -s {patched} {start} {patched.stat().st_size}", disk)

    image = a.out / f"android-{a.arch}.qcow2"
    image.unlink(missing_ok=True)
    run(tool("qemu-img"), "convert", "-c", "-W", "-m", "8", "-O", "qcow2", disk, image)
    disk.unlink()
    files_disk(config, a.arch, magisk, a.version, a.out / f"files-{a.arch}.img")
    for f in sorted(a.out.iterdir()):
        print(f"{f.stat().st_size / 1e6:8.1f} MB  {f.name}")


main()

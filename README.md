# Strobes Android sandbox

A rooted Android phone in a window, for security testing, on a Mac, Windows or
Linux. The [Strobes desktop app](https://github.com/strobes-co/strobes-agents-cli)
downloads and runs it; this repository makes what it downloads.

It is [LineageOS](https://lineageos.org) 24 (Android 17) as
[android-lineage-qemu](https://github.com/jqssun/android-lineage-qemu) builds it, in
[QEMU](https://www.qemu.org). Nothing in it comes from Google's Android SDK.

> **For testing only.** Apps can get root, and certificates added to it are trusted
> by every app. Keep personal accounts off it.

## What we add

A script in the boot image (`guest/strobes.sh`) sets it up in the first start, about
half a minute, with nothing to tap through:

- **Root** with [Magisk](https://github.com/topjohnwu/Magisk), for the shell and the
  [Strobes Bridge](https://github.com/strobes-co/strobes-android-bridge). Other apps
  are allowed one by one in Magisk.
- **ADB** for the keys on the `strobes-key` disk, and no others.
- **Certificates** added by a person or the bridge's proxy count as the system's, so
  apps that ignore user certificates accept them too (`guest/certs.sh`).
- **ARM apps on Intel and AMD** computers, with
  [Digitalis](https://github.com/DigitalisX64/digitalis).

`versions.json` names every part, its source and its checksum.

## What it can't do

- No Google Play services: apps that need them may not work.
- Apps with only 32-bit code don't run.
- Apps that check they are on a real, locked phone will notice they are not.

## Building

```sh
python3 scripts/build_image.py aarch64 out      # or x86_64; needs qemu-img (and Docker on a Mac)
scripts/build_engine.sh aarch64 out/engine      # needs meson and ninja; MSYS2 UCRT64 on Windows
```

Trying it, with `pip install adb-shell`:

```sh
export QEMU_BIN=$PWD/out/engine
python3 scripts/vm.py start aarch64 out run
python3 scripts/check.py aarch64 run
python3 scripts/vm.py stop run
```

A tag `v*` builds everything, tests it on Linux and Windows, and publishes a release
with a `manifest.json` the app pins. Macs are tried by hand, as CI ones can't run a
virtual machine.

## Licences

The release holds other people's work, under their licences: LineageOS (Apache 2.0,
with a GPL 2.0 kernel), QEMU (GPL 2.0; its source is attached to each release),
Magisk (GPL 3.0), Digitalis (Apache 2.0) and EDK II (BSD). `versions.json` links to
the source of each.

#!/usr/bin/env bash
# Builds the part of QEMU that runs our image, and nothing else: one processor,
# this system's own acceleration, no window. On a Mac and Linux what it needs is
# built in; on Windows (MSYS2, UCRT64) the libraries come along.
#
#   build_engine.sh x86_64 out/engine-linux-x86_64
set -euo pipefail

arch=$1
mkdir -p "$2"
out=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
work=${WORK:-$root/work}
src=$work/src
deps=$work/deps
mkdir -p "$src" "$deps"

QEMU=11.2.0 GLIB=2.84.4 SLIRP=4.9.9 PIXMAN=0.46.4

fetch() {
    local file=$src/$1 url=$2 sum=$3
    [ -e "$file" ] || curl -fsSL --retry 3 -o "$file" "$url"
    local found
    if command -v sha256sum >/dev/null; then found=$(sha256sum "$file"); else found=$(shasum -a 256 "$file"); fi
    [ "${found%% *}" = "$sum" ] || { echo "$1 is not the file it should be: $found" >&2; exit 1; }
}

unpacked() {
    [ -d "$work/$1" ] && return
    # Without firmware sources we don't build. MSYS2 otherwise makes copies for
    # links, which fails for what isn't unpacked yet.
    MSYS=winsymlinks:sys tar xf "$src/$2" -C "$work" --exclude='*/roms/*' --exclude='*/.claude*' --exclude='*/.gemini*'
}

fetch qemu-$QEMU.tar.xz https://download.qemu.org/qemu-$QEMU.tar.xz baae6eac4a6dbeffaff194e23f0fe7f72514480071bb2d0f0e9b70c3b4aaded5
unpacked qemu-$QEMU qemu-$QEMU.tar.xz

system=$(uname -s)
export PKG_CONFIG_PATH=
case $system in
    Darwin) accel=--enable-hvf; export MACOSX_DEPLOYMENT_TARGET=13.0 ;;
    Linux) accel=--enable-kvm ;;
    *) accel=--enable-whpx ;;
esac

if [ "$system" = Darwin ] || [ "$system" = Linux ]; then
    fetch glib-$GLIB.tar.xz https://download.gnome.org/sources/glib/2.84/glib-$GLIB.tar.xz 8a9ea10943c36fc117e253f80c91e477b673525ae45762942858aef57631bb90
    fetch libslirp-v$SLIRP.tar.gz https://gitlab.freedesktop.org/slirp/libslirp/-/archive/v$SLIRP/libslirp-v$SLIRP.tar.gz 687025a9920bbb2ac22359b7fba0a29f445d2707d40e3177b1c4609f5cadf2e3
    fetch pixman-$PIXMAN.tar.xz https://www.cairographics.org/releases/pixman-$PIXMAN.tar.xz a098c33924754ad43f981b740f6d576c70f9ed1006e12221b1845431ebce1239
    # Only what is built here is found, never a library of this computer.
    export PKG_CONFIG_LIBDIR=$deps/lib/pkgconfig
    build() {
        local dir=$1; shift
        rm -rf "$work/$dir/build"
        meson setup "$work/$dir/build" "$work/$dir" --prefix="$deps" --libdir=lib --buildtype=release \
            --default-library=static --wrap-mode=forcefallback "$@"
        ninja -C "$work/$dir/build" install
    }
    if [ ! -e "$deps/lib/pkgconfig/slirp.pc" ]; then
        unpacked glib-$GLIB glib-$GLIB.tar.xz
        unpacked libslirp-v$SLIRP libslirp-v$SLIRP.tar.gz
        unpacked pixman-$PIXMAN pixman-$PIXMAN.tar.xz
        build glib-$GLIB -Dtests=false -Dintrospection=disabled -Dman-pages=disabled -Dlibmount=disabled \
            -Dselinux=disabled -Dlibelf=disabled -Dsysprof=disabled -Dnls=disabled -Dglib_debug=disabled
        build pixman-$PIXMAN -Dtests=disabled -Ddemos=disabled -Dopenmp=disabled -Dlibpng=disabled -Dgtk=disabled
        build libslirp-v$SLIRP
    fi
    extra=(--extra-ldflags="-L$deps/lib" --enable-fdt=internal)
    pkg_config="pkg-config --static"
else
    extra=(--enable-fdt=system)
    pkg_config="pkg-config"
fi

mkdir -p "$work/qemu-build-$arch"
cd "$work/qemu-build-$arch"
PKG_CONFIG=$pkg_config "$work/qemu-$QEMU/configure" --target-list=$arch-softmmu --without-default-features \
    $accel --enable-tcg --enable-system --enable-tools --enable-slirp --enable-pixman \
    --disable-docs --disable-guest-agent --disable-werror --enable-strip "${extra[@]}"
ninja

exe=
[ -e qemu-img.exe ] && exe=.exe
cp qemu-system-$arch$exe qemu-img$exe "$out/"
[ -e qemu-io$exe ] && cp qemu-io$exe "$work/"
mkdir -p "$out/share"
pc=$work/qemu-$QEMU/pc-bios
if [ "$arch" = aarch64 ]; then
    rom=(edk2-aarch64-code.fd)
else
    rom=(edk2-x86_64-code.fd)
    cp "$pc"/{kvmvapic.bin,bios-256k.bin,linuxboot_dma.bin} "$out/share/"
fi
for f in "${rom[@]}"; do
    if [ -e "$pc/$f.bz2" ]; then bzip2 -dc "$pc/$f.bz2" > "$out/share/$f"; else cp "$pc/$f" "$out/share/"; fi
done
cp "$work/qemu-$QEMU/COPYING" "$out/"
cp "$pc/edk2-licenses.txt" "$out/share/" 2>/dev/null || true

case $system in
    Darwin)
        cat > "$work/hypervisor.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>com.apple.security.hypervisor</key><true/></dict></plist>
P
        strip -S "$out/qemu-system-$arch" "$out/qemu-img"
        codesign -f -s - --entitlements "$work/hypervisor.plist" "$out/qemu-system-$arch"
        codesign -f -s - "$out/qemu-img"
        # Anything outside the system would be missing on someone else's Mac.
        if otool -L "$out"/qemu-* | grep -E '^\s' | grep -vE '/usr/lib/|/System/Library/'; then exit 1; fi
        ;;
    Linux)
        strip "$out"/qemu-*
        if ldd "$out"/qemu-* | grep -vE ':$|linux-vdso|ld-linux|lib(c|m|dl|rt|pthread|resolv|gcc_s|stdc\+\+|z)\.so'; then exit 1; fi
        ;;
    *)
        strip "$out"/*.exe
        # What they load, from MSYS2 only: the rest is Windows.
        ldd "$out"/*.exe | awk '/\/ucrt64\/bin\//{print $3}' | sort -u | xargs -I{} cp {} "$out/"
        ;;
esac
"$out/qemu-system-$arch$exe" --version
"$out/qemu-system-$arch$exe" -accel help
du -sh "$out"

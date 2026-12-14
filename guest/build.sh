#!/bin/sh
# Build the minimal Linux guest bundle for gen's hypervisor (milestones 2
# and 3 of gen's docs/hypervisor.md): an arm64 Linux kernel with only what
# gen's virtual machine has (minimal.config), and an initramfs with
# busybox, initramfs/init and the provider (provider/, Rust).
# Output: guest/out/guest.bundle.
#
# Needs (Ubuntu 24.04): gcc-aarch64-linux-gnu flex bison bc libelf-dev
# libssl-dev cpio linux-source-6.8.0 (the kernel source, from Ubuntu's
# archive), curl, and Rust with the aarch64-unknown-linux-gnu target. Override LINUX_TARBALL or BUSYBOX_DEB to use others.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${OUT:-$here/out}
LINUX_TARBALL=${LINUX_TARBALL:-/usr/src/linux-source-6.8.0/linux-source-6.8.0.tar.bz2}
BUSYBOX_DEB=${BUSYBOX_DEB:-http://ports.ubuntu.com/pool/main/b/busybox/busybox-static_1.36.1-6ubuntu3.1_arm64.deb}
make="make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j$(nproc)"
mkdir -p "$out"

# Rebuilt when the options change.
if [ ! -f "$out/Image" ] || [ "$here/linux/minimal.config" -nt "$out/Image" ]; then
    src=$out/linux-src
    if [ ! -d "$src" ]; then
        mkdir -p "$src"
        tar -xf "$LINUX_TARBALL" -C "$src" --strip-components=1
    fi
    $make -C "$src" O="$out/linux" allnoconfig >/dev/null
    "$src/scripts/kconfig/merge_config.sh" -m -O "$out/linux" "$out/linux/.config" "$here/linux/minimal.config" >/dev/null
    $make -C "$src" O="$out/linux" olddefconfig >/dev/null
    # Every option asked for must have survived olddefconfig.
    grep '^CONFIG_' "$here/linux/minimal.config" | while read -r opt; do
        grep -qx "$opt" "$out/linux/.config" || { echo "build.sh: $opt was dropped" >&2; exit 1; }
    done
    $make -C "$src" O="$out/linux" Image >/dev/null
    cp "$out/linux/arch/arm64/boot/Image" "$out/Image"
fi

if [ ! -f "$out/busybox" ]; then
    curl -sSfL -o "$out/busybox.deb" "$BUSYBOX_DEB"
    mkdir -p "$out/busybox-deb"
    dpkg-deb -x "$out/busybox.deb" "$out/busybox-deb"
    cp "$out/busybox-deb/usr/bin/busybox" "$out/busybox"
fi

( cd "$here/provider" && cargo build --release --quiet )
provider=$here/provider/target/aarch64-unknown-linux-gnu/release/gen-guest-provider

root=$out/initramfs
rm -rf "$root"
mkdir -p "$root/bin" "$root/dev" "$root/proc" "$root/sys"
cp "$out/busybox" "$root/bin/busybox"
cp "$here/initramfs/init" "$root/init"
cp "$provider" "$root/bin/gen-guest-provider"
chmod 755 "$root/init" "$root/bin/busybox" "$root/bin/gen-guest-provider"
# The kernel opens /dev/console before devtmpfs exists; a cpio list makes
# the node without needing root.
(
    cd "$root"
    find . | sort | cpio -o -H newc --quiet
) > "$out/initramfs.cpio"
python3 "$here/cpio_console.py" "$out/initramfs.cpio"
gzip -9nf "$out/initramfs.cpio"

python3 "$here/bundle.py" --kernel "$out/Image" --initrd "$out/initramfs.cpio.gz" \
    --cmdline "console=ttyAMA0 earlycon=pl011,0x9000000" --out "$out/guest.bundle"

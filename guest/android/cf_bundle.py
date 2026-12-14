#!/usr/bin/env python3
"""Make a gen guest bundle from an AOSP Cuttlefish build's boot images.

Does what Cuttlefish's bootloader does for a normal boot (boot image
header version 4): the kernel from boot.img; as the initrd, every vendor
ramdisk fragment that is not for recovery from vendor_boot.img, then the
generic ramdisk from init_boot.img, then a bootconfig section; as the
command line, vendor_boot's and boot's, plus a console on gen's PL011.

The bootconfig holds what Cuttlefish's host tools and bootloader would
pass (`androidboot.*`), adapted to the machine gen emulates: the boot
disk hangs off gen's PCI host bridge (`3f000000.pcie`), the console is
ttyAMA0, SELinux is permissive while the port is young.

Usage: guest/android/cf_bundle.py IMG_DIR OUT [--bootconfig key=value ...]
IMG_DIR holds boot.img, init_boot.img and vendor_boot.img (from the
build's aosp_cf_arm64_only_phone-img-*.zip).
"""

import argparse
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from bundle import pack  # noqa: E402

# Partitions live on the virtio-blk disk gen gives the guest on its PCI bus
# (cf_disk.py); first-stage init makes /dev/block/by-name links for disks
# under this platform device.
BOOTCONFIG = {
    "androidboot.boot_devices": "3f000000.pcie",
    "androidboot.slot_suffix": "_a",
    "androidboot.force_normal_boot": "1",
    "androidboot.verifiedbootstate": "orange",
    "androidboot.vbmeta.device_state": "unlocked",
    "androidboot.serialno": "GEN00000001",
    "androidboot.selinux": "permissive",
    "androidboot.console": "ttyAMA0",
    "androidboot.serialconsole": "1",
    "androidboot.fstab_suffix": "cf.ext4.hctr2",
    "androidboot.hypervisor.vm.supported": "0",
    "androidboot.hypervisor.protected_vm.supported": "0",
    "androidboot.lcd_density": "320",
    # Emulated, gen's guest is many times slower than a phone: Android
    # scales its timeouts (system_server's watchdog among them) by this,
    # or kills the system server before it has booted.
    "androidboot.hw_timeout_multiplier": "20",
    "androidboot.setupwizard_mode": "DISABLED",
    "androidboot.enable_bootanimation": "0",
    "androidboot.adb.enabled": "1",
    "kernel.mac80211_hwsim.radios": "0",
    # Where Cuttlefish has a choice of HAL, the one that runs inside the
    # guest alone: gen has none of Cuttlefish's host services (secure_env
    # and the like) behind it.
    "androidboot.vendor.apex.com.android.hardware.keymint": "com.android.hardware.keymint.rust_nonsecure",
    "androidboot.vendor.apex.com.android.hardware.gatekeeper": "com.android.hardware.gatekeeper.nonsecure",
    "androidboot.vendor.apex.com.android.hardware.secure_element": "com.android.hardware.secure_element",
    "androidboot.vendor.apex.com.android.hardware.strongbox": "none",
    "androidboot.vendor.apex.com.android.hardware.weaver": "none",
    "androidboot.vendor.apex.com.android.hardware.graphics.composer": "com.android.hardware.graphics.composer.ranchu",
    "androidboot.vendor.apex.com.google.emulated.camera.provider.hal": "com.google.emulated.camera.provider.hal",
    # The lights HAL parses its vsock port at start (and panics without
    # one), and the system server waits for that HAL. Nothing on gen's
    # side connects to it.
    "androidboot.vsock_lights_port": "6900",
    "androidboot.vsock_lights_cid": "3",
    # No sound device: as Cuttlefish without audio.
    "androidboot.audio.tinyalsa.ignore_output": "true",
    "androidboot.audio.tinyalsa.simulate_input": "true",
    # Graphics as Cuttlefish's --gpu_mode=guest_swiftshader sets it up: gen's
    # virtio GPU is 2D only, so the guest renders on its CPU (SwiftShader
    # behind ANGLE) and composes with the ranchu composer over DRM.
    "androidboot.cpuvulkan.version": str((1 << 22) | (2 << 12)),  # Vulkan 1.2
    "androidboot.hardware.gralloc": "minigbm",
    "androidboot.hardware.hwcomposer": "ranchu",
    "androidboot.hardware.hwcomposer.display_finder_mode": "drm",
    "androidboot.hardware.hwcomposer.display_framebuffer_format": "rgba",
    "androidboot.hardware.egl": "angle",
    "androidboot.hardware.vulkan": "pastel",
    "androidboot.opengles.version": "196609",  # OpenGL ES 3.1
    "androidboot.vendor.apex.com.google.cf.vulkan": "com.google.cf.vulkan.pastel",
}
CMDLINE = "console=ttyAMA0 earlycon=pl011,0x9000000"

VENDOR_RAMDISK_RECOVERY = 2


def align(n, page):
    return (n + page - 1) // page * page


def boot_image(data):
    """(kernel, ramdisk, cmdline) from a boot image, header version 4."""
    if data[:8] != b"ANDROID!":
        raise ValueError("not an Android boot image")
    kernel_size, ramdisk_size = struct.unpack_from("<II", data, 8)
    if struct.unpack_from("<I", data, 40)[0] < 3:
        raise ValueError("boot image header version 3 or later expected")
    page = 4096
    cmdline = data[44:44 + 1536].split(b"\0")[0].decode()
    k = page
    r = k + align(kernel_size, page)
    return data[k:k + kernel_size], data[r:r + ramdisk_size], cmdline


def vendor_boot_image(data):
    """(ramdisk fragments for a normal boot, cmdline, bootconfig)."""
    if data[:8] != b"VNDRBOOT":
        raise ValueError("not a vendor boot image")
    version, page = struct.unpack_from("<II", data, 8)
    if version < 4:
        raise ValueError("vendor boot image header version 4 expected")
    ramdisk_size, = struct.unpack_from("<I", data, 24)
    cmdline = data[28:28 + 2048].split(b"\0")[0].decode()
    header_size, dtb_size = struct.unpack_from("<II", data, 2096)
    table_size, entries, entry_size, bootconfig_size = struct.unpack_from("<IIII", data, 2112)
    ramdisks = align(header_size, page)
    table = ramdisks + align(ramdisk_size, page) + align(dtb_size, page)
    fragments = []
    for i in range(entries):
        size, offset, kind = struct.unpack_from("<III", data, table + i * entry_size)
        if kind != VENDOR_RAMDISK_RECOVERY:
            fragments.append(data[ramdisks + offset:ramdisks + offset + size])
    bc = table + align(table_size, page)
    return fragments, cmdline, data[bc:bc + bootconfig_size].decode()


def bootconfig_trailer(text):
    """The bootconfig section the kernel finds at the end of the initrd."""
    body = text.encode()
    if not body.endswith(b"\n"):
        body += b"\n"
    body += b"\0" * (-len(body) % 4)  # pad so the trailer is aligned
    checksum = sum(body) & 0xffffffff
    return body + struct.pack("<II", len(body), checksum) + b"#BOOTCONFIG\n"


def make(img_dir, extra):
    read = lambda name: open(os.path.join(img_dir, name), "rb").read()
    kernel, _, boot_cmdline = boot_image(read("boot.img"))
    _, generic_ramdisk, _ = boot_image(read("init_boot.img"))
    fragments, vendor_cmdline, vendor_bootconfig = vendor_boot_image(read("vendor_boot.img"))
    params = dict(line.split("=", 1) for line in vendor_bootconfig.splitlines() if "=" in line)
    params.update(BOOTCONFIG)
    params.update(extra)
    bootconfig = "".join(f"{k}={v}\n" for k, v in params.items())
    initrd = b"".join(fragments) + generic_ramdisk + bootconfig_trailer(bootconfig)
    cmdline = " ".join(c for c in (vendor_cmdline, boot_cmdline, CMDLINE) if c)
    return pack(kernel, initrd, cmdline), len(kernel), len(initrd), cmdline


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("img_dir")
    p.add_argument("out")
    p.add_argument("--bootconfig", action="append", default=[], metavar="KEY=VALUE")
    a = p.parse_args(argv)
    data, k, i, cmdline = make(a.img_dir, dict(kv.split("=", 1) for kv in a.bootconfig))
    with open(a.out, "wb") as f:
        f.write(data)
    print(f"{a.out}: {len(data)} bytes (kernel {k}, initrd {i})\ncommand line: {cmdline}")


if __name__ == "__main__":
    main(sys.argv[1:])

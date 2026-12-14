#!/usr/bin/env python3
"""Pack a guest bundle for gen's hypervisor.

A bundle is a kernel (arm64 Image), an optional initrd and a command line
in one file, in the format gen reads (kernel/src/guest.rs in gen).

Usage: guest/bundle.py --kernel Image [--initrd initrd.cpio.gz]
                       [--cmdline "console=ttyAMA0"] --out guest.bundle
"""

import argparse
import struct
import sys

MAGIC = b"GENGUEST"
HEADER = 48 + 256
ALIGN = 4096


def pack(kernel, initrd, cmdline):
    cmd = cmdline.encode()
    if len(cmd) >= 256:
        raise ValueError("the command line must be shorter than 256 bytes")
    if kernel[56:60] != b"ARM\x64":
        raise ValueError("the kernel is not an arm64 Image")
    k_off = ALIGN
    i_off = (k_off + len(kernel) + ALIGN - 1) // ALIGN * ALIGN
    header = MAGIC + struct.pack("<IIQQQQ", 1, 0, k_off, len(kernel), i_off if initrd else 0, len(initrd))
    header += cmd.ljust(256, b"\0")
    assert len(header) == HEADER
    out = header.ljust(k_off, b"\0") + kernel
    if initrd:
        out = out.ljust(i_off, b"\0") + initrd
    return out


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kernel", required=True)
    p.add_argument("--initrd")
    p.add_argument("--cmdline", default="console=ttyAMA0")
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    kernel = open(a.kernel, "rb").read()
    initrd = open(a.initrd, "rb").read() if a.initrd else b""
    data = pack(kernel, initrd, a.cmdline)
    with open(a.out, "wb") as f:
        f.write(data)
    print(f"{a.out}: {len(data)} bytes (kernel {len(kernel)}, initrd {len(initrd)})")


if __name__ == "__main__":
    main(sys.argv[1:])

#!/usr/bin/env python3
"""Add /dev/console (character device 5:1) to a newc cpio archive.

The kernel opens /dev/console for init before devtmpfs is mounted, so an
initramfs needs the node. Making it with mknod needs root; writing the
archive entry does not. Usage: cpio_console.py ARCHIVE (rewritten in place).
"""

import sys

TRAILER = b"TRAILER!!!"


def entry(name, mode, rdevmajor, rdevminor, ino):
    name_b = name.encode() + b"\0"
    fields = [ino, mode, 0, 0, 1, 0, 0, 0, 0, rdevmajor, rdevminor, len(name_b), 0]
    header = b"070701" + b"".join(b"%08X" % f for f in fields)
    data = header + name_b
    return data + b"\0" * (-len(data) % 4)


def main(path):
    data = open(path, "rb").read()
    # Cut at the trailer's header ("070701" + 13 fields), then rebuild it.
    at = data.rindex(TRAILER) - 110
    body = data[:at]
    body += entry("dev/console", 0o020600, 5, 1, 0x7fff0001)
    body += entry("TRAILER!!!", 0, 0, 0, 0)
    body += b"\0" * (-len(body) % 512)
    open(path, "wb").write(body)


if __name__ == "__main__":
    main(sys.argv[1])

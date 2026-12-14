#!/usr/bin/env python3
"""Make the disk an AOSP Cuttlefish guest boots from under gen.

One raw disk with a GPT, holding the partitions Cuttlefish's fstab and
first-stage init look for by name (`/dev/block/by-name/...`, slot `_a`):
the boot images, the vbmeta images, `super` (the dynamic partitions:
system, vendor, product, ...), `userdata` (wiped), `metadata` (an empty
ext4) and `misc`. Sparse
images are expanded; the output file is itself sparse on the host.

gen hands this disk to the guest as a virtio-blk device on its PCI bus
(`tools/qemu.py --guest-disk`); the guest's bootconfig names that bus as
its boot device (`cf_bundle.py`).

Usage: guest/android/cf_disk.py IMG_DIR OUT
IMG_DIR is the build's aosp_cf_arm64_only_phone-img-*.zip, unpacked.
"""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

SECTOR = 512
ALIGN = 1 << 20
LINUX_DATA = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4")
ENTRIES = 128

# (name, image file or None, size if no image)
PARTITIONS = [
    ("misc", None, 1 << 20),
    ("boot_a", "boot.img", None),
    ("init_boot_a", "init_boot.img", None),
    ("vendor_boot_a", "vendor_boot.img", None),
    ("vbmeta_a", "vbmeta.img", None),
    ("vbmeta_system_a", "vbmeta_system.img", None),
    ("vbmeta_vendor_dlkm_a", "vbmeta_vendor_dlkm.img", None),
    ("vbmeta_system_dlkm_a", "vbmeta_system_dlkm.img", None),
    ("super", "super.img", None),
    # Left wiped: on first boot Android formats it and sets up its
    # metadata encryption key, as after `fastboot -w` (the build's
    # userdata.img is an f2fs image without that key).
    ("userdata", None, 8 << 30),
    ("metadata", "metadata", 16 << 20),  # an empty ext4, made below
]

SPARSE_MAGIC = 0xED26FF3A


def image_size(path):
    with open(path, "rb") as f:
        head = f.read(28)
    if len(head) == 28 and struct.unpack_from("<I", head)[0] == SPARSE_MAGIC:
        block, blocks = struct.unpack_from("<II", head, 12)
        return block * blocks
    return os.path.getsize(path)


def write_image(path, out, at):
    """Copy an image (raw or Android sparse) into `out` at byte `at`."""
    with open(path, "rb") as f:
        head = f.read(28)
        if struct.unpack_from("<I", head)[0] != SPARSE_MAGIC:
            f.seek(0)
            out.seek(at)
            shutil.copyfileobj(f, out, 1 << 20)
            return
        _, _, _, file_hdr, chunk_hdr, block, _, chunks, _ = struct.unpack("<IHHHHIIII", head)
        f.seek(file_hdr)
        pos = at
        for _ in range(chunks):
            kind, _, count, total = struct.unpack("<HHII", f.read(chunk_hdr)[:12])
            data_len = total - chunk_hdr
            if kind == 0xCAC1:  # raw
                out.seek(pos)
                left = data_len
                while left:
                    piece = f.read(min(left, 1 << 20))
                    out.write(piece)
                    left -= len(piece)
            elif kind == 0xCAC2:  # fill
                fill = f.read(4)
                if fill != b"\0\0\0\0":
                    out.seek(pos)
                    out.write(fill * (count * block // 4))
            elif kind in (0xCAC3, 0xCAC4):  # don't care, CRC
                f.seek(data_len, 1)
            else:
                raise ValueError(f"{path}: unknown sparse chunk {kind:#x}")
            pos += count * block


def gpt(parts, disk_sectors, disk_guid):
    """Primary and backup GPT (header + entries) for `parts`: (name, first, last)."""
    entries = b""
    for name, first, last in parts:
        unique = uuid.uuid5(disk_guid, name)
        entries += LINUX_DATA.bytes_le + unique.bytes_le + struct.pack("<QQQ", first, last, 0)
        entries += name.encode("utf-16-le").ljust(72, b"\0")
    entries = entries.ljust(ENTRIES * 128, b"\0")
    entries_crc = zlib.crc32(entries)
    entry_sectors = ENTRIES * 128 // SECTOR

    def header(current, backup, entries_lba):
        h = struct.pack("<8sIII4sQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, b"\0" * 4,
                        current, backup, 2 + entry_sectors, disk_sectors - 2 - entry_sectors,
                        disk_guid.bytes_le, entries_lba, ENTRIES, 128, entries_crc)
        h = h[:16] + struct.pack("<I", zlib.crc32(h)) + h[20:]
        return h.ljust(SECTOR, b"\0")

    last = disk_sectors - 1
    primary = header(1, last, 2) + entries
    backup = (entries, header(last, 1, last - entry_sectors))
    mbr = bytearray(SECTOR)
    mbr[446:462] = struct.pack("<BBBBBBBBII", 0, 0, 2, 0, 0xEE, 0xFF, 0xFF, 0xFF, 1,
                               min(disk_sectors - 1, 0xFFFFFFFF))
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr) + primary, backup


def make(img_dir, out_path):
    with tempfile.TemporaryDirectory() as tmp:
        metadata = os.path.join(tmp, "metadata")
        with open(metadata, "wb") as f:
            f.truncate(16 << 20)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-b", "4096", "-L", "metadata", metadata], check=True)
        layout = []
        at = ALIGN
        for name, image, size in PARTITIONS:
            path = metadata if image == "metadata" else os.path.join(img_dir, image) if image else None
            length = image_size(path) if path else size
            length = (length + ALIGN - 1) // ALIGN * ALIGN
            layout.append((name, path, at, length))
            at += length
        disk = at + ALIGN
        disk_guid = uuid.uuid5(uuid.NAMESPACE_URL, "gen-cuttlefish-disk")
        head, (backup_entries, backup_header) = gpt(
            [(n, a // SECTOR, (a + l) // SECTOR - 1) for n, _, a, l in layout], disk // SECTOR, disk_guid)
        with open(out_path, "wb") as out:
            out.truncate(disk)
            out.write(head)
            for name, path, at, length in layout:
                if path:
                    write_image(path, out, at)
            out.seek(disk - SECTOR - len(backup_entries))
            out.write(backup_entries + backup_header)
    return layout, disk


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("img_dir")
    p.add_argument("out")
    a = p.parse_args(argv)
    layout, disk = make(a.img_dir, a.out)
    for name, _, at, length in layout:
        print(f"  {name:22} {at >> 20:6} MiB  {length >> 20:6} MiB")
    print(f"{a.out}: {disk >> 20} MiB")


if __name__ == "__main__":
    main(sys.argv[1:])

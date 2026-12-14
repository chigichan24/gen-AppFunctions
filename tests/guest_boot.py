#!/usr/bin/env python3
"""Boot the guest bundle under gen's hypervisor and check it.

Milestones 2 and 3 of gen's docs/hypervisor.md: gen, started at EL2 in
QEMU, finds the bundle and boots the Linux kernel in it as an isolated
guest; the guest's init runs and sees its timer tick; the provider inside
the guest answers gen-provider/1 over the virtio console gen gives it, and
gen registers its AppFunctions. Then gen's own `providers` conformance
suite runs with the guest as the provider instead of gen's host-side stub.

  tests/guest_boot.py --gen ../gen --bundle guest/out/guest.bundle
"""

import argparse
import os
import subprocess
import sys

EXPECT = [
    "gen: hypervisor at EL2",
    "gen: booting the guest bundle",
    "guest: gen-guest: init running",
    "guest: gen-guest: kernel ",
    "guest: gen-guest: uptime after sleep 1: ",
    "guest: gen-guest-provider: serving gen-provider/1 on /dev/hvc0",
    "gen: provider guest: 5 AppFunctions from 1 packages",
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gen", required=True, help="a checkout of gen, with the kernel built")
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--seconds", type=int, default=20)
    args = ap.parse_args()
    # GICv2 with 256 MiB of guest RAM; GICv3 with 1 GiB more, which gen
    # finds in the device tree and the guest must see.
    for gic, gib in (("2", 0), ("3", 1)):
        if not boot(args, gic, gib):
            return 1
    return providers(args)


def boot(args, gic, gib):
    """Boot once with a GICv2 or GICv3 host and `gib` GiB more guest RAM,
    and check the serial log."""
    out = subprocess.run(
        [sys.executable, os.path.join(args.gen, "tools", "qemu.py"), "--guest", os.path.abspath(args.bundle),
         "--gic", gic, "--guest-gib", str(gib), "--seconds", str(args.seconds)],
        cwd=args.gen, capture_output=True, text=True, timeout=args.seconds + 60,
    ).stdout
    missing = [e for e in EXPECT if e not in out]
    if "panic" in out:
        missing.append("(no panic)")
    # Linux's view: the timer interrupt arrived and sleep took about a second.
    for line in out.splitlines():
        if "uptime after sleep 1:" in line:
            after = float(line.split(":")[-1].split()[0])
            before = next(float(l.split()[-2]) for l in out.splitlines() if "gen-guest: uptime " in l and "after" not in l)
            if not 0.9 <= after - before <= 2.0:
                missing.append(f"(sleep 1 took {after - before:.2f} s)")
    total = next((int(l.split()[-2]) for l in out.splitlines() if "MemTotal:" in l), 0)
    if not (gib + 0.2) * 1024 * 1024 < total <= (gib + 0.25) * 1024 * 1024:
        missing.append(f"(the guest has {total} kB of memory, expected 256 MiB + {gib} GiB)")
    if f"GICv{gic}: " not in out and gic == "3":
        missing.append("(the guest found no GICv3)")
    if missing:
        print(f"guest_boot (GICv{gic}): FAILED, missing:\n  " + "\n  ".join(missing))
        print("serial log:\n  " + "\n  ".join(out.splitlines()))
        return False
    kernel = next(l for l in out.splitlines() if "gen-guest: kernel" in l).split("gen-guest: ")[1]
    print(f"guest_boot (GICv{gic}, +{gib} GiB): ok ({kernel}, {total} kB)")
    return True


def providers(args):
    """gen's provider suite, with the provider in the guest."""
    conformance = subprocess.run(
        [sys.executable, os.path.join(args.gen, "tools", "conformance.py"), "-k", "providers",
         "--guest", os.path.abspath(args.bundle)],
        cwd=args.gen, capture_output=True, text=True, timeout=900,
    )
    print(conformance.stdout.strip().splitlines()[-1] if conformance.stdout.strip() else conformance.stderr)
    if conformance.returncode != 0:
        print(conformance.stdout + conformance.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

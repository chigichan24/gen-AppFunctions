#!/usr/bin/env python3
"""Boot the guest bundle under gen's hypervisor and check what it says.

Milestone 2 of gen's docs/hypervisor.md: gen, started at EL2 in QEMU, finds
the bundle, boots the Linux kernel in it as an isolated guest, and the
guest's init runs, sees its timer tick, and powers off.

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
    "gen: guest stopped: PowerOff",
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gen", required=True, help="a checkout of gen, with the kernel built")
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--seconds", type=int, default=60)
    args = ap.parse_args()
    out = subprocess.run(
        [sys.executable, os.path.join(args.gen, "tools", "qemu.py"), "--guest", os.path.abspath(args.bundle),
         "--seconds", str(args.seconds)],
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
    if missing:
        print("guest_boot: FAILED, missing:\n  " + "\n  ".join(missing))
        print("serial log:\n  " + "\n  ".join(out.splitlines()))
        return 1
    print("guest_boot: ok (" + next(l for l in out.splitlines() if "gen-guest: kernel" in l).split("gen-guest: ")[1] + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())

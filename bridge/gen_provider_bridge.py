#!/usr/bin/env python3
"""gen's external provider for Android: AppFunctions of real apps.

Speaks gen-provider/1 (docs/providers.md in gen) on a Unix socket, and
answers from an Android device or emulator reached with adb. Only the
packages given with --package are offered to gen.

  bridge/gen_provider_bridge.py --socket /tmp/provider.sock \\
      --package com.example.notes [--package ...] [--serial emulator-5554]

then run gen with that provider:

  tools/qemu.py --model fake --provider /tmp/provider.sock   (in gen)

Metadata is read once per connection, when gen asks for the list; each call
is one `cmd app_function execute-app-function` on the device.
"""

import argparse
import json
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from android import Adb, AdbError, Device  # noqa: E402

PROTOCOL = "gen-provider/1"
FUNCTION_NOT_FOUND = 1003
INVALID_ARGUMENT = 1001


class Bridge:
    def __init__(self, device, log=None):
        self.device = device
        self.functions = {}  # package -> ids it declares
        self.log = log or (lambda msg: print(f"bridge: {msg}", file=sys.stderr, flush=True))

    def answer(self, req):
        kind = req.get("type")
        try:
            if kind == "hello":
                if req.get("protocol") != PROTOCOL:
                    return {"type": "error", "error": f"this provider speaks {PROTOCOL} only"}
                return {"type": "hello", "protocol": PROTOCOL, "provider": "android-adb"}
            if kind == "list":
                return {"type": "list", "packages": self.list()}
            if kind == "execute":
                return {"type": "execute", "response": self.execute(req.get("request") or {})}
        except AdbError as e:
            self.log(str(e))
            return {"type": "error", "error": str(e)}
        return {"type": "error", "error": f"unknown request type {kind!r}"}

    def list(self):
        packages = []
        self.functions = {}
        for package in self.device.packages:
            try:
                doc = self.device.metadata(package)
            except AdbError as e:
                self.log(f"leaving out {package}: {e}")
                continue
            if not doc:
                self.log(f"leaving out {package}: it declares no AppFunctions")
                continue
            self.functions[package] = {f.get("id") for f in doc.get("appfunction", [])}
            packages.append({"packageName": package, "document": doc})
        return packages

    def execute(self, request):
        package = request.get("targetPackageName")
        function = request.get("functionIdentifier")
        parameters = request.get("parameters")
        # Only what was listed is reachable, whatever else is installed.
        if function not in self.functions.get(package, set()):
            return {"errorCode": FUNCTION_NOT_FOUND, "errorMessage": f"{package} offers no {function}"}
        if not isinstance(parameters, dict):
            return {"errorCode": INVALID_ARGUMENT, "errorMessage": "parameters must be an object"}
        return self.device.execute(package, function, parameters)


def serve(conn, bridge):
    f = conn.makefile("rwb")
    for line in f:
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = bridge.answer(req)
        reply["id"] = req.get("id")
        f.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
        f.flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--socket", required=True, help="Unix socket to listen on")
    ap.add_argument("--package", action="append", required=True, help="an app to offer; repeatable")
    ap.add_argument("--serial", help="adb device serial")
    ap.add_argument("--adb", default=os.environ.get("ADB", "adb"), help="the adb binary")
    args = ap.parse_args()

    bridge = Bridge(Device(Adb(args.adb, args.serial), args.package))
    if os.path.exists(args.socket):
        os.unlink(args.socket)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(args.socket)
    srv.listen(1)
    print(f"bridge: offering {', '.join(args.package)} on {args.socket}", flush=True)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                serve(conn, bridge)
            except OSError:
                pass


if __name__ == "__main__":
    main()

"""Reach AppFunctions on an Android device or emulator through adb.

Stage 1 of gen's external providers (docs/providers.md in gen): the bridge
runs on the host and drives the device with adb.

- Metadata comes from each APK itself (`pm path`, `adb pull`, then the
  `app_functions_v2.xml` asset), so it is exactly what the app ships.
- Calls go through the platform's shell command,
  `cmd app_function execute-app-function`, which executes the AppFunction
  the same way an agent's `AppFunctionManager.executeAppFunction` does.
"""

import json
import os
import re
import shlex
import subprocess
import tempfile

from metadata import from_apk

RETURN_VALUE = "androidAppfunctionsReturnValue"


class AdbError(Exception):
    pass


class Adb:
    def __init__(self, adb="adb", serial=None, timeout=25):
        self.base = [adb] + (["-s", serial] if serial else [])
        self.timeout = timeout

    def run(self, *args):
        try:
            done = subprocess.run(self.base + list(args), capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AdbError(f"adb {' '.join(args[:3])}: {e}") from e
        if done.returncode != 0:
            raise AdbError(f"adb {' '.join(args[:3])} failed: {(done.stderr or done.stdout).strip()[:200]}")
        return done.stdout

    def shell(self, *words):
        # adb joins its arguments with spaces and the device's shell splits
        # them again, so every word is quoted for that shell.
        return self.run("shell", " ".join(shlex.quote(w) for w in words))


class Device:
    """The apps on one device whose AppFunctions are offered to gen."""

    def __init__(self, adb, packages):
        self.adb = adb
        self.packages = list(packages)

    def metadata(self, package):
        """The app's AppFunctions metadata as JSON, or None if it has none."""
        out = self.adb.shell("pm", "path", package)
        paths = [l[len("package:"):].strip() for l in out.splitlines() if l.startswith("package:")]
        if not paths:
            raise AdbError(f"{package} is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            # The metadata asset is in the base APK, listed first.
            local = os.path.join(tmp, "base.apk")
            self.adb.run("pull", paths[0], local)
            return from_apk(local)

    def execute(self, package, function, parameters):
        """Run one AppFunction. Returns an ExecuteAppFunctionResponse or an
        AppFunctionException as gen-provider/1 expects."""
        out = self.adb.shell("cmd", "app_function", "execute-app-function",
                             "--package", package, "--function", function,
                             "--parameters", json.dumps(parameters, ensure_ascii=False))
        return parse_execute_output(out)


ERROR = re.compile(r"Error executing app function:\s*(-?\d+)\s*-?\s*(.*)", re.S)


def parse_execute_output(out):
    """Read what `cmd app_function execute-app-function` printed.

    Android 16 QPR1 prints "App function executed successfully.", then
    "Function return:" and the result document; later releases print the
    result as JSON. A failure is "Error executing app function: CODE - ...".
    The result document holds the value under androidAppfunctionsReturnValue.
    """
    m = ERROR.search(out)
    if m:
        message = m.group(2).strip().splitlines()[0] if m.group(2).strip() else ""
        return {"errorCode": int(m.group(1)), "errorMessage": message}
    text = out.split("Function return:", 1)[1] if "Function return:" in out else out
    text = text.strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise AdbError(f"no result in the output: {out.strip()[:200]}")
    try:
        value = json.loads(text[start:])
    except json.JSONDecodeError as e:
        raise AdbError(f"the result is not JSON ({e}): {text[:200]}") from e
    if isinstance(value, dict) and RETURN_VALUE in value:
        return {RETURN_VALUE: value[RETURN_VALUE]}
    if isinstance(value, dict) and not value:
        return {RETURN_VALUE: None}  # a function that returns nothing
    return {RETURN_VALUE: value}

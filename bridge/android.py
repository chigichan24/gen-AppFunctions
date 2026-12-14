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

    def run(self, *args, check=True):
        """adb's stdout. With check=False, also its exit status: a shell
        command that fails on the device makes adb exit non-zero."""
        try:
            done = subprocess.run(self.base + list(args), capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AdbError(f"adb {' '.join(args[:3])}: {e}") from e
        if not check:
            return done.returncode, done.stdout + done.stderr
        if done.returncode != 0:
            raise AdbError(f"adb {' '.join(args[:3])} failed: {(done.stderr or done.stdout).strip()[:200]}")
        return done.stdout

    def shell(self, *words, check=True):
        # adb joins its arguments with spaces and the device's shell splits
        # them again, so every word is quoted for that shell.
        return self.run("shell", " ".join(shlex.quote(w) for w in words), check=check)


class Device:
    """The apps on one device whose AppFunctions are offered to gen."""

    def __init__(self, adb, packages):
        self.adb = adb
        self.packages = list(packages)
        self.documents = {}  # package -> its metadata, as last read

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
            doc = from_apk(local)
        self.documents[package] = doc
        return doc

    def execute(self, package, function, parameters):
        """Run one AppFunction. Returns an ExecuteAppFunctionResponse or an
        AppFunctionException as gen-provider/1 expects."""
        status, out = self.adb.shell("cmd", "app_function", "execute-app-function",
                                "--package", package, "--function", function,
                                "--parameters", json.dumps(parameters, ensure_ascii=False), check=False)
        doc = self.documents.get(package) or {}
        response = next((f.get("response", {}).get("valueType") for f in doc.get("appfunction", [])
                         if f.get("id") == function), None)
        if status != 0 and not ERROR.search(out):
            raise AdbError(f"execute-app-function failed: {out.strip()[:200]}")
        return parse_execute_output(out, response, doc.get("AppFunctionComponentMetadataDocument"))


# What `cmd app_function execute-app-function` prints when the call fails
# (checked on Android 16 QPR2, CANARY build ZP11.251121.011):
#   Error executing app function: android.app.appfunctions.AppFunctionException: no note 1 (code 1500). See logcat for more details.
ERROR = re.compile(r"Error executing app function:\s*(?:android\.app\.appfunctions\.AppFunctionException:\s*)?"
                   r"(.*?)\s*\(code (-?\d+)\)", re.S)


def parse_execute_output(out, response=None, components=None):
    """Read what `cmd app_function execute-app-function` printed.

    On success it prints the result GenericDocument as JSON, where every
    property is an array, even a single value:
      {"androidAppfunctionsReturnValue": [{"id": [1], "title": ["milk"]}]}
    and "{}" for a function that returns nothing. gen-provider/1 wants plain
    values ({"id": 1, "title": "milk"}), so the document is unwrapped by the
    function's response type in its metadata (`response`, the valueType, and
    `components`, the AppFunctionComponentMetadataDocument it refers to).
    """
    m = ERROR.search(out)
    if m:
        return {"errorCode": int(m.group(2)), "errorMessage": m.group(1).strip()}
    text = out.strip()
    start = text.find("{")
    if start < 0:
        raise AdbError(f"no result in the output: {text[:200]}")
    try:
        doc = json.loads(text[start:])
    except json.JSONDecodeError as e:
        raise AdbError(f"the result is not JSON ({e}): {text[:200]}") from e
    if not isinstance(doc, dict):
        raise AdbError(f"the result is not a document: {text[:200]}")
    if RETURN_VALUE not in doc:
        return {RETURN_VALUE: None}  # a function that returns nothing
    types = {d.get("name"): d.get("dataTypeMetadata") for d in (components or {}).get("dataTypes", [])}
    return {RETURN_VALUE: Unwrap(types).field(doc[RETURN_VALUE], response)}


ARRAY, OBJECT, REFERENCE, ALL_OF = "10", "3", "11", "12"


class Unwrap:
    """A GenericDocument's arrays to plain values, by AppFunction data types.
    Where there is no type to go by, a one-element array is its element."""

    def __init__(self, types):
        self.types = types  # qualified name -> dataTypeMetadata
        self.depth = 0

    def field(self, values, dtype):
        """A property: the array a GenericDocument keeps every property in."""
        if not isinstance(values, list):
            return self.value(values, dtype)
        if dtype and dtype.get("type") == ARRAY:
            return [self.value(v, dtype.get("itemType")) for v in values]
        if dtype or len(values) <= 1:
            return self.value(values[0], dtype) if values else None
        return [self.value(v, None) for v in values]  # no type: keep the array

    def value(self, v, dtype):
        dtype = self.resolve(dtype)
        if not isinstance(v, dict):
            return v
        props = self.properties(dtype) if dtype else None
        return {k: self.field(x, props.get(k) if props is not None else None) for k, x in v.items()}

    def resolve(self, dtype, seen=()):
        while dtype and dtype.get("type") == REFERENCE:
            name = dtype.get("dataTypeReference")
            if name in seen:
                return None
            seen += (name,)
            dtype = self.types.get(name)
        return dtype

    def properties(self, dtype):
        out = {}
        for p in dtype.get("properties", []):
            out[p.get("name")] = p.get("dataTypeMetadata")
        for part in dtype.get("allOf", []):
            part = self.resolve(part)
            if part:
                out.update(self.properties(part))
        return out

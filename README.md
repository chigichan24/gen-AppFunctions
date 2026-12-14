# gen-AppFunctions

An optional **external provider** for [gen](https://github.com/chigichan24/gen):
it lets gen call the real [Android AppFunctions](https://developer.android.com/ai/appfunctions)
of existing apps, which run in an isolated Android guest, outside gen.

gen itself stays minimal and works without this repository. gen defines the
provider protocol, `gen-provider/1`, and checks its own side of it; see
[docs/providers.md](https://github.com/chigichan24/gen/blob/main/docs/providers.md)
in gen. This repository holds the Android side.

## What is here

| Path | What it is |
| --- | --- |
| `bridge/gen_provider_bridge.py` | The provider. It speaks `gen-provider/1` on a Unix socket and answers from an Android device or emulator through adb |
| `bridge/android.py` | How the bridge reaches the device: metadata from each APK's `app_functions_v2.xml` asset, calls through `cmd app_function execute-app-function` |
| `bridge/metadata.py` | AppFunctions XML to the JSON form gen reads (the same conversion as gen's) |
| `tests/` | Checks that need no device: a fake adb with one notes app, gen's own provider checker, and gen's kernel booting against the bridge |

This is stage 1 of the plan in gen's `docs/providers.md`: the bridge runs on
the host and the guest is an Android emulator. Later stages move the bridge
into the guest, then run the guest under gen's own hypervisor. The protocol
stays the same.

## Running it

Needs Python 3 and `adb`, and a device or emulator whose platform has the
`app_function` shell service (`adb shell cmd app_function help` must not say
"Can't find service"). Only the packages you name are offered to gen.

```sh
bridge/gen_provider_bridge.py --socket /tmp/provider.sock --package com.example.notes

# in a checkout of gen
tools/provider_check.py --socket /tmp/provider.sock   # check the bridge
tools/qemu.py --model fake --provider /tmp/provider.sock --interactive
```

## Checking it

```sh
tests/run_tests.py --gen ../gen            # unit tests and gen's provider checker
tests/run_tests.py --gen ../gen --kernel   # also boot gen's kernel (Rust, QEMU)
```

CI runs both on every push (`.github/workflows/check.yml`).

## Not verified yet

The tests use a fake adb. Against a real device, two things are still
guesses, written down so they get checked first:

- The output of `execute-app-function`. Android 16 QPR1 prints
  `Function return:` and then the result document; newer releases are
  documented to print JSON. The bridge accepts both, and reads the value
  under `androidAppfunctionsReturnValue` if the document has it.
- That an app's metadata is the `assets/app_functions_v2.xml` asset, as the
  `android.app.appfunctions.v2` property in androidx's own test manifest
  names it. An app that names another file is left out for now.

## License

Apache License 2.0. See [LICENSE](LICENSE).

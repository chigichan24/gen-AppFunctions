# gen-AppFunctions

An optional **external provider** for [gen](https://github.com/chigichan24/gen):
it lets gen call the real [Android AppFunctions](https://developer.android.com/ai/appfunctions)
of existing APKs, which run inside an isolated Android guest.

gen itself stays minimal and works without this repository. gen defines the
provider protocol (`gen-provider/1`, see `docs/providers.md` in gen); this
repository holds everything on the Android side of it:

- the bridge that answers the protocol by listing and executing AppFunctions
  in the guest,
- the guest image and its build setup.

Status: work in progress.

# Filegnos distribution for SMoA

The pure-Python wheel in this directory comes from the
[Filegnos](https://github.com/chirale/filegnos) 0.2.0 source tree. It contains
the package sources, Apache 2.0 license, notice and original MIT attribution.
Keep the command catalog, index queries and filesystem searches in Filegnos.

The Temporal experiment does not install or manage Filegnos. Install the client
and start its local index service explicitly before real runs or inventory.
When a compatible external client lacks the inventory helpers,
`filegnos_support` uses the wheel's `engine_catalog` and `engine_scan` modules
under a private import name. It leaves the user's installed client untouched.

## Update the pin

1. Test the Filegnos checkout and build a wheel from a clean source tree.
   The 0.2.0 build used setuptools 83.0.0 and a fixed timestamp.
   From the SMoA root, run the following commands.

   ```sh
   SOURCE_DATE_EPOCH=1704067200 uv build --wheel --out-dir "$PWD/filegnos_support" ../filegnos
   shasum -a 256 filegnos_support/filegnos-0.2.0-py3-none-any.whl
   ```

2. Check the wheel content against the tested source tree. Update the filename
   and digest in `filegnos_support/__init__.py`, retaining one wheel. Keep it in
   the package data so the read-only compatibility adapter works after install.
3. Run `test.test_temporal_catalog` against the installed wheel and the inventory
   adapter tests against pre-`engines` API v1 services while retaining that support.

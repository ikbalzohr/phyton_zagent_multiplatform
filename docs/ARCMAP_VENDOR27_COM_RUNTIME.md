# ArcMap Desktop 10.6.1 COM runtime

The Desktop add-in runs in the external ArcGIS Python 2.7 x86 process.
The MCP server's Python 3.11 runtime is not the COM dependency target.
The bridge already calls site.addsitedir(engine/vendor27); a missing directory
previously left Stage 3 layout without win32com.client and comtypes.client.

Build the private vendor tree using the tracked lock and the verified upstream
wheels (PyPI pywin32 228 cp27-cp27m-win32; comtypes 1.2.1 py2.py3-none-any).
Do not pip-install these into shared ArcGIS Python, execute pywin32 postinstall,
register COM classes, or copy a vendor directory from a different installation.

With an explicit modern Python 3.11 executable and wheelhouse:

    python -m pip download --only-binary=:all: --no-deps --require-hashes --platform win32 --python-version 27 --implementation cp --abi cp27m -r packaging/scripts/arcmap-vendor27.requirements.lock --dest <wheelhouse>

    packaging/scripts/Build-ArcMapVendor27.ps1 -BootstrapPython <Python311.exe> -Wheelhouse <wheelhouse> -OutputRoot packaging/runtime/arcmap-vendor27

The portable-runtime build invokes the same builder. It installs the two
locked wheels offline, without compilation, and patches exactly two files in
the disposable private comtypes candidate. Python 2 requires GUID.__nonzero__
for NULL GUID truthiness. The code generator also needs ASCII-safe docstrings
when reading Unicode descriptions from the ArcObjects type libraries.
The patch checks the original wheel RECORD and exact source anchors, updates
the affected RECORD hashes, and preserves package metadata/licenses.
The validator checks the ABI, inventory hashes, compatibility revision and
absence of generated wrapper/bytecode caches. Existing vendor trees are not
silently overwritten; back up an obsolete tree and rebuild in a new location.

Build-ProductionPayload now requires the validated runtime/arcmap-vendor27
directory and copies it to agents/arcmap/engine/vendor27, validating the
staged copy again. This closes the previous warning-only packaging gap.

## Acceptance

Copy the built vendor tree to a new disposable directory outside the repository
and run the actual ArcGIS Desktop 10.6.1 Python 2.7 x86 executable:

    <ArcGISPython.exe> -B packaging/scripts/Test-ArcMapVendor27.py <disposable-vendor-copy>

The test checks package origin, both native DLLs, GUID truthiness, Unicode
docstring generation and real esriFramework/esriArcMapUI/esriCarto type library
generation. The generated wrappers are not included in the payload.

6 December 2026: unpatched comtypes 1.2.1 imported successfully but GetModule
failed with E_INVALIDARG for a NULL record GUID. Fixing GUID truthiness exposed
an ASCII UnicodeEncodeError. The final patched wheel tree passed all imports
and generation of IApplication, IMxDocument, IPageLayout, IPage and
IMapSurroundFrame on ArcGIS 10.6.1 / CPython 2.7.14 x86. No CURRENT document,
global site-packages, registry or other Zagent installation was modified.
Live AppRef attachment and actual layout operations remain separate acceptance
gates after target-only deployment and a normal ArcMap Desktop restart.

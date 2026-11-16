# PP private MI adapter

Build once, then reuse the installed artifact for every Renode board session:

```powershell
python scripts/build_mi_adapter.py --work E:/pp-mi-build --cache E:/pp-mi-downloads
```

The Windows x64 builder checks the pinned MIEngine revision, both source
patches, normalized patched sources, SDK archive and extracted SDK files, and
ILAsm archive/files. It builds the upstream Unix solution (also supported on
Windows), then publishes a self-contained adapter. NuGet restore still uses
nuget.org; this is a pinned source/build procedure, not a claim of identical
Microsoft release binaries or a completely offline dependency lock.

`windows-build.patch` uses modern ILAsm without the optional Win32 resource
import. `access-v1.patch` carries data access through a typed request interface,
selects plain/read/access GDB watches, handles their distinct MI responses and
stop events, replaces changed access modes, and emits actual registered DAP
breakpoint IDs and reasons. Numeric addresses retain their upstream meaning.
Unsupported data conditions/hit counts are rejected before changing bindings.
Function conditions/hit counts remain an upstream limitation and PP rejects
them in its shared tools.

Generated payloads live in `vscode/debugAdapters/pp-mi/<content-key>/`, outside
Git. Each has a complete file/hash manifest. `active.json` selects the next
launch; a prepared launch retains its exact manifest selection. PP verifies
the payload before preparation completes and again before starting it. A
corrupt handoff releases its prepared simulator immediately. This adds the
`pp-twin-mi` debugger type; Microsoft's installed `cppdbg` adapter is untouched.
The existing cppdbg path remains available when no private selection exists,
and explicit QEMU selections keep that path. A corrupt selected adapter fails
with an error instead of silently losing features.

The native C0 acceptance uses the shared PP tools and target-breakpoint view
commands, real Renode CPU reads/stores and independent ELF source locations.
It checks access-mode replacement, rejected edits and resynchronization,
manual breakpoint preservation, removal, pause, step, restart, reconnect,
controlled mutation, and owned Renode/HTTP loss during launch and pending reads.
See `models/evidence/jh01-debug-private-mi-2026-11-16.json` for hashed receipts,
retained failed attempts and the qualified word-access boundary.

Release integration remains pending: wire this builder into `build_vsix.py`,
finish its dependency licence inventory, and package only the selected payload.
Do not interpret this local-build checkpoint as a published VSIX. Wider watch
sizes/ranges, all adapter modes and full UI/real-model chat qualification also
remain work. No build or staging should run while native qualification is live.

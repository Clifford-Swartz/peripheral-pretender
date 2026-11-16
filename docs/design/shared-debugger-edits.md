# Shared function breakpoints and state edits

`workspace_debug_add_function_breakpoint` adds a VS Code `FunctionBreakpoint`.
The manual UI and chat retain the same breakpoint object. Listing reports its
kind, function name and each live session's pending/verified adapter binding.
Source and function request groups have separate versions, so an old response
cannot verify a newer request or overwrite another group's bindings. Removal
targets one UI ID. Continue refuses unverified assistant-created source or
function breakpoints; a verified binding still requires an observed hit.
Explicitly unsupported function/conditional/hit-count capabilities are refused
before adding the requested breakpoint.

`workspace_debug_set_variable` requires a previously inspected name in a known
variable reference. `workspace_debug_set_expression` requires an expression
already evaluated in the selected frame. Both require the current stopped
session and stop ID, adapter support and a bounded value expression. Neither
accepts debugger console commands. Responses describe the requested backend
operation and require readback; acceptance alone does not establish the value.

The native C++ adapter rejected a displayed register named `r12` through
`setVariable`. For cppdbg register scopes, PP instead uses the advertised
`setExpression` operation with the inspected literal register name prefixed by
`$` and its known frame. The response explicitly reports this register bridge.
Ordinary variables keep the direct `setVariable` path, and the MPLAB adapter
keeps its own register-write operation. This rule is adapter/scoped-variable
behavior, not a PIC32CM model adjustment. The C0 audit exercises R12 in the
innermost main frame; it does not qualify every register class or outer frame.

Writes invalidate prior frame, scope, variable and evaluated-expression handles
without inventing a CPU stop. DAP mutations from the manual UI also make the
session busy until outstanding writes finish and invalidate inspection state.
Read responses and snapshots spanning a mutation are discarded. Dynamic adapter
capability and invalidation events are respected. Chat may retry a failed handle
precondition only after matching session/stop/frame/name readback restores that
precondition; unrelated reads and unchanged backend failures remain blocked.

The native `board-debug --debug-capabilities functions|writes|all` procedure
launches fresh sessions on the selected targets after the paired boot and core
debugger checks. The reviewed exact C0 fixture changes R12 and a known RAM
variable, verifies both actual readback and restoration, and resumes only after
restoration. cppdbg also exercises direct RAM `setVariable` through a one-element
array lvalue at the same checked address. RAM bounds come from the exact device
descriptor; a returned adapter memory reference takes precedence over a pointer
expression when locating that variable. The function check requires a verified `boardboot_checkpoint`
binding and a new stop at that function, then removes only its own breakpoint
and proves disabled manual source/function fixtures survived.

```powershell
python scripts/run_hardware_recovery_test.py --code <Code.exe> --workspace E:\pp-debug-acceptance\p --serial MC020093005RYN000804 --device PIC32CM5164JH01048 --suite board-debug --debug-target both --debug-capabilities all --report <fresh-report.json> --timeout 600
```

Use the prepared fixture and optional rebuild/evidence resume described in the
[shared debugger procedure](renode-debugger.md). Register/RAM restoration and
final known-firmware/probe cleanup are mandatory. Conditional/hit-count and
instruction/data acceptance use the separate [deterministic fixture and target
breakpoint procedure](target-breakpoints.md). Their evidence scopes and remaining
adapter gaps stay separate from the function/edit record below.

The [exact C0 edits record](../../models/evidence/jh01-debug-edits-2026-11-15.json)
retains both targets' binding/hit evidence, before/after/restored values,
implementation hashes, raw acceptance results and final board cleanup.

References: [VS Code FunctionBreakpoint API](https://code.visualstudio.com/api/references/vscode-api#FunctionBreakpoint),
[GDB register expressions](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Registers.html),
[MIEngine setExpression implementation](https://github.com/microsoft/MIEngine/blob/main/src/OpenDebugAD7/AD7DebugSession.cs).

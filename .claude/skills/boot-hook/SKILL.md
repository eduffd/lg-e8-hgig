---
name: boot-hook
description: Check the LG E8 boot hook's fail-safe apply contract with a TLA+ model when a change touches startup.sh, the .apply-pending or .disabled markers, UI bind mounts, the tvservice live-patch path, or its failure handling.
---

# Boot hook fail-safe apply

Use this skill before changing or reviewing `startup.sh`, `tvservice_inject.py`'s failure behavior, the `.apply-pending`/`.disabled` marker handling, UI bind mount setup or rollback, or the hook's calls to `initctl`/`luna-send`. It checks whether a boot hook run can leave the television half-applied, half-reverted, frozen, or retried after an interrupted apply.

The model is `BootHook.tla` with `BootHook.cfg`. The runner is `check.py`. It needs Java 11 or later and Python 3. The first run downloads `tla2tools` 1.7.4 into `~/.cache/lg-e8-formal/` and verifies its pinned SHA-256. Set `TLA2TOOLS` to a local `tla2tools-1.7.4.jar` or `JAVA` to a Java binary to override discovery.

## The property

A finished hook run must leave the television either fully applied or fully stock, an interrupted apply must disable the hook instead of re-running, and `.disabled` must be final.

The model checks five invariants:

- `ExitAllOrNothing`: when `startup.sh` exits, either all six settings files are bind-mounted and tvservice is live-patched and responsive, or none are bind-mounted and tvservice is stock and responsive. Harm: a half-applied TV shows HGIG in Settings while tvservice cannot execute it, or runs a patched tvservice with stock settings and the hook disabled.
- `InterruptedNoReapply`: after a run crashes or loses power while an apply is active, a later run must not begin applying again; it must disable or reach an already-active state first. Harm: a crash during failure cleanup bypasses `.disabled`, so the hook retries on every boot and can loop on the same failure.
- `TvserviceResponsiveOnExit`: a finished run must not leave tvservice stopped by a failed live patch. Harm: a frozen tvservice breaks HDMI and video until reboot.
- `NoPartialPatchOnExit`: a finished run must not leave tvservice memory partially patched. Harm: a mapped cave and partly written sites leave HDR state undefined and block later patch attempts in the same tvservice process.
- `DisabledFinality`: once `.disabled` exists, no later run binds settings files, writes `.apply-pending`, or patches tvservice. Harm: a manual or automatic disable is ignored and the hook applies again on a later boot.

`TvserviceResponsiveOnExit` and `NoPartialPatchOnExit` are implied by `ExitAllOrNothing`; they are separate invariants so TLC reports each failure class with its own shortest path.

## Run the check

From the repository root:

```sh
python3 .claude/skills/boot-hook/check.py
```

Exit status `0` means every invariant holds. A nonzero status means TLC found an invariant violation or could not check the model. On the current code the check exits nonzero because of the findings below.

Read the result with the pstack `/statechart` skill. Copy `BootHook.tla` and `BootHook.cfg` to a scratch directory outside the repository and point `/statechart` at that copy so its output stays out of the checkout. It shows each invariant violation as a shortest path in plain words; when all rules hold it draws the state graph. Do not act on a raw TLC trace without reading it through `/statechart` and replaying it against the code.

## Coverage record

Sync commit: `fce72def88dc92b454800947cf49b419569a6f33`.

| Model action or definition | Code it describes |
| --- | --- |
| `Start` | `startup.sh:200-217`: base directory check, `.disabled` guard at line 207, `initctl`/`luna-send`/`python2` availability at lines 209-211, call to `active_complete` at line 213. |
| `ActiveCheck` | `startup.sh:180-186` and `213-217`: `active_complete` requires `load_manifest`, `BIN` exists, `ui_pair_ok_all`, and `patch_check`. The model represents this as `mounted=UI_FILES` and `tvstate="live"`. |
| `PendingCheck` | `startup.sh:219-221`: an existing `$PENDING` calls `finish_disabled "previous boot did not finish"`, which calls `unbind_ui` at line 28, writes and syncs `$DISABLED` at lines 29-30, then removes `$PENDING` at line 31. |
| `MarkPending` from `pc="validate"` | `startup.sh:223-254`: manifest existence/reload, required-file checks, `chmod`, TVservice SHA-256 check (assumed to pass), then `$PENDING` write and `sync`. |
| `CaptureFg` | `startup.sh:256-257`: capture the original foreground app. |
| `BindStep`, `BindFinished` | `startup.sh:92-100`, `148-154`, `259-262`: `bind_file` loop over the six `ui` manifest entries, including an existing-bound skip and a failed bind calling `finish_disabled`, which unbinds them. |
| `PatchStep` | `startup.sh:264-269` and `tvservice_inject.py`: `ensure_patch` at `366-420`, `stop_process` at `272-279`, `attach` at `282-298`, `call_function` at `311-347`. Outcomes map to the failure classes listed under assumptions. |
| `RestartSettings` | `startup.sh:271-273`: `initctl restart SettingsService` and its `luna_until` wait. |
| `RestartSam` | `startup.sh:275-277`: `initctl restart sam` and its `luna_until` wait. |
| `RestoreAndSleep` | `startup.sh:279-282`: `restore_foreground` and `sleep 2`. |
| `FinalCheck` | `startup.sh:283-286`: second `patch_check`, then `finish_disabled` (which unbinds) or `finish_ok`. |
| `UnbindStep`, `UnbindFinished` | `startup.sh:102-105`, `156-161`: `unbind_ui`/`unbind_file` over the six `ui` entries, called by `finish_disabled`. |
| `FDWriteDisabled`, `FDSyncDisabled`, `FDRmPending`, `FDSyncDone` | `startup.sh:27-35`: `finish_disabled` calls `unbind_ui` (28), creates `$DISABLED` (29), syncs (30), removes `$PENDING` (31), syncs (32), logs (33), exits (34). |
| `FinishOkRm`, `FinishOkDone` | `startup.sh:37-42`: `finish_ok` removes `$PENDING` (38), syncs (39), logs (40), exits (41). |
| `Crash` | A kill, signal, or power loss between any two commands. Effects of already completed commands remain; bind mounts and tvservice memory remain until reboot. |
| `Reboot` | A TV reboot clears bind mounts and tvservice memory (`mounted={}`, `tvstate="none"`, `tvok=TRUE`) and keeps `$PENDING` and `$DISABLED`. |
| `Rerun` | A second invocation in the same boot without a reboot; bind mounts and tvservice memory survive. `e8_hgig.py:357-360` runs `startup.sh` directly, and an operator can rerun it manually. |
| Disabled guard | `startup.sh:207`, checked before `active_complete` and before any apply step. |

## Assumptions and bounds

- Manifest and installed files are valid: the model assumes the manifest has one `tvservice` and six unique `ui` entries, required files exist, and the tvservice SHA-256 check passes. Invalid-manifest, missing-file, and hash-mismatch exit branches are not modeled; they exit before writing `.apply-pending` and before changing mounts or the patch.
- `tvservice` starts before the hook and is not restarted or killed by another actor; only the modeled reboot resets it.
- `patch_check`/`check_state` is represented by `tvstate="live"`. `active_complete` treats all six mounted files plus a live patch state as active.
- `tvservice_inject.py` is abstracted to observable outcomes of `ensure_patch`: success (`tvstate="live"`, `tvok=TRUE`), clean failure (`"none"`, `TRUE`), partial failure (`"partial"`, `TRUE`), and stopped failure (`"none"`, `FALSE`). The ptrace, mmap, memory-write, and call internals are not modeled.
- Bind mounts succeed or fail atomically; `umount` is assumed to succeed when called. The code ignores an `umount` failure in `unbind_file`, which could leave a mount active; that case is not modeled.
- Log rotation, `luna_until` retries and liveness, foreground restoration logic, and wall-clock sleeps are omitted except as places where a crash can occur.
- File writes are treated as durable once the modeled command completes. A power loss between a file write and its `sync` is not distinguished.

The model has no size bound; TLC explores all reachable states. The current model reaches 781 distinct states in under a second.

## Baseline findings at the sync commit

At `fce72def88dc92b454800947cf49b419569a6f33`, `DisabledFinality` and `InterruptedNoReapply` hold. `ExitAllOrNothing`, `TvserviceResponsiveOnExit`, and `NoPartialPatchOnExit` fail. Running `check.py` exits 12 and reports `ExitAllOrNothing` first (937 states generated, 515 distinct states found). `/statechart` gives shortest paths of 24 steps for each of the three failing invariants. Issue #11 is fixed: `finish_disabled` writes and syncs `.disabled` before removing `.apply-pending`.

### 1. `TvserviceResponsiveOnExit`: a failed attach leaves tvservice stopped

Shortest path in code terms: after all UI files are bound, `python2 tvservice_inject.py ensure` fails inside `attach`. `startup.sh:265-268` calls `finish_disabled`, which unbinds the UI files and disables the hook, leaving tvservice stopped.

Root cause: `stop_process` (`tvservice_inject.py:272-279`) sends `SIGSTOP` before its timeout check. `attach` (`tvservice_inject.py:282-298`) calls `stop_process` and `ptrace(PTRACE_ATTACH)` at lines 283-284 outside its cleanup `try`. `ensure_patch` calls `attach` at line 372 before its `try/finally` detach at lines 373 and 414-415. A `stop_process` timeout or a `PTRACE_ATTACH` failure raises with no `SIGCONT`. Tracked in issue #12.

### 2. `NoPartialPatchOnExit` and `ExitAllOrNothing`: a failed live patch leaves tvservice partly patched

Shortest path in code terms: after all UI files are bound, `ensure_patch` maps the cave and patches the four sites, then a `call_function` call raises. `startup.sh:265-268` calls `finish_disabled`, which unbinds the UI files and disables the hook, but the cave mapping and new site bytes remain in tvservice memory. The same partial state breaks `ExitAllOrNothing` because the settings mounts are gone while tvservice is neither stock nor live-patched.

Root cause: in `tvservice_inject.py:397-415`, `write_mem` at line 403 can partially write and raise before `written.append` at line 404, and rollback at lines 407-413 swallows restore failures. The anonymous cave mapping from lines 381-396 is never unmapped on failure, and `ranges_overlap` at lines 375-376 blocks a later attempt in the same process. The calls loop at lines 416-417 and the final `check_state` at line 418 run outside the rollback `try`, so a call or verification failure leaves the cave and sites patched. Tracked in issue #13.

Findings 1 and 2 have direct failure paths with no crash or rerun.

## Tell a model error from a code finding

- A model error is a path containing an action or guard that no longer matches the code, an outcome the code cannot produce, or a step order the script does not have. Compare the trace to the coverage table and update `BootHook.tla`, not the code.
- A code finding is a trace whose steps all exist in `startup.sh` and `tvservice_inject.py`. Replay `startup.sh` paths with the fake-TV harness in `tests/test_startup.py`; replay `tvservice_inject.py` paths by stubbing its helpers in Python, since real ptrace and `/proc` are unavailable off a rooted TV. If a finding cannot be reproduced in the code, treat the model as wrong until proven otherwise.
- Do not touch a TV or open SSH sessions to check these paths.

## When a change touches the verified code

Check drift against the sync commit:

```sh
git diff fce72def88dc92b454800947cf49b419569a6f33 -- startup.sh tvservice_inject.py tv_model.py e8_hgig.py
```

If the diff is empty, the model still describes the covered code. If it is not empty, and you are not updating the model as part of this change, use the pstack `/maintain-formal-verification-skill` skill to bring the verification back in line before relying on it. When updating it yourself:

- Update the matching actions in `BootHook.tla` so guards, order, marker operations, and failure outcomes describe the code as it is now. Keep `.apply-pending`/`.disabled` ordering, unbind calls, bind/patch/restart order, and the disabled guard visible in the model.
- If `tvservice_inject.py` now guarantees cleanup and resumed execution on every failure, remove the `PatchStep` failure alternatives that no longer exist; only remove them when the code actually enforces that guarantee.
- If the UI artifact count or manifest shape in `tv_model.py` changes, update `UI_FILES` and the manifest assumptions.
- Run `check.py`; read the result with `/statechart`; then replay any unexpected violation against the code.
- Move the sync commit in this file forward only after confirming the model describes the code at the new commit and rerunning the check. Record the new check result.

Never weaken an invariant or delete a failure branch just to make the check pass. Change a rule only when the intended behavior changes and the operator agrees; explain the new rule and its harm in plain words. When all findings are fixed and the model still describes the code, `check.py` exits 0 and `/statechart` draws the state graph.

## Not covered

The model does not cover the TV hardware, the ARM patch bytes, the ptrace/mmap implementation details, `load_manifest` parsing edge cases, `e8_hgig.py` SSH install and verify logic, or whether SettingsService, SAM, and the foreground app are restored as intended. Existing tests and CI cover the manifest parser, artifact table, and patch helpers. Real-TV install and reboot checks remain hardware-gated.

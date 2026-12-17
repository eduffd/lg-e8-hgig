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

Sync commit: `ce72fa71dd57dd09a0c79810dfb38f7c36ec2729`.

| Model action or definition | Code it describes |
| --- | --- |
| `Start` | `startup.sh:198-215`: base directory check, `.disabled` guard at line 205, `initctl`/`luna-send`/`python2` availability at lines 207-209, call to `active_complete` at line 211. |
| `ActiveCheck` | `startup.sh:178-184` and `211-215`: `active_complete` requires `load_manifest`, `BIN` exists, `ui_pair_ok_all`, and `patch_check`. The model represents this as `mounted=UI_FILES` and `tvstate="live"`. |
| `PendingCheck` | `startup.sh:217-219`: an existing `$PENDING` calls `finish_disabled "previous boot did not finish"`. |
| `MarkPending` from `pc="validate"` | `startup.sh:221-252`: manifest existence/reload, required-file checks, `chmod`, TVservice SHA-256 check (assumed to pass), then `$PENDING` write and `sync`. |
| `CaptureFg` | `startup.sh:254-255`: capture the original foreground app. |
| `BindStep`, `BindFinished` | `startup.sh:90-98`, `146-152`, `257-261`: `bind_file` loop over the six `ui` manifest entries, including an existing-bound skip and a failed bind jumping to `unbind_ui`. |
| `PatchStep` | `startup.sh:263-269` and `tvservice_inject.py`: `ensure_patch` at `350-420`, `stop_process` at `272-279`, `attach` at `282-298`, `call_function` at `311-347`. Outcomes map to the failure classes listed under assumptions. |
| `RestartSettings` | `startup.sh:271-273`: `initctl restart SettingsService` and its `luna_until` wait. |
| `RestartSam` | `startup.sh:275-277`: `initctl restart sam` and its `luna_until` wait. |
| `RestoreAndSleep` | `startup.sh:279-282`: `restore_foreground` and `sleep 2`. |
| `FinalCheck` | `startup.sh:283-287`: second `patch_check`, then `unbind_ui` or `finish_ok`. |
| `UnbindStep`, `UnbindFinished` | `startup.sh:100-103`, `154-159`: `unbind_ui`/`unbind_file` over the six `ui` entries. |
| `FDRmPending`, `FDWriteDisabled`, `FDSyncDone` | `startup.sh:27-33`: `finish_disabled` removes `$PENDING` (28), creates `$DISABLED` (29), syncs (30), logs (31), exits (32). |
| `FinishOkRm`, `FinishOkDone` | `startup.sh:35-40`: `finish_ok` removes `$PENDING` (36), syncs (37), logs (38), exits (39). |
| `Crash` | A kill, signal, or power loss between any two commands. Effects of already completed commands remain; bind mounts and tvservice memory remain until reboot. |
| `Reboot` | A TV reboot clears bind mounts and tvservice memory (`mounted={}`, `tvstate="none"`, `tvok=TRUE`) and keeps `$PENDING` and `$DISABLED`. |
| `Rerun` | A second invocation in the same boot without a reboot; bind mounts and tvservice memory survive. `e8_hgig.py:357-360` runs `startup.sh` directly, and an operator can rerun it manually. |
| Disabled guard | `startup.sh:205`, checked before `active_complete` and before any apply step. |

## Assumptions and bounds

- Manifest and installed files are valid: the model assumes the manifest has one `tvservice` and six unique `ui` entries, required files exist, and the tvservice SHA-256 check passes. Invalid-manifest, missing-file, and hash-mismatch exit branches are not modeled; they exit before writing `.apply-pending` and before changing mounts or the patch.
- `tvservice` starts before the hook and is not restarted or killed by another actor; only the modeled reboot resets it.
- `patch_check`/`check_state` is represented by `tvstate="live"`. `active_complete` treats all six mounted files plus a live patch state as active.
- `tvservice_inject.py` is abstracted to observable outcomes of `ensure_patch`: success (`tvstate="live"`, `tvok=TRUE`), clean failure (`"none"`, `TRUE`), partial failure (`"partial"`, `TRUE`), and stopped failure (`"none"`, `FALSE`). The ptrace, mmap, memory-write, and call internals are not modeled.
- Bind mounts succeed or fail atomically; `umount` is assumed to succeed when called. The code ignores an `umount` failure in `unbind_file`, which could leave a mount active; that case is not modeled.
- Log rotation, `luna_until` retries and liveness, foreground restoration logic, and wall-clock sleeps are omitted except as places where a crash can occur.
- File writes are treated as durable once the modeled command completes. A power loss between a file write and its `sync` is not distinguished.

The model has no size bound; TLC explores all reachable states. The current model reaches 10,090 distinct states in under a second.

## Baseline findings at the sync commit

At `ce72fa71dd57dd09a0c79810dfb38f7c36ec2729`, `DisabledFinality` holds. The other four invariants fail.

### 1. `ExitAllOrNothing`: interrupted run leaves UI bind mounts active while disabling

Shortest path in code terms:

1. The hook writes `.apply-pending`, then begins `bind_ui` and bind-mounts the first settings file.
2. The hook process is killed or exits mid-bind.
3. The hook runs again in the same boot (installer direct apply or manual rerun).
4. `active_complete` is false; `$PENDING` exists, so `startup.sh:217-219` calls `finish_disabled "previous boot did not finish"`.
5. `finish_disabled` removes `.apply-pending`, creates `.disabled`, and exits without calling `unbind_ui`. The UI file stays bind-mounted while tvservice is unpatched.

Root cause: `startup.sh:217-219` calls `finish_disabled` without unbinding UI mounts; `finish_disabled` (`startup.sh:27-33`) does not unbind them either.

### 2. `InterruptedNoReapply`: crash between removing `.apply-pending` and creating `.disabled` loses the boot-loop guard

Shortest path in code terms:

1. An apply reaches a failure branch and calls `finish_disabled`.
2. `startup.sh:28` removes `$PENDING`; the process is killed (or crashes) before `startup.sh:29` creates `$DISABLED`.
3. A later run sees both markers absent. `active_complete` is false and `$PENDING` is absent, so the hook proceeds through validation and writes `.apply-pending` again instead of disabling.

Root cause: `finish_disabled` removes `$PENDING` before writing `$DISABLED` (`startup.sh:28-29`). On a power loss, whether the unsynced removal survives depends on the filesystem; the model treats completed commands as durable and does not model the sync window.

### 3. `TvserviceResponsiveOnExit`: a failed attach leaves tvservice stopped

Shortest path in code terms: after all UI files are bound, `python2 tvservice_inject.py ensure` fails inside `attach`, then `startup.sh:264-268` unbinds the UI files and disables the hook, leaving tvservice stopped.

Root cause: `stop_process` (`tvservice_inject.py:272-279`) sends `SIGSTOP` before its timeout check, and `attach` (`tvservice_inject.py:282-298`) calls `stop_process` and `ptrace(PTRACE_ATTACH)` at lines 283-284 outside its cleanup `try`. `ensure_patch` calls `attach` at line 372 before its `try/finally` detach at lines 373 and 414-415. A `stop_process` timeout or a `PTRACE_ATTACH` failure raises with no `SIGCONT`.

### 4. `NoPartialPatchOnExit`: a failed live patch leaves tvservice partly patched

Shortest path in code terms: after all UI files are bound, `ensure_patch` maps the cave and patches the four sites, then a `call_function` call raises; `startup.sh:264-268` unbinds the UI files and disables the hook, but the cave mapping and new site bytes remain in tvservice memory.

Root cause: in `tvservice_inject.py:397-415`, `write_mem` at line 403 can partially write and raise before `written.append` at line 404, and rollback at lines 407-413 swallows restore failures. The anonymous cave mapping from lines 381-396 is never unmapped on failure, and `ranges_overlap` at lines 375-376 blocks a later attempt in the same process. The calls loop at lines 416-417 and the final `check_state` at line 418 run outside the rollback `try`, so a call or verification failure leaves the cave and sites patched.

The TLC shortest paths for findings 3 and 4 include the finding-1 crash/rerun because that path is shorter. Both also have direct paths without a rerun: six binds, a failing `PatchStep`, six unbinds, `finish_disabled`, and exit.

## Tell a model error from a code finding

- A model error is a path containing an action or guard that no longer matches the code, an outcome the code cannot produce, or a step order the script does not have. Compare the trace to the coverage table and update `BootHook.tla`, not the code.
- A code finding is a trace whose steps all exist in `startup.sh` and `tvservice_inject.py`. Replay `startup.sh` paths with the fake-TV harness in `tests/test_startup.py`; replay `tvservice_inject.py` paths by stubbing its helpers in Python, since real ptrace and `/proc` are unavailable off a rooted TV. If a finding cannot be reproduced in the code, treat the model as wrong until proven otherwise.
- Do not touch a TV or open SSH sessions to check these paths.

## When a change touches the verified code

Check drift against the sync commit:

```sh
git diff ce72fa71dd57dd09a0c79810dfb38f7c36ec2729 -- startup.sh tvservice_inject.py tv_model.py e8_hgig.py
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

# Boot hook fail-safe

The boot hook must leave the TV either stock or fully applied. On a live-patch failure or an interrupted previous boot it unbinds UI files, writes `.disabled`, and clears `.apply-pending`. Missing or invalid manifests log and exit without changing mounts or markers. An existing `.disabled` makes the hook a no-op.

## Sub-features

- `fail-patch` unbinds all bound UI files, writes `.disabled`, clears `.apply-pending`, and leaves tvservice stock when live patching fails.
- `fail-pending` unbinds stale UI mounts, writes `.disabled`, and clears `.apply-pending` when a previous boot did not finish.
- `fail-manifest` logs and exits safely for a missing or invalid manifest without binding files, patching, or writing markers.
- `fail-disabled` exits after logging `start` when `.disabled` already exists.

## How to get to it (user POV)

- The TV boots and runs `/var/lib/webosbrew/init.d/60-lg-e8-hgig` while `.apply-pending` is left from an interrupted apply.
- The installer's immediate apply runs `/home/root/lg-e8-hgig/startup.sh` and the live-patch step fails.
- A manifest is missing, truncated, uses CRLF, or has the wrong entries.
- A previous failure or crash wrote `.disabled`.

## Driving it with tvctl

Preconditions:

- Each journey uses its own fresh scenario instance and requires `doctor: ok`.
- The fake tvservice starts unpatched at PID 4000 with no cave mapping.

```sh
RUN_ID=fail-patch-1
python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario patch-fail
python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
```

- **Live-patch failure rollback.** Run `python3 .claude/skills/verify/tvctl.py boot --run-id "$RUN_ID"`. Exit code is `0`; `evidence/boot-1-boot.txt` shows `disabled: yes`, `apply-pending: no`, `pid=4000 cave=no`, and all six mounts `bound=no equal=yes`. `calls.log` has six `mount --bind` followed by six `umount`, and no tvservice stop/start. `startup.log` ends with `disabled: tvservice live patch failed`.
- **Interrupted previous boot.** Launch a new run with `python3 .claude/skills/verify/tvctl.py launch --run-id fail-pending-1 --scenario pending`, run `doctor`, then run `python3 .claude/skills/verify/tvctl.py boot --run-id fail-pending-1`. Exit code is `0`; snapshot shows `disabled: yes` and `apply-pending: no`. `calls.log` has only `umount /etc/palm/description.json`; `mountinfo` has no active mount; `startup.log` contains `disabled: previous boot did not finish`.
- **Disabled hook.** Launch with `--scenario disabled`, run `doctor`, then `boot`. Exit code is `0`; `calls.log` is empty, `startup.log` contains only `start`, and `.disabled` remains present.
- **Invalid manifest.** Launch with `--scenario invalid-manifest`, run `doctor`, then `boot`. Exit code is `0`; `disabled: no`, `apply-pending: no`, `calls.log` is empty, and `startup.log` contains `invalid manifest` followed by the manifest path.
- **Missing manifest.** Launch with `--scenario missing-manifest`, run `doctor`, then `boot`. Exit code is `0`; markers remain absent, `calls.log` is empty, and `startup.log` contains `missing` followed by the manifest path.
- **Proof.** Keep each `evidence/boot-1-boot.txt`. It records the scenario, exit status, marker state, mount/equality checks, calls, and startup log.

## Gotchas

- A fail-safe disable, invalid manifest, or missing manifest exits `0` by design; read markers and logs instead of treating the exit code as success of the patch.
- A missing or invalid manifest leaves `.disabled` absent, so the hook can retry after the manifest is fixed. The `patch-fail` and `pending` scenarios write `.disabled`.
- `invalid-manifest` uses CRLF; missing, incomplete, unterminated, and duplicate manifests are covered by `tests/test_startup.py`.
- Crash-between-marker-writes ordering is covered by `tests/test_startup.py::test_crash_removing_pending_keeps_hook_disabled`, not by a `tvctl` scenario.
- `patch-fail` forces failure through the fake `python2` ensure marker. It does not exercise `tvservice_inject.py` ptrace, mmap, or rollback internals.
- The `pending` scenario seeds one stale raw mount line. The fake `umount` removes both raw and sandbox-alias lines.
- The fake harness does not simulate a reboot. A `.disabled` or failed state stays in the sandbox until cleanup or relaunch.

# LG E8 HGIG verification map

This directory is the maintained source for verifying the user-facing behavior of LG E8 HGIG. Read this index before driving the project, then follow the matching feature file. The local driver is `tvctl.py` in the parent directory.

## Baseline preconditions

- Run from the repository root with Python 3 and a POSIX `sh` on `PATH`.
- Create one disposable fake-TV instance per run with `python3 .claude/skills/verify/tvctl.py launch --run-id <id> --scenario <scenario>`, then require `python3 .claude/skills/verify/tvctl.py doctor --run-id <id>` to print `doctor: ok`.
- Use a unique run id per attempt and never drive an instance whose doctor failed or that belongs to another run.
- The fake TV harness stages installed files, six synthetic settings destinations, a fake `tvservice` process, fake mountinfo, and fake command shims. It does not use stock firmware. Real-TV install, reboot, Picture UI, and tone-map checks are hardware-gated.
- Do not open SSH sessions, write to a TV, or reboot one without the operator's explicit go-ahead in this session.

## Driving conventions

- Treat every command as literal. Use the run id printed by `launch` for every later command.
- Start from `fresh` unless a recipe names another scenario. `fresh` has no markers and an unpatched fake tvservice.
- `boot` runs one staged `startup.sh` invocation and writes `boot-N-boot.txt` under `<run_dir>/evidence/`.
- `cli` runs one `e8_hgig.py` command through the fake SSH/SCP boundary and writes `cli-N-<command>.txt` under `<run_dir>/evidence/`.
- `snapshot` is read-only. Use it to inspect markers, binds, logs, and process cave state between commands.
- Clean up every finished or failed run with `python3 .claude/skills/verify/tvctl.py cleanup --run-id <id>`. Cleanup removes the instance and keeps the evidence folder.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final screen or exit code.
- Verify side effects: markers written or removed, bind mounts created and matching, startup log messages, CLI stdout/stderr, files removed by uninstall, and absence of tvservice stop/start calls.
- The fake `python2` shim marks the live patch and cave map. It proves the hook's control flow, not ARM ptrace/mmap execution or tvservice tone-map behavior.
- A real-TV or stock-firmware journey that cannot run locally is reported as blocked with the attempted command and the unmet precondition. Do not repeat it through a different path and call it verified.
- Do not remove proof artifacts during cleanup. Use a new run id for a retry without overwriting earlier evidence.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with <harness>` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Boot hook apply](./boot-hook-apply.md) covers a fresh boot-hook apply, the six settings bind mounts, live-patch control flow, foreground handling, and an already-active rerun.
- [Boot hook fail-safe](./boot-hook-fail-safe.md) covers live-patch failure rollback, interrupted-boot disable, stale UI unbind, invalid or missing manifests, and disabled-hook no-op.
- [Installer CLI](./installer-cli.md) covers `e8_hgig.py verify`, `uninstall`, active-install refusal, and unsupported-stock refusal; full install success is hardware-gated.
- [Settings UI and tone map](./settings-ui.md) covers the HGIG Dynamic Tone Mapping option and persisted mode behavior; it is hardware-gated with no local UI driver.

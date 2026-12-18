---
name: verify
description: Drive and verify the LG E8 HGIG boot hook and installer CLI in a disposable fake-TV sandbox before or after changes to startup.sh, tvservice_inject.py, tv_model.py, hgig_patch.py, or e8_hgig.py. Real-TV install, reboot, Settings UI, and tone-map checks stay hardware-gated.
---

# Verify LG E8 HGIG

The project has no local server, browser UI, or TUI. Its user-facing surfaces are the TV boot hook (`/var/lib/webosbrew/init.d/60-lg-e8-hgig` running `startup.sh`), the installer CLI (`python3 e8_hgig.py install|uninstall|verify root@<tv>`), and the TV Picture menu. The project-local driver is `tvctl.py`. It creates a disposable fake TV and drives the actual `startup.sh` and `e8_hgig.py` entry points against it.

Do not touch a TV, write to one, or open SSH sessions without the operator's explicit go-ahead in the current session. Real-TV install, reboot, Settings UI, and tone-map checks are hardware-gated. The fake-TV driver never contacts a TV or network.

## Launch

Requirements are Python 3 and a POSIX `sh` on `PATH` (Git Bash on Windows). Run from the repository root.

```sh
RUN_ID="verify-$(date +%s)"
python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario fresh
```

The command prints `run_id`, `scenario`, `run_dir`, and `evidence_dir`. A run is ready when those paths exist and `doctor` passes. The default `fresh` scenario stages an installed fake TV with the boot hook, six synthetically patched settings files at their destinations, `mounts.manifest`, `tvservice.patch`, a fake `tvservice` process (PID 4000), empty fake mountinfo, and no markers. Other scenarios: `clean` stages stock placeholders with no hook or installed base; `patch-fail` forces the live-patch step to fail; `pending` seeds `.apply-pending` and one stale UI bind mount; `disabled` seeds `.disabled`; `invalid-manifest` seeds CRLF line endings; `missing-manifest` removes the manifest.

`launch` stages a copy of `startup.sh` into the fake installed base, so the hook runs the same file the installer would stage. `boot` is one boot-hook invocation and returns when it exits. `cli` runs one `e8_hgig.py` command in the same sandbox. No process stays running after a command.

Runs live under `LG_E8_VERIFY_DIR` when set, otherwise under the system temp directory in `lg-e8-verify/`. Proof artifacts live in `<run_dir>/evidence/` and survive cleanup.

## Doctor

Run this read-only check before every drive and after any source change:

```sh
python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
```

`doctor: ok` means the run directory has its fake tools, fake mountinfo, staged and current `startup.sh` hash match, the staged `startup.sh` passes `sh -n`, the boot hook is executable, installed files and destinations exist, `mounts.manifest` matches `tv_model.render_manifest()`, `tvservice.patch` matches `hgig_patch.render_patch_manifest()`, and the seeded tvservice hash matches `tvservice.sha256`. On a `clean` run it checks that no hook or installed base exists and that the stock placeholder exists. Any failure prints the reason and exits 1; do not drive a failed or stale instance. Relaunch with a new run id after changing `startup.sh`, `tv_model.py`, or `hgig_patch.py`.

## Drive

Use the feature recipes in [`features/README.md`](./features/README.md). Do not substitute a different entry point for a listed one.

Boot hook:

```sh
python3 .claude/skills/verify/tvctl.py boot --run-id "$RUN_ID" --original com.webos.app.hdmi1 --settings-input hdmi2
```

This sources the staged `startup.sh` under fake `initctl`, `mount`, `umount`, `sleep`, `luna-send`, and `python2` shims. Stable handles are the script's own observable state: `.disabled`, `.apply-pending`, `startup.log` messages, `mounts.manifest`, `calls.log`, fake `mountinfo`, and fake `python2` state. `boot` exits with the hook's exit status; a fail-safe disable or invalid manifest still exits 0 by design.

Installer CLI:

```sh
python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- verify root@fake-tv
python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- uninstall root@fake-tv
python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- install root@fake-tv
```

`cli` runs `e8_hgig.main()` in-process and replaces only the OS `ssh`/`scp` transport. The generated remote scripts still run through real POSIX `sh` against paths rewritten into the fake remote root, with fake `id`, `python2`, and `readlink`. Use `root@fake-tv` as the target. `--reboot` is rejected because reboot is not simulated. The CLI exit status is returned by `tvctl.py`.

Stock firmware is not in this repository, so `install` cannot reach its success path locally. Its active-install and unsupported-stock refusals are driveable; do not bypass the pinned SHA-256 checks to manufacture a success.

## Evidence

Both `boot` and `cli` write a proof file under `<run_dir>/evidence/` and print its path:

- `boot-N-boot.txt` contains the command, exit status, stdout/stderr, and a state snapshot: markers, hook/base presence, fake tvservice process and cave mapping, six UI bind/equality checks, `calls.log`, `python.log`, `luna.log`, and `startup.log`.
- `cli-N-<command>.txt` contains the command, exit status, stdout/stderr, and the same state snapshot after the command.

Use `snapshot` for a read-only view at any time:

```sh
python3 .claude/skills/verify/tvctl.py snapshot --run-id "$RUN_ID"
python3 .claude/skills/verify/tvctl.py snapshot --run-id "$RUN_ID" --out "$RUN_DIR/evidence/manual.txt"
```

Proof standards:

- Exercise the real user entry point (`startup.sh` via the hook or `e8_hgig.py` commands), not internal setters or test-only paths.
- Capture the action and the resulting state, not only the final screen or a process exit code. Read markers, logs, bind state, and removed files alongside stdout.
- Verify side effects: files written or removed, mounts bound and matching, markers ordered, no tvservice stop/start.
- Mocks are only at the external boundary: fake TV commands/mountinfo/process state and fake SSH/SCP transport. The hook shell and CLI code under test run unchanged.
- A fake `python2` toggles the patch marker and cave map; real ARM ptrace/mmap, real `tvservice`, real bind mounts, stock firmware hashes, SettingsService/SAM, TV Picture UI, and tone-map output are not exercised. See the Gotchas in each feature file.
- Report an unreachable entry point with the attempted command and unmet precondition. Do not report a skipped path as verified through another path.
- Keep the run id with every artifact, and never weaken a journey to make it pass.

## Cleanup

```sh
python3 .claude/skills/verify/tvctl.py cleanup --run-id "$RUN_ID"
```

Cleanup removes only `<run_dir>/instance/` and prints the preserved `evidence` directory. It never removes proof artifacts. Run it after every failed attempt too, then confirm the evidence path printed by `launch` or by the drive command still exists and contains its `*.txt` files (for example with `ls <evidence_dir>` in Bash or `dir <evidence_dir>` on Windows).

The driver starts no long-running processes and never kills by process name. Use a new run id for a retry; do not reuse a cleaned run.

## Helpers

`python3 .claude/skills/verify/tvctl.py` is the only helper script. Its subcommands are `launch`, `doctor`, `boot`, `cli`, `snapshot`, and `cleanup`; run `python3 .claude/skills/verify/tvctl.py --help` or `<subcommand> --help` for flags. `--run-id` is required for every subcommand; `launch` uses it to name the new run and refuses an existing id. The feature recipes in [`features/`](./features/) name the exact commands and observable results for each user path.

# Boot hook apply

On a boot or manual apply, the boot hook validates its installed files, binds the six settings files, live-patches the running `tvservice` process, restarts SettingsService and SAM, restores the foreground app, clears `.apply-pending`, and logs `applied`. A later run in the same boot detects the active state and does nothing.

## Sub-features

- `boot-apply-fresh` binds all six UI files, live-patches tvservice without restarting it, restarts SettingsService and SAM, and finishes with `.apply-pending` removed and `applied` logged.
- `boot-apply-rerun` detects an already-active install and exits without new mounts, restarts, or patches.
- `boot-foreground` leaves the original foreground app in place instead of closing or relaunching HDMI.

## How to get to it (user POV)

- The TV boots and the webOS Brew startup runner executes `/var/lib/webosbrew/init.d/60-lg-e8-hgig`.
- The installer applies immediately with `python3 e8_hgig.py install root@<tv>` (without `--no-apply`), which runs `/home/root/lg-e8-hgig/startup.sh`.
- An operator runs `/home/root/lg-e8-hgig/startup.sh` directly or reboots the TV with the hook installed.

## Driving it with tvctl

Preconditions:

- A fresh instance is launched and `doctor` reports `doctor: ok`.
- The fake tvservice is running as PID 4000 with no cave mapping.
- No `.disabled` or `.apply-pending` marker exists.

```sh
RUN_ID=boot-apply-1
python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario fresh
python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
```

- **Fresh apply.** Run `python3 .claude/skills/verify/tvctl.py boot --run-id "$RUN_ID" --original com.webos.app.hdmi1 --settings-input hdmi2`. Exit code is `0` and the printed evidence path is `evidence/boot-1-boot.txt`.
- **Check the resulting state.** Run `python3 .claude/skills/verify/tvctl.py snapshot --run-id "$RUN_ID"`. Output shows `disabled: no`, `apply-pending: no`, `pid=4000 cave=yes target=/mnt/lg/tvservice/lgapp/tvservice`, and all six mounts as `bound=yes equal=yes`.
- **Check side effects.** In `evidence/boot-1-boot.txt`, `calls.log` has six `mount --bind` lines, `initctl restart SettingsService`, `initctl restart sam`, and no `initctl stop tvservice` or `initctl start tvservice`. `python.log` has one `ensure` and one `check` call. `luna.log` has no `closeByAppId` or `applicationManager/launch`. `startup.log` ends with `applied`.
- **Active rerun.** Run `python3 .claude/skills/verify/tvctl.py boot --run-id "$RUN_ID"` again. Exit code is `0`; `evidence/boot-2-boot.txt` adds `already active` at the end of `startup.log`, while `calls.log` and the six mounts are unchanged.
- **Proof.** Keep `evidence/boot-1-boot.txt` and `evidence/boot-2-boot.txt`. They identify the run, action, exit status, markers, binds, process cave state, and logs.

## Gotchas

- The fake `mount` records both the raw destination line and a sandbox-path alias, so raw `mountinfo` has two lines per UI file. Assert six binds from `calls.log` and `bound=yes equal=yes` from `snapshot`, not the raw line count.
- `cave=yes` is written by the fake `python2` shim. It proves the hook's patch control flow, not ARM ptrace/mmap or real tvservice tone-map behavior.
- The default fake foreground app always matches the current app, so the relaunch branch is not exercised; the run proves the hook does not close or relaunch HDMI.
- `startup.log` lines have timestamps. Match the message suffix, not the whole line.
- A second `boot` on the same run is an already-active rerun. Launch a new run id for another fresh apply.

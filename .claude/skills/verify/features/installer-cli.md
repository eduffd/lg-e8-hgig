# Installer CLI

`e8_hgig.py` is the user-facing installer CLI. `verify` reports whether the boot hook, live patch, and six settings mounts are healthy; `uninstall` removes the hook and installed files; `install` refuses an already-active install or unsupported stock firmware before writing to the TV. Full install success is hardware-gated because stock firmware files are not in the repository.

## Sub-features

- `cli-verify-healthy` prints `hook: ok`, `tvservice: pid=<pid> cave=yes`, `patch: live`, `mounts: 6/6 active and matching`, `manifest: ok`, `disabled: no`, and `apply-pending: no`, and exits `0`.
- `cli-verify-unpatched` reports missing patch and zero matching mounts and exits `1` before the hook has applied.
- `cli-uninstall` removes the hook and installed files under `/home/root/lg-e8-hgig`; runtime mounts and the live patch clear only on reboot.
- `cli-install-active-guard` refuses with `already installed or active` when a hook or active mount exists.
- `cli-install-stock-refusal` refuses with `unsupported TV file` and the expected SHA-256 when the stock tvservice hash does not match.
- `cli-install-success` stages and applies an install; blocked locally without stock firmware and a rooted TV.

## How to get to it (user POV)

- Check an active install with `python3 e8_hgig.py verify root@<tv>`.
- Remove the hook and installed files with `python3 e8_hgig.py uninstall root@<tv>`, adding `--reboot` to reboot immediately.
- Install with `python3 e8_hgig.py install root@<tv>`, with optional `--no-apply` or `--reboot`.
- Re-run the installer after a firmware update; it refuses any file whose hash differs from the supported E8 05.50.70 set.

## Driving it with tvctl

Preconditions:

- Each journey starts from a fresh `tvctl.py` instance with `doctor: ok`.
- The `cli` subcommand runs `e8_hgig.py` in-process and replaces only the OS `ssh`/`scp` transport; remote scripts execute through real POSIX `sh` against the fake remote root. Use `root@fake-tv` as the target.
- `--reboot` is rejected by `tvctl.py` and must not be used as proof.

```sh
RUN_ID=cli-healthy-1
python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario fresh
python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
python3 .claude/skills/verify/tvctl.py boot --run-id "$RUN_ID"
```

- **Healthy verify.** Run `python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- verify root@fake-tv`. Exit code is `0`; stdout contains the seven healthy lines from README (`hook: ok` through `apply-pending: no`, with `tvservice: pid=4000 cave=yes`), then `startup log:`. Evidence is `evidence/cli-1-verify.txt`.
- **Unpatched verify.** Use a separate run and do not run `boot`:
  ```sh
  RUN_ID=cli-unpatched-1
  python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario fresh
  python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
  python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- verify root@fake-tv
  ```
  Exit code is `1`; stdout shows `tvservice: pid=4000 cave=no`, `patch: missing`, and `mounts: 0/6 active and matching`.
- **Uninstall.** On run `cli-healthy-1`, run `python3 .claude/skills/verify/tvctl.py cli --run-id cli-healthy-1 -- uninstall root@fake-tv`. Exit code is `0`; stdout contains `Removed the boot hook and installed files.` and `Reboot the TV to restore the stock tvservice and settings files.` The evidence snapshot shows `hook: missing` and `base: missing`.
- **Active install refusal.** Use a fresh run that already has the hook and base:
  ```sh
  RUN_ID=cli-active-1
  python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario fresh
  python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
  python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- install root@fake-tv
  ```
  Exit code is `1`; stderr contains `error: lg-e8-hgig is already installed or active; run uninstall, reboot the TV, then install again`. The evidence snapshot still shows the hook and base present.
- **Unsupported stock refusal.** Use a clean run with no hook or installed base:
  ```sh
  RUN_ID=cli-stock-1
  python3 .claude/skills/verify/tvctl.py launch --run-id "$RUN_ID" --scenario clean
  python3 .claude/skills/verify/tvctl.py doctor --run-id "$RUN_ID"
  python3 .claude/skills/verify/tvctl.py cli --run-id "$RUN_ID" -- install root@fake-tv
  ```
  Exit code is `1`; stderr contains `error: unsupported TV file /mnt/lg/tvservice/lgapp/tvservice`, the pinned `expected sha256: c49db33d...`, and the placeholder `observed sha256`. The evidence snapshot shows `hook: missing` and `base: missing`.
- **Full install success.** Blocked locally. It requires rooted E8 05.50.70 stock files matching every hash in `tv_model.py`, a TV with webOS Brew startup hooks, and the operator's explicit go-ahead for SSH and reboot. Report the blocked precondition; do not fake the stock hashes.
- **Proof.** Keep each `evidence/cli-*.txt` file. It records the argv, exit status, stdout/stderr, and post-command fake-TV state.

## Gotchas

- `tvctl.py cli` intercepts `subprocess.run` for `ssh`/`scp` only. The real `Remote` command construction, remote shell scripts, `verify_state`, `install_state`, and uninstall script execute; fake `id`, `python2`, `readlink`, and fake filesystem paths stand in for the TV.
- `verify` reports the live patch as `live` from the fake `python2` marker. It does not exercise `tvservice_inject.py` ptrace/mmap against an ARM process.
- Uninstall removes the hook and installed files but does not clear bind mounts or the in-memory patch; on a real TV, reboot does that. The fake harness does not simulate reboot, so `verify` immediately after `uninstall` still reports `cave=yes` and `patch: live` while `hook` and `mounts` fail.
- The `clean` scenario has placeholder stock bytes, so `install` always stops at the first stock hash mismatch. That is the intended refusal proof, not a broken install.
- Active-install refusal happens before stock reads when the hook exists or the base is mounted. Both exit nonzero and still write an evidence file.
- Do not run `python3 e8_hgig.py ... root@<real-tv>` without the operator's explicit go-ahead. The helper's `root@fake-tv` target and in-process transport never contact the network or a TV.

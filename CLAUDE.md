# LG E8 HGIG agent rules

`tv_model.py` defines the stock SHA-256 values, the ordered seven-artifact table, the manifest layout, the E8 paths it defines, and the boot hook path. Read it before you change paths, artifacts, hashes, the installer, or the boot hook. `startup.sh` hardcodes its own runtime paths (`BASE` default, `mounts.manifest`, `startup.log`, `.apply-pending`, `.disabled`, `tvservice.sha256`, and `startup.sh`). Tests do not assert the boot hook path.

## Verification

Run both checks locally before you commit or push:

```sh
sh -n startup.sh
python3 -m unittest discover -s tests -v
```

The one test command is `python3 -m unittest discover -s tests -v`. It needs POSIX `sh` and Python 3. `.github/workflows/check.yml` runs `sh -n startup.sh` and the test command on Ubuntu for pull requests and pushes to `main`. A pull request check runs after the push.

## Rules

| Rule | Enforced by |
| --- | --- |
| Keep artifact destinations, stock SHA-256 values, and the manifest layout in `tv_model.py`. Keep README stock hashes equal to the model. | `tests/test_model.py` pins the artifact table and manifest, compares README stock hashes with the model, and checks LF staging. |
| Keep `mounts.manifest` LF-terminated with one `tvservice` and six unique `ui` entries. Reject missing or invalid manifests in the boot hook. | `startup.sh` `load_manifest` and `tests/test_startup.py` cover valid, missing, incomplete, CRLF, unterminated, and duplicate manifests. |
| Do not stop or restart tvservice in the boot hook. The HDMI20 driver never frees video IRQs, so restarting it breaks HDMI20 interrupts and HDCP. Live-patch the running process instead. | `startup.sh` has no tvservice stop/start path; `tests/test_startup.py` asserts no `initctl stop tvservice` or `initctl start tvservice`. |
| Live-patching tvservice must register the extended picture enum table and refresh the current tone-mapping mode after applying the code patches. tvservice starts before the boot hook and loads HGIG as Off until both run. | `hgig_patch.render_patch_manifest` emits both calls, the cave refresh routine is covered by `TVSERVICE_PATCHED_SHA256`, and `PatchManifestTest` in `tests/test_hgig_patch.py` pins the calls. |
| Test the patch helpers on synthetic fixtures. Keep stock-hash rejection for tvservice and settings inputs. Asset pins load the repository assets. The full stock `patch_tvservice` and `patch_settings` success paths are not tested because stock firmware is absent. | `tests/test_hgig_patch.py` covers the BSON codec, synthetic-fixture patch helpers, repository asset pins, and stock-hash rejection. |
| Run `sh -n startup.sh` and `python3 -m unittest discover -s tests -v` locally before you commit or push. | `.github/workflows/check.yml` runs the same checks on pull requests and pushes to `main` and reports failures after the push. Local runs are operator discipline. |
| Do not touch the TV, write to it, or open SSH sessions without the operator's go-ahead. Real-TV install and reboot are hardware-gated. | Operator rule. |

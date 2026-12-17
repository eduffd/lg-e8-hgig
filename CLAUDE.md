# LG E8 HGIG agent rules

`tv_model.py` is the single owner of the stock SHA-256 values, the seven-artifact table, and the manifest layout. It also defines the E8 TV paths and the boot hook path. Read it before you change paths, artifacts, hashes, the installer, or the boot hook.

## Verification

Run the shell syntax check and the test suite before you commit:

```sh
sh -n startup.sh
python3 -m unittest discover -s tests -v
```

The one test command is `python3 -m unittest discover -s tests -v`. It needs POSIX `sh` and Python 3. GitHub Actions in `.github/workflows/check.yml` runs `sh -n startup.sh` and the test command on Ubuntu for pull requests and pushes to `main`.

Real-TV install, reboot, and SSH verification are hardware-gated. Do not touch a TV without the operator's go-ahead.

## Rules

| Rule | Enforced by |
| --- | --- |
| Keep artifact destinations, stock SHA-256 values, and the manifest layout in `tv_model.py`. Keep README stock hashes equal to the model. | `tests/test_model.py` pins the artifact table and manifest, compares README stock hashes with the model, and checks LF staging. |
| Keep `mounts.manifest` LF-terminated with one `tvservice` and six unique `ui` entries. Reject missing or invalid manifests in the boot hook. | `startup.sh` `load_manifest` and `tests/test_startup.py` cover valid, missing, incomplete, CRLF, unterminated, and duplicate manifests. |
| Test the patch helpers with synthetic fixtures. Keep stock-hash rejection for tvservice and settings inputs. | `tests/test_hgig_patch.py` covers the BSON codec, patch helpers, asset pins, and stock-hash rejection. |
| Run the checks above before you push. | `.github/workflows/check.yml` runs the same checks on every pull request. |
| During verification, do not write to the TV or open SSH sessions without the operator's go-ahead. | Operator rule. Real-TV install and reboot remain hardware-gated. |

# LG E8 HGIG

Adds the LG E9 HGIG option for HDR Dynamic Tone Mapping to rooted LG E8 (2018) TVs.

Tested on an OLED55E8PUA running firmware 05.50.70, OTA build `HE_DTV_W18O_AFABATAA`, webOS 4.0. It has also been verified across a TV reboot with the boot hook enabled.

> Never write to system partitions such as kernel, rootfs, or tvservice. This project does not write system partitions. It binds files from `/home/root/lg-e8-hgig` at runtime and stores one hook under `/var/lib/webosbrew/init.d`. See https://rootmy.tv/warning.

## What it adds

- A third `HGIG` value for `hdrDynamicToneMapping`, alongside `on` and `off`, in Picture settings for HDMI 1 to 4 when the HDR Game picture mode is active. PC inputs and 3D variants use the same rule as LG's E9 settings files.
- The LG E9 HGIG tone-map tables for HDR and HLG, applied by the E8 picture engine when HGIG is selected.
- No change to On or Off. On keeps dynamic tone mapping active. Off keeps the normal static tone map.

## Requirements

- Rooted LG E8 TV with SSH access as root.
- The webOS Brew startup hook runner: `/var/lib/webosbrew/startup.sh` and `/var/lib/webosbrew/init.d` must exist. Homebrew Channel and Glasshouse install these.
- Python 3 on the computer running the installer, with `ssh` and `scp` on `PATH`.
- Python 2.7 on the TV (`/usr/bin/python2` is present on firmware 05.50.70); the boot hook uses it to live-patch tvservice.
- Stock firmware files matching these SHA-256 values:

```text
tvservice             c49db33db82f73ffdbd1dfe757d50c948505c524d02f9198a4f2997025a38764
description.json      e0eaccf4f7e77dc945d7f6b758c88dd4270651a8bbae2f027dd63b2fc4cbd87c
description.bson      a74ff53d15f8147890b2f9880cf4819da1863b909eccf3728f56b4e6f62ce50c
override.json         9f95fc444a2f29fc7872ae47b89987f20d7029bd0ee1665e466a97691975aea6
override.bson         5a7c49840f4fcaeed7e55001dad4b023c16290b55cc685a1db641e977dd9543a
settings main.js      e4e7b4f1989b2f5f473fdaa1179f5d4ae738cf8ecc7d439f79b646e7b28af839
settings appinfo.json 3074a6d250110f2ecdc1e0cd16a635bdad591d3c2f99f15ea53bdf175278d32a
```

The installer stops before changing the TV if any file has a different hash. This keeps other firmware versions from receiving a binary patch built for different offsets.

## Install

```sh
git clone https://github.com/eduffd/lg-e8-hgig
cd lg-e8-hgig
python3 e8_hgig.py install root@192.168.0.103
```

The installer reads the stock files from the TV, verifies them, builds the patched files, uploads them to `/home/root/lg-e8-hgig`, installs the boot hook `/var/lib/webosbrew/init.d/60-lg-e8-hgig`, and applies the patch now. The hook live-patches the running tvservice process in memory and reloads the settings files without replacing or restarting tvservice. Use `--no-apply` to skip the immediate apply. Use `--reboot` to reboot after installation.

The installer refuses to run over an active install. Run `uninstall`, reboot the TV, then install again.

Open the Picture menu while HDMI 1 to 4 is showing an HDR Game picture. Dynamic Tone Mapping now has On, Off, and HGIG. Select HGIG.

## Verify

```sh
python3 e8_hgig.py verify root@192.168.0.103
```

A healthy install reports:

```text
hook: ok
tvservice: pid=<pid> cave=yes
patch: live
mounts: 6/6 active and matching
manifest: ok
disabled: no
apply-pending: no
```

The `mounts` count covers the six settings files: both descriptors in JSON and BSON, the settings `main.js`, and the settings `appinfo.json`. `cave` reports whether the in-memory patch segment is mapped, and `patch` reports whether the live patch verifies. `manifest` reports whether `mounts.manifest` is present, `disabled` reports whether `.disabled` is present, and `apply-pending` reports whether `.apply-pending` is present. These three are informational; the exit status stays based on the hook, tvservice, cave, patch, and UI mount checks.

Checked on the test TV with the final live-patch boot hook:

- The boot hook live-patched the running tvservice process without changing its PID or restarting tvservice.
- Boot logs showed clean HDMI20 initialization, HDCP 2.2 `auth_pass=1`, HDR connect, and `Mute Off`; no HDMI20 close, IRQ mismatch, or HDCP key write failure appeared.
- `verify` reported `hook: ok`, `tvservice: pid=<pid> cave=yes`, `patch: live`, `mounts: 6/6 active and matching`, `manifest: ok`, `disabled: no`, and `apply-pending: no`.
- `getSystemSettingDesc` returned `on`, `off`, and `HGIG`, all visible, for HDMI1 `hdrGame` 2D HDR.
- The setting stayed `HGIG` across reboots.
- The tvservice process mapped the patch cave at `0x01510000`.
- After boot with `HGIG` persisted, the live patch registered the extended enum table, refreshed the tvservice mode to HGIG (2), and rebuilt the live tone-map LUT from the first column of the E9 `guToneMapTblForHGIG` table without selecting the setting again.
- On, Off, and HGIG transitions produced the expected mode byte, dynamic-start flag, and LUTs.
- Earlier bind-mount builds also checked `tm-inject` coexistence: with HGIG selected, the TV kept the E9 HGIG LUT and cleared the dynamic start flag; with On selected, the injector's curve applied. This check was not repeated with the live-patch boot hook.

Not verified:

- No optical measurement or colorimeter reading was taken.
- HLG is implemented with the E9 HLG HGIG table but no live HLG source was tested.
- The menu label was confirmed on screen; no photograph was taken.

## Tests

Run the test suite on a computer with POSIX `sh` and Python 3:

```sh
python3 -m unittest discover -s tests -v
```

The suite runs the boot hook against a fake TV and tests the patch helpers on synthetic fixtures. Asset pins load the repository assets. Stock-hash rejection is tested for tvservice and settings inputs; the full stock `patch_tvservice` and `patch_settings` success paths are not tested because stock firmware is absent. The suite compares the README stock hashes with `tv_model.py`, checks that staged files use LF line endings, and pins the manifest's enum-registration and tone-map refresh calls. GitHub Actions runs `sh -n startup.sh` and the test command on Ubuntu in `.github/workflows/check.yml` for pull requests and pushes to `main`.

These tests do not access a TV. Real-TV install and reboot checks remain hardware-gated.

## How it works

### tvservice

`hgig_patch.py` builds the patched `tvservice` from the stock binary:

- A new read-execute PT_LOAD segment is placed at virtual address `0x01510000`. It holds the E9 HGIG tables, hook code, a tone-map refresh routine, and a copy of the picture value-to-enum table with the `hdrDynamicToneMapping/HGIG -> 2` entry appended.
- A hook on `PQL_ENG_HDR_ApplyToneMapLut` computes the 33-entry LUT from the E9 table when the tone-mapping UI mode byte is 2. All other modes run the original function.
- `DIL_VPQ_ENG_HDR_IsEnableDynamicTM` is changed so only mode 1 enables dynamic tone mapping. Mode 2 selects HGIG with dynamic tone mapping disabled.
- A guard on the `PQL_ENG_HDR_Task` call to `PQL_ENG_HDR_SetDynamicToneMap.part.0` checks for mode 2. If another process arms dynamic tone mapping while HGIG is selected, the guard clears the start flag and refreshes the HGIG LUT. In other modes the original dynamic path runs, so in-memory tone-map injectors remain usable outside HGIG.
- `binarycache_picture_registerInitalTable` is redirected to register the extended enum table. The existing motionEyeCare, pictureMode, and other entries stay intact.
- The refresh routine reads the current `hdrDynamicToneMapping` value from MainDB, sets `_gDynamicToneMappingUI` with `DIL_VPQ_ENG_HDR_SetDynamicToneMapping`, and calls `DIL_VPQ_ENG_HDR_SetHDR` to rebuild the tone-map LUT.

The E9 tables in `assets/hgig_hdr.bin` and `assets/hgig_hlg.bin` come from `guToneMapTblForHGIG` and `guToneMapTblForHLGHGIG` in LG's E9 firmware 05.50.00, subindex 0. Only those 2,856 bytes of tone-map data are included here. No LG firmware or tvservice binary is redistributed.

### Settings files

- `description.json` and `description.bson`: append `HGIG` to `hdrDynamicToneMapping` with `visible: false`.
- `override.json` and `override.bson`: for the 16 HDMI HDR Game entries (`hdmi1` to `hdmi4`, with and without `_pc`, 2D and 3D), set `ui.visible` true and replace the value list with On, Off, and HGIG, all visible.
- `main.js`: add `HGIG` to the settings app's `onoff` label map.
- `appinfo.json`: remove `v8SnapshotFile` and disable prerendering so the settings app loads the patched `main.js` instead of its prebuilt V8 snapshot.

### Boot hook

`tv_model.py` owns the E8 05.50.70 paths, hook path, stock SHA-256 values, and the ordered seven-artifact table. `verify_state` reads `tv_model.ARTIFACTS` directly, while the installer writes `mounts.manifest` as LF-terminated `kind|relative_src|destination` lines from that table and the boot hook reads it.

`/var/lib/webosbrew/init.d/60-lg-e8-hgig` runs `/home/root/lg-e8-hgig/startup.sh`. The name sorts after `50-tvweb` and before `edid-hfvsdb` and `tm-inject`.

The startup script:

1. Reads `mounts.manifest` and exits safely if it is missing or invalid. The hook requires an LF-terminated manifest with one `tvservice` and six `ui` entries (seven lines total) and unique source and destination paths; missing, unterminated, CRLF, malformed, incomplete, or duplicate manifests log and exit safely. The `tvservice` entry supplies the patched binary and its target path; the `ui` entries supply the settings files.
2. Verifies the patched tvservice hash, the injector files, and required manifest-listed files.
3. Writes `.apply-pending`.
4. Bind-mounts the six settings files from the manifest entries.
5. Live-patches the running tvservice process in memory using `tvservice_inject.py` and `tvservice.patch`. It maps the patch cave at `0x01510000`, applies the four code patches, registers the extended enum table with `tvsc_registerValueEnumTable`, and runs the refresh routine, without stopping or restarting tvservice.
6. Restarts SettingsService and SAM, so the settings descriptors and app metadata reload.
7. Restores the foreground app captured before the service restarts, unless it was Home.
8. Removes `.apply-pending` and logs to `/home/root/lg-e8-hgig/startup.log`.

tvservice starts before the boot hook and loads the persisted picture settings against the stock enum table. With `HGIG` selected, that table maps the value to Off (mode 0). Registering the extended table alone does not update the value already loaded at startup, so the refresh routine reads the setting from MainDB and applies the selected mode after registration. Restarting SettingsService and SAM does not reliably make tvservice reload the mode.

The tvservice restart path was removed because the kernel HDMI20 driver requests video IRQs with `request_threaded_irq` and never frees them on close or release. Restarting tvservice after the stock instance initialized HDMI20 leaves the replacement unable to request HDMI20 interrupts or write the HDCP 2.2 key, which can leave HDMI black while the TV UI works. The in-memory patch avoids that state and disappears on reboot.

If the TV reboots before step 8, the next boot sees `.apply-pending` and creates `.disabled` instead of applying the patch again. Delete `.disabled` to re-enable the hook:

```sh
ssh root@192.168.0.103 'rm -f /home/root/lg-e8-hgig/.disabled'
```

If live patching fails, the hook unbinds the settings files, writes `.disabled`, and leaves the stock tvservice running. The boot hook runs during the webOS Brew startup hooks and took 13 to 15 seconds across test boots. It restarts SettingsService and SAM, which can briefly interrupt an active HDMI picture. The foreground input is restored afterwards.

## Uninstall

```sh
python3 e8_hgig.py uninstall root@192.168.0.103
```

This removes the boot hook and the installed files under `/home/root/lg-e8-hgig`. Reboot the TV to return to the stock tvservice and settings files. Active bind mounts and the in-memory tvservice patch clear on reboot. Add `--reboot` to reboot immediately.

Manual fallback:

```sh
ssh root@192.168.0.103 'rm -f /var/lib/webosbrew/init.d/60-lg-e8-hgig; rm -rf /home/root/lg-e8-hgig'
```

Then reboot the TV. No system partition is modified by install or uninstall.

## Limitations

- Supported only for E8 firmware 05.50.70 with the stock file hashes above. Other models or firmware versions may share the same binary; the installer proceeds only when every hash matches. A firmware update can replace the stock files, so re-run the installer and check the hashes after updating.
- The boot hook requires the webOS Brew startup runner. If it is not present, the installer stops and writes nothing.
- If the boot hook fails to live-patch tvservice, it unbinds the settings files and leaves the stock tvservice running. Inspect `/home/root/lg-e8-hgig/startup.log`.
- The settings app's `appinfo.json` is patched for this session by bind mount and loaded after SAM restarts. The TV's system files remain untouched.
- LG's firmware and tone-map data belong to LG. This project is not affiliated with or endorsed by LG.

# Settings UI and tone map

With the hook applied on a rooted E8, HDR Game picture settings for HDMI 1 to 4 expose Dynamic Tone Mapping values On, Off, and HGIG. Selecting HGIG uses the E9 HGIG tone-map tables with dynamic tone mapping disabled; On and Off keep their behavior. The setting persists across reboot.

## Sub-features

- `ui-hgig-option` shows On, Off, and HGIG as visible Dynamic Tone Mapping choices for HDMI HDR Game entries, including PC and 3D variants.
- `ui-hgig-apply` applies the E9 HDR or HLG HGIG tables and disables dynamic tone mapping when HGIG is selected; On and Off are unchanged.
- `ui-hgig-persist` keeps HGIG selected across reboot and refreshes the tvservice mode after boot without reselecting it.

## How to get to it (user POV)

- On the TV, open the Picture menu while HDMI 1 to 4 is showing an HDR Game picture. Dynamic Tone Mapping offers On, Off, and HGIG.
- Select HGIG. Reopen the picture settings or reboot to confirm it stays selected.
- After boot with HGIG persisted, check that the picture uses the HGIG tone map without touching the setting again.

## Driving it with a real-TV session

Preconditions:

- The operator explicitly approves a live TV session, SSH if needed, and any reboot in this session.
- A rooted LG E8 on firmware `05.50.70` with webOS Brew hooks and a successful install.
- An HDR Game source is connected to HDMI 1 to 4 (or a PC/3D variant) and selected.
- `python3 e8_hgig.py verify root@<tv>` on the real TV reports `hook: ok`, `tvservice: ... cave=yes`, `patch: live`, `mounts: 6/6 active and matching`, and no disable or pending marker.

No local driver can reach this surface. `tvctl.py` renders no TV UI and runs no ARM tone-map code; report the journey blocked unless the operator provides the live session above.

- **Open the option.** On the TV remote, open Picture while HDMI 1 to 4 shows HDR Game. The Dynamic Tone Mapping row shows `On`, `Off`, and `HGIG`, all selectable.
- **Select HGIG.** Choose `HGIG` and reopen the Picture menu. The row shows `HGIG` selected; `On` and `Off` remain available.
- **Check enum registration (operator-approved SSH only).** The earlier TV check used `getSystemSettingDesc` and returned `on`, `off`, and `HGIG`, all visible, for HDMI1 `hdrGame` 2D HDR. Use the TV's Luna interface only in the approved session.
- **Check persistence.** With operator approval, reboot the TV, reopen Picture on the same input, and confirm `HGIG` is still selected. Run `python3 e8_hgig.py verify root@<tv>` after boot and confirm the healthy report.
- **Check tone-map behavior.** On/Off/HGIG transitions were previously observed through the mode byte, dynamic-start flag, and LUTs on the test TV. No optical measurement or scripted LUT assertion exists in this repository; report that behavior as unverified unless the approved session observes it.
- **Proof.** Capture the screen state or a description of the menu values and selected value, the input and picture mode, any reboot timing, and the real-TV `verify` output. Keep the feature ID and entry point with the artifact.

## Gotchas

- The fake `tvctl.py` harness proves hook control flow only. Never report the Picture UI or tone-map output as verified from a fake-TV boot or CLI proof.
- Do not SSH to the TV or reboot it without the operator's explicit go-ahead. Real-TV install and reboot remain hardware-gated.
- This surface requires E8 firmware `05.50.70` stock files. Other firmware versions or models are unsupported.
- HLG is implemented with the E9 HLG HGIG table, but no live HLG source has been tested. No colorimeter or optical measurement is available in this repo.
- The menu label was confirmed on screen in earlier testing, but no photograph is checked in. An agent cannot claim visual evidence without capturing it in the approved session.
- The earlier `tm-inject` coexistence check was not repeated with the live-patch boot hook; do not treat it as current proof.
- If a precondition is missing (no approved session, wrong firmware, unpatched tvservice, no HDR Game input), report the journey failed with the attempted step and unmet precondition.

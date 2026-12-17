import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tv_model as tm

TARGET = tm.TVSERVICE_ARTIFACT.destination

SH = shutil.which("sh")
if SH is None and os.name == "nt":
    for candidate in (
        r"C:\Program Files\Git\usr\bin\sh.exe",
        r"C:\Program Files\Git\bin\sh.exe",
    ):
        if os.path.exists(candidate):
            SH = candidate
            break
SH = SH or "sh"


def sh_path(path):
    path = pathlib.Path(path).resolve()
    if os.name == "nt":
        posix = path.as_posix()
        return "/" + path.drive[0].lower() + posix[2:]
    return str(path)


def write_text(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    if mode is not None:
        os.chmod(path, mode)


LUNA_SEND = """#!/bin/sh
state=${FAKE_STATE:?}
uri=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-f" ]; then uri=$a; fi
  prev=$a
done
printf 'luna %s\\n' "$*" >> "$state/luna.log"
case "$uri" in
  luna://com.webos.applicationManager/getForegroundAppInfo)
    printf '{"returnValue":true,"appId":"%s"}\\n' "${FAKE_ORIGINAL:-com.webos.app.hdmi1}"
    ;;
  luna://com.webos.settingsservice/getSystemSettings)
    printf '{"returnValue":true,"input":"%s","dimension":{"input":"%s"}}\\n' "${FAKE_SETTINGS_INPUT:-hdmi2}" "${FAKE_SETTINGS_INPUT:-hdmi2}"
    ;;
  *)
    printf '{"returnValue":true}\\n'
    ;;
esac
exit 0
"""

FAKE_SHELL = r"""
initctl() (
  state=${FAKE_STATE:?}
  proc=${LG_E8_PROC:?}
  printf 'initctl %s\n' "$*" >> "$state/calls.log"
  case "$1" in
    status)
      if [ -f "$state/status_polls_left" ]; then
        read -r n < "$state/status_polls_left"
        if [ "$n" -gt 1 ]; then
          printf '%s\n' "$((n - 1))" > "$state/status_polls_left"
        else
          rm -f "$state/status_polls_left"
        fi
        printf 'tvservice start/running, process 4000\n'
      elif [ -f "$state/tv_running" ]; then
        read -r line < "$state/tv_running"
        printf '%s\n' "$line"
      else
        printf 'tvservice stop/waiting\n'
      fi
      ;;
    stop)
      rm -f "$state/tv_running"
      if [ -f "$state/status_running_polls" ]; then
        read -r n < "$state/status_running_polls"
        printf '%s\n' "$n" > "$state/status_polls_left"
      fi
      ;;
    start)
      if [ "$2" = "tvservice" ]; then
        for p in "$proc"/[0-9]*; do
          if [ -f "$p/target" ]; then
            read -r t < "$p/target"
            if [ "$t" = "${FAKE_TARGET:?}" ]; then
              printf 'start-while-old-pid-alive\n' >> "$state/calls.log"
            fi
          fi
        done
        printf 'tvservice start/running, process 5001\n' > "$state/tv_running"
        mkdir -p "$proc/5001"
        printf '%s\n' "${FAKE_TARGET:?}" > "$proc/5001/target"
        printf '00010000-01510000 r-xp 00000000 b3:35 1709 /mnt/lg/tvservice/lgapp/tvservice\n01510000-01512000 r-xp 04c2a000 b3:35 1709 /mnt/lg/tvservice/lgapp/tvservice\n' > "$proc/5001/maps"
      fi
      ;;
    restart)
      : > "$state/restarted_$2"
      ;;
  esac
)

mount() (
  state=${FAKE_STATE:?}
  printf 'mount %s\n' "$*" >> "$state/calls.log"
  if [ "$1" = "--bind" ]; then
    printf '1 1 0:1 %s %s rw - ext4 ext4 rw\n' "$2" "$3" >> "$LG_E8_MOUNTINFO"
  fi
)

umount() (
  state=${FAKE_STATE:?}
  printf 'umount %s\n' "$*" >> "$state/calls.log"
  grep -v -F " $1 " "$LG_E8_MOUNTINFO" > "$LG_E8_MOUNTINFO.tmp"
  mv -f "$LG_E8_MOUNTINFO.tmp" "$LG_E8_MOUNTINFO"
)

readlink() (
  proc_dir=${1%/exe}
  if [ "$proc_dir" = "$1" ]; then exit 0; fi
  if [ -f "$proc_dir/linger" ]; then
    read -r n < "$proc_dir/linger"
    if [ "$n" -gt 1 ]; then
      printf '%s\n' "$((n - 1))" > "$proc_dir/linger"
    else
      rm -f "$proc_dir/linger" "$proc_dir/target"
    fi
  fi
  if [ -f "$proc_dir/target" ]; then
    read -r target < "$proc_dir/target"
    printf '%s\n' "$target"
  fi
)

sleep() {
  printf 'sleep %s\n' "$1" >> "${FAKE_STATE:?}/calls.log"
  wait
}
"""


class StartupHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="lg-e8-hook-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = self.tmp / "base"
        self.state = self.tmp / "state"
        self.proc = self.tmp / "proc"
        self.mountinfo = self.tmp / "mountinfo"
        self.fakebin = self.tmp / "bin"
        self.state.mkdir(parents=True)
        self.proc.mkdir()
        self.fakebin.mkdir()
        write_text(self.mountinfo, "")
        write_text(self.fakebin / "luna-send", LUNA_SEND, mode=0o755)
        for artifact in tm.UI_ARTIFACTS:
            write_text(
                self.base / artifact.source,
                artifact.source.rsplit("/", 1)[-1] + "\n",
            )
        payload = b"#!/bin/sh\necho patched-tvservice\n"
        write_text(self.base / tm.TVSERVICE_ARTIFACT.source, payload.decode(), mode=0o755)
        shutil.copyfile(ROOT / tm.STARTUP_SCRIPT, self.base / tm.STARTUP_SCRIPT)
        digest = hashlib.sha256(payload).hexdigest()
        write_text(self.base / tm.TVSERVICE_SHA256_FILE, digest + "\n")
        write_text(self.base / tm.MANIFEST_NAME, tm.render_manifest())

    def run_hook(self, original="com.webos.app.hdmi1", settings_input="hdmi2"):
        env = dict(os.environ)
        env.update(
            {
                "LG_E8_BASE": sh_path(self.base),
                "FAKE_TARGET": TARGET,
                "LG_E8_PROC": sh_path(self.proc),
                "LG_E8_MOUNTINFO": sh_path(self.mountinfo),
                "LG_E8_PATH_PREFIX": sh_path(self.fakebin),
                "FAKE_STATE": sh_path(self.state),
                "FAKE_ORIGINAL": original,
                "FAKE_SETTINGS_INPUT": settings_input,
                "PATH": "/usr/bin:/bin",
            }
        )
        return subprocess.run(
            [SH, "-c", FAKE_SHELL + '\n. "$1"', "sh", sh_path(ROOT / "startup.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def read(self, path):
        return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""

    def calls(self):
        return self.read(self.state / "calls.log").splitlines()

    def log_messages(self):
        messages = []
        for line in self.read(self.base / "startup.log").splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3:
                messages.append(parts[2])
        return messages

    def test_happy_apply_logs_applied_with_seven_mounts(self):
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("applied", self.log_messages())
        self.assertIn("tvservice running pid=5001", self.log_messages())
        mounts = [line for line in self.calls() if line.startswith("mount --bind ")]
        self.assertEqual(len(mounts), 7)
        self.assertEqual(len(self.read(self.mountinfo).splitlines()), 7)
        self.assertFalse((self.base / ".disabled").exists())
        self.assertFalse((self.base / ".apply-pending").exists())

    def test_stale_settings_input_skips_close_and_relaunch(self):
        result = self.run_hook(original="com.webos.app.hdmi1", settings_input="hdmi2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("applied", self.log_messages())
        luna = self.read(self.state / "luna.log")
        self.assertNotIn("closeByAppId", luna)
        self.assertNotIn("applicationManager/launch", luna)

    def test_lingering_old_tvservice_pid_waits_then_sleeps_six(self):
        write_text(self.proc / "4000" / "target", TARGET + "\n")
        write_text(self.proc / "4000" / "linger", "2\n")
        write_text(
            self.proc / "4000" / "maps",
            "00010000-01510000 r-xp 00000000 b3:35 1709 /mnt/lg/tvservice/lgapp/tvservice\n",
        )
        write_text(self.state / "tv_running", "tvservice start/running, process 4000\n")
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertNotIn("start-while-old-pid-alive", calls)
        stop_index = calls.index("initctl stop tvservice DEBUG_STATUS=0")
        start_index = calls.index("initctl start tvservice DEBUG_STATUS=0")
        segment = calls[stop_index + 1:start_index]
        self.assertIn("sleep 6", segment)
        self.assertIn("sleep 1", segment[:segment.index("sleep 6")])
        self.assertIn("applied", self.log_messages())

    def test_stop_wait_counters_are_independent(self):
        write_text(self.state / "status_running_polls", "19\n")
        write_text(self.proc / "4000" / "target", TARGET + "\n")
        write_text(self.proc / "4000" / "linger", "3\n")
        write_text(
            self.proc / "4000" / "maps",
            "00010000-01510000 r-xp 00000000 b3:35 1709 /mnt/lg/tvservice/lgapp/tvservice\n",
        )
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("applied", self.log_messages())
        calls = self.calls()
        self.assertNotIn("start-while-old-pid-alive", calls)
        stop_index = calls.index("initctl stop tvservice DEBUG_STATUS=0")
        start_index = calls.index("initctl start tvservice DEBUG_STATUS=0")
        segment = calls[stop_index + 1:start_index]
        self.assertEqual(calls.count("initctl status tvservice"), 20)
        self.assertEqual(segment.count("sleep 1"), 21)
        self.assertIn("sleep 6", segment)

    def test_apply_pending_creates_disabled_marker(self):
        write_text(self.base / ".apply-pending", "2026-12-16 00:00:00\n")
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / ".disabled").exists())
        self.assertFalse((self.base / ".apply-pending").exists())
        self.assertIn("disabled: previous boot did not finish", self.log_messages())
        self.assertEqual(self.calls(), [])

    def test_missing_manifest_logs_and_exits_safely(self):
        (self.base / tm.MANIFEST_NAME).unlink()
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            any(
                message.startswith("missing ") and message.endswith(tm.MANIFEST_NAME)
                for message in self.log_messages()
            )
        )
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.base / ".disabled").exists())
        self.assertFalse((self.base / ".apply-pending").exists())

    def assert_invalid_manifest_safely(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            any(message.startswith("invalid manifest ") for message in self.log_messages())
        )
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.read(self.mountinfo), "")
        self.assertFalse((self.base / ".disabled").exists())
        self.assertFalse((self.base / ".apply-pending").exists())

    def test_crlf_manifest_logs_invalid_and_exits_safely(self):
        manifest = self.base / tm.MANIFEST_NAME
        manifest.write_bytes(tm.render_manifest().replace("\n", "\r\n").encode("ascii"))
        self.assert_invalid_manifest_safely(self.run_hook())

    def test_unterminated_manifest_logs_invalid_and_exits_safely(self):
        manifest = self.base / tm.MANIFEST_NAME
        manifest.write_bytes(tm.render_manifest()[:-1].encode("ascii"))
        self.assert_invalid_manifest_safely(self.run_hook())

    def test_incomplete_manifest_logs_invalid_and_exits_safely(self):
        lines = tm.render_manifest().splitlines()
        for kept in (lines[:1], lines[:-1]):
            self.setUp()
            manifest = self.base / tm.MANIFEST_NAME
            manifest.write_bytes(("\n".join(kept) + "\n").encode("ascii"))
            with self.subTest(lines=len(kept)):
                self.assert_invalid_manifest_safely(self.run_hook())

    def test_duplicate_ui_manifest_logs_invalid_and_exits_safely(self):
        lines = tm.render_manifest().splitlines()
        main_line = lines[-2]
        _, main_rel, main_dst = main_line.split("|")
        cases = (
            main_line,
            "ui|%s|/etc/palm/other.json" % main_rel,
            "ui|ui/other.json|%s" % main_dst,
        )
        for replacement in cases:
            self.setUp()
            manifest = self.base / tm.MANIFEST_NAME
            manifest.write_bytes(
                ("\n".join(lines[:-1] + [replacement]) + "\n").encode("ascii")
            )
            with self.subTest(line=replacement):
                self.assert_invalid_manifest_safely(self.run_hook())


if __name__ == "__main__":
    unittest.main()

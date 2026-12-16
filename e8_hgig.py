#!/usr/bin/env python3
import argparse
import hashlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import hgig_patch as hp

BASE = "/home/root/lg-e8-hgig"
HOOK = "/var/lib/webosbrew/init.d/60-lg-e8-hgig"
TVSERVICE_REMOTE = "/mnt/lg/tvservice/lgapp/tvservice"
SETTINGS_APP = "/usr/palm/applications/com.palm.app.settings"
STOCK_FILES = {
    "description.json": "/etc/palm/description.json",
    "description.bson": "/etc/palm/description.bson",
    "override.json": "/etc/palm/override.json",
    "override.bson": "/etc/palm/override.bson",
    "main.js": SETTINGS_APP + "/main.js",
    "appinfo.json": SETTINGS_APP + "/appinfo.json",
}
MOUNT_PAIRS = [
    ("tvservice", BASE + "/tvservice_patched", TVSERVICE_REMOTE),
    ("description.json", BASE + "/ui/description.json", "/etc/palm/description.json"),
    ("description.bson", BASE + "/ui/description.bson", "/etc/palm/description.bson"),
    ("override.json", BASE + "/ui/override.json", "/etc/palm/override.json"),
    ("override.bson", BASE + "/ui/override.bson", "/etc/palm/override.bson"),
    ("main.js", BASE + "/ui/main.js", SETTINGS_APP + "/main.js"),
    ("appinfo.json", BASE + "/ui/appinfo.json", SETTINGS_APP + "/appinfo.json"),
]


class RemoteError(RuntimeError):
    pass


class Remote:
    def __init__(self, target):
        self.target = target

    def _argv(self):
        return ["ssh", "-T", "-o", "ConnectTimeout=10", self.target, "sh -s"]

    def run(self, script, timeout=180):
        proc = subprocess.run(
            self._argv(),
            input=script.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        if proc.returncode != 0:
            message = proc.stderr.decode("utf-8", "replace").strip()
            if not message:
                message = proc.stdout.decode("utf-8", "replace").strip()
            raise RemoteError(message or "remote command failed")
        return proc.stdout

    def run_text(self, script, timeout=180):
        return self.run(script, timeout=timeout).decode("utf-8", "replace")

    def read_bytes(self, path, timeout=240):
        script = "exec cat -- %s\n" % shlex.quote(path)
        proc = subprocess.run(
            self._argv(),
            input=script.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        if proc.returncode != 0:
            message = proc.stderr.decode("utf-8", "replace").strip()
            raise RemoteError(message or "failed to read %s" % path)
        return proc.stdout

    def scp(self, local_paths, remote_dir, timeout=360):
        argv = ["scp", "-q", "-o", "ConnectTimeout=10"]
        argv.extend(str(path) for path in local_paths)
        argv.append("%s:%s" % (self.target, remote_dir))
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if proc.returncode != 0:
            raise RemoteError(proc.stderr.decode("utf-8", "replace").strip() or "scp failed")


def fail(message):
    print("error: %s" % message, file=sys.stderr)
    raise SystemExit(1)


def ensure_root(remote):
    output = remote.run_text("id -u\n")
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if "0" not in lines:
        fail("SSH login is not root on the TV")


def ensure_webosbrew(remote):
    output = remote.run_text(
        "test -d /var/lib/webosbrew/init.d && echo initd=yes || echo initd=no\n"
        "test -f /var/lib/webosbrew/startup.sh && echo startup=yes || echo startup=no\n"
    )
    lines = set(line.strip() for line in output.splitlines() if line.strip())
    if "initd=yes" not in lines or "startup=yes" not in lines:
        fail("/var/lib/webosbrew/init.d startup hooks were not found on the TV")


def install_state(remote):
    output = remote.run_text(
        "grep -F ' /home/root/lg-e8-hgig/' /proc/self/mountinfo >/dev/null 2>&1 && echo mounted || true\n"
        "test -e %s && echo hooked || true\n"
        "exit 0\n" % shlex.quote(HOOK)
    )
    return set(line.strip() for line in output.splitlines() if line.strip())


def reboot_tv(remote):
    try:
        remote.run_text("/sbin/initctl start reboot >/dev/null 2>&1 || true\n", timeout=15)
    except (RemoteError, subprocess.TimeoutExpired):
        pass


def check_stock_file(path, raw, expected):
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        fail(
            "unsupported TV file %s\n"
            "  expected sha256: %s\n"
            "  observed sha256: %s\n"
            "This installer supports E8 firmware 05.50.70 (HE_DTV_W18O_AFABATAA) with the stock files listed in README.md."
            % (path, expected, actual)
        )


def build_install_files(patched_tv, patched_ui):
    staging = Path(tempfile.mkdtemp(prefix="e8-hgig-"))
    try:
        ui_dir = staging / "ui"
        ui_dir.mkdir()
        for name, data in patched_ui.items():
            (ui_dir / name).write_bytes(data)
        (staging / "tvservice_patched").write_bytes(patched_tv)
        (staging / "tvservice.sha256").write_text(
            hashlib.sha256(patched_tv).hexdigest() + "\n", encoding="ascii"
        )
        startup = Path(__file__).resolve().with_name("startup.sh").read_bytes().replace(b"\r\n", b"\n")
        (staging / "startup.sh").write_bytes(startup)
        (staging / "60-lg-e8-hgig").write_bytes(
            b"#!/bin/sh\nexec /bin/sh /home/root/lg-e8-hgig/startup.sh\n"
        )
        return staging
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def verify_state(remote):
    checks = []
    for name, src, dst in MOUNT_PAIRS:
        checks.append("check_pair %s %s %s" % (shlex.quote(name), shlex.quote(src), shlex.quote(dst)))
    script = "\n".join(
        [
            "BASE=%s" % shlex.quote(BASE),
            "HOOK=%s" % shlex.quote(HOOK),
            "TARGET=%s" % shlex.quote(TVSERVICE_REMOTE),
            "check_pair() {",
            "  name=$1; src=$2; dst=$3",
            "  if grep -F \" $src $dst \" /proc/self/mountinfo >/dev/null 2>&1; then bound=yes; else bound=no; fi",
            "  hs=$(sha256sum \"$src\" 2>/dev/null | awk '{print $1}')",
            "  ht=$(sha256sum \"$dst\" 2>/dev/null | awk '{print $1}')",
            "  if [ -n \"$hs\" ] && [ \"$hs\" = \"$ht\" ]; then equal=yes; else equal=no; fi",
            "  echo \"$name bound=$bound equal=$equal\"",
            "}",
            "if [ -x \"$HOOK\" ]; then echo 'hook yes'; else echo 'hook no'; fi",
            "pid=",
            "for p in /proc/[0-9]*; do",
            "  if [ \"$(readlink \"$p/exe\" 2>/dev/null)\" = \"$TARGET\" ]; then pid=${p#/proc/}; break; fi",
            "done",
            "echo \"tvpid=${pid:-none}\"",
            "if [ -n \"$pid\" ] && grep -q '^01510000-' \"/proc/$pid/maps\" 2>/dev/null; then echo 'cave yes'; else echo 'cave no'; fi",
            *checks,
            "echo 'log:'; tail -n 8 \"$BASE/startup.log\" 2>/dev/null || true",
        ]
    ) + "\n"
    output = remote.run_text(script)
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    parsed = {}
    log_lines = []
    in_log = False
    for line in lines:
        if line == "log:":
            in_log = True
            continue
        if in_log:
            log_lines.append(line)
            continue
        if line.startswith("tvpid="):
            parsed["tvpid"] = line.split("=", 1)[1]
        elif line.startswith("hook "):
            parsed["hook"] = line.split(" ", 1)[1]
        elif line.startswith("cave "):
            parsed["cave"] = line.split(" ", 1)[1]
        elif " bound=" in line:
            parts = line.split(" ")
            parsed[parts[0]] = (parts[1].split("=", 1)[1], parts[2].split("=", 1)[1])
    ok = (
        parsed.get("hook") == "yes"
        and parsed.get("tvpid") not in (None, "none")
        and parsed.get("cave") == "yes"
        and all(parsed.get(name) == ("yes", "yes") for name, _src, _dst in MOUNT_PAIRS)
    )
    print("hook: %s" % ("ok" if parsed.get("hook") == "yes" else "missing"))
    print("tvservice: pid=%s cave=%s" % (parsed.get("tvpid", "none"), parsed.get("cave", "no")))
    mounted = sum(1 for name, _src, _dst in MOUNT_PAIRS if parsed.get(name) == ("yes", "yes"))
    print("mounts: %d/%d active and matching" % (mounted, len(MOUNT_PAIRS)))
    if log_lines:
        print("startup log:")
        for line in log_lines[-8:]:
            print("  " + line)
    if not ok:
        raise SystemExit(1)
    return parsed


def cmd_install(args):
    remote = Remote(args.tv)
    ensure_root(remote)
    ensure_webosbrew(remote)

    state = install_state(remote)
    if state:
        fail("lg-e8-hgig is already installed or active; run uninstall, reboot the TV, then install again")

    stock_tv = remote.read_bytes(TVSERVICE_REMOTE)
    check_stock_file(TVSERVICE_REMOTE, stock_tv, hp.TVSERVICE_STOCK_SHA256)

    stock_ui = {}
    for name, path in STOCK_FILES.items():
        raw = remote.read_bytes(path)
        check_stock_file(path, raw, hp.STOCK_SETTINGS_SHA256[name])
        stock_ui[name] = raw

    try:
        patched_tv = hp.patch_tvservice(stock_tv)
        patched_ui = hp.patch_settings(stock_ui)
    except ValueError as exc:
        fail(str(exc))

    staging = build_install_files(patched_tv, patched_ui)
    try:
        remote.run_text("mkdir -p %s\n" % shlex.quote(BASE + "/.new/ui"))
        remote.scp(
            [
                staging / "tvservice_patched",
                staging / "tvservice.sha256",
                staging / "startup.sh",
                staging / "60-lg-e8-hgig",
            ],
            BASE + "/.new",
        )
        remote.scp([staging / "ui" / name for name in STOCK_FILES], BASE + "/.new/ui")
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    remote.run_text(
        "\n".join(
            [
                "set -e",
                "BASE=%s" % shlex.quote(BASE),
                "NEW=\"$BASE/.new\"",
                "mkdir -p \"$BASE/ui\" /var/lib/webosbrew/init.d",
                "mv -f \"$NEW/tvservice_patched\" \"$BASE/tvservice_patched\"",
                "mv -f \"$NEW/tvservice.sha256\" \"$BASE/tvservice.sha256\"",
                "mv -f \"$NEW/startup.sh\" \"$BASE/startup.sh\"",
                "for name in description.json description.bson override.json override.bson main.js appinfo.json; do",
                "  mv -f \"$NEW/ui/$name\" \"$BASE/ui/$name\"",
                "done",
                "mv -f \"$NEW/60-lg-e8-hgig\" %s" % shlex.quote(HOOK),
                "chmod 755 \"$BASE/tvservice_patched\" \"$BASE/startup.sh\" %s" % shlex.quote(HOOK),
                "chmod 644 \"$BASE/tvservice.sha256\" \"$BASE/ui/description.json\" \"$BASE/ui/description.bson\" \"$BASE/ui/override.json\" \"$BASE/ui/override.bson\" \"$BASE/ui/main.js\" \"$BASE/ui/appinfo.json\"",
                "rm -rf \"$NEW\"",
                "rm -f \"$BASE/.disabled\" \"$BASE/.apply-pending\"",
                "sync",
                "",
            ]
        )
    )

    print("Installed files under %s and boot hook %s." % (BASE, HOOK))
    if not args.no_apply:
        print("Applying now...")
        remote.run_text("exec /bin/sh %s\n" % shlex.quote(BASE + "/startup.sh"), timeout=240)
        verify_state(remote)
    else:
        print("Auto-apply disabled for now; reboot the TV to let the boot hook apply the patch.")

    if args.reboot:
        print("Rebooting TV...")
        reboot_tv(remote)


def cmd_uninstall(args):
    remote = Remote(args.tv)
    ensure_root(remote)
    script = "\n".join(
        [
            "BASE=%s" % shlex.quote(BASE),
            "HOOK=%s" % shlex.quote(HOOK),
            "rm -f %s" % shlex.quote(HOOK),
            "rm -f \"$BASE/tvservice_patched\" \"$BASE/tvservice.sha256\" \"$BASE/startup.sh\" \"$BASE/startup.log\" \"$BASE/.disabled\" \"$BASE/.apply-pending\"",
            "for name in description.json description.bson override.json override.bson main.js appinfo.json; do",
            "  rm -f \"$BASE/ui/$name\"",
            "done",
            "rm -rf \"$BASE/.new\"",
            "rmdir \"$BASE/ui\" 2>/dev/null || true",
            "rmdir \"$BASE\" 2>/dev/null || true",
            "sync",
            "",
        ]
    )
    remote.run_text(script)
    print("Removed the boot hook and installed files.")
    if args.reboot:
        print("Rebooting TV...")
        reboot_tv(remote)
    else:
        print("Reboot the TV to restore the stock tvservice and settings files.")


def cmd_verify(args):
    remote = Remote(args.tv)
    ensure_root(remote)
    verify_state(remote)


def main():
    parser = argparse.ArgumentParser(description="LG E8 HGIG Dynamic Tone Mapping installer")
    sub = parser.add_subparsers(dest="command", required=True)

    install = sub.add_parser("install", help="patch and install the boot hook on a rooted E8 TV")
    install.add_argument("tv", help="SSH target, for example root@192.168.0.103")
    install.add_argument("--no-apply", action="store_true", help="install the boot hook without applying now")
    install.add_argument("--reboot", action="store_true", help="reboot the TV after installing")
    install.set_defaults(func=cmd_install)

    uninstall = sub.add_parser("uninstall", help="remove the boot hook and installed files")
    uninstall.add_argument("tv", help="SSH target, for example root@192.168.0.103")
    uninstall.add_argument("--reboot", action="store_true", help="reboot the TV after removing the hook")
    uninstall.set_defaults(func=cmd_uninstall)

    verify = sub.add_parser("verify", help="check the active mount and tvservice patch state")
    verify.add_argument("tv", help="SSH target, for example root@192.168.0.103")
    verify.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    try:
        args.func(args)
    except RemoteError as exc:
        fail(str(exc))
    except subprocess.TimeoutExpired:
        fail("SSH command timed out")


if __name__ == "__main__":
    main()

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
import tv_model as tm

BASE = tm.BASE
HOOK = tm.HOOK


def artifact_label(artifact):
    if artifact.kind == "tvservice":
        return artifact.kind
    return artifact.source.rsplit("/", 1)[-1]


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
    init_dir = tm.WEBOSBREW_DIR + "/init.d"
    startup = tm.WEBOSBREW_DIR + "/startup.sh"
    output = remote.run_text(
        "test -d %s && echo initd=yes || echo initd=no\n"
        "test -f %s && echo startup=yes || echo startup=no\n"
        "command -v python2 >/dev/null 2>&1 && echo python2=yes || echo python2=no\n"
        % (shlex.quote(init_dir), shlex.quote(startup))
    )
    lines = set(line.strip() for line in output.splitlines() if line.strip())
    if "initd=yes" not in lines or "startup=yes" not in lines:
        fail("%s startup hooks were not found on the TV" % init_dir)
    if "python2=yes" not in lines:
        fail("python2 was not found on the TV")


def install_state(remote):
    output = remote.run_text(
        "grep -F %s /proc/self/mountinfo >/dev/null 2>&1 && echo mounted || true\n"
        "test -e %s && echo hooked || true\n"
        "exit 0\n" % (shlex.quote(BASE + "/"), shlex.quote(HOOK))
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
            "This installer supports E8 firmware %s (HE_DTV_W18O_AFABATAA) with the stock files listed in README.md."
            % (path, expected, actual, tm.FIRMWARE)
        )


def build_install_files(patched_tv, patched_ui):
    staging = Path(tempfile.mkdtemp(prefix="e8-hgig-"))
    try:
        for artifact in tm.ARTIFACTS:
            target = staging / artifact.source
            target.parent.mkdir(parents=True, exist_ok=True)
            if artifact.kind == "tvservice":
                target.write_bytes(patched_tv)
            else:
                name = artifact.source.rsplit("/", 1)[-1]
                target.write_bytes(patched_ui[name])
        (staging / tm.TVSERVICE_SHA256_FILE).write_bytes(
            hashlib.sha256(patched_tv).hexdigest().encode("ascii") + b"\n"
        )
        (staging / tm.MANIFEST_NAME).write_bytes(tm.render_manifest().encode("ascii"))
        startup = (
            Path(__file__).resolve().with_name(tm.STARTUP_SCRIPT).read_bytes().replace(b"\r\n", b"\n")
        )
        (staging / tm.STARTUP_SCRIPT).write_bytes(startup)
        inject = (
            Path(__file__).resolve().with_name(tm.INJECT_SCRIPT).read_bytes().replace(b"\r\n", b"\n")
        )
        (staging / tm.INJECT_SCRIPT).write_bytes(inject)
        (staging / tm.PATCH_MANIFEST_NAME).write_bytes(
            hp.render_patch_manifest().encode("ascii")
        )
        (staging / tm.HOOK_NAME).write_bytes(
            ("#!/bin/sh\nexec /bin/sh %s/%s\n" % (BASE, tm.STARTUP_SCRIPT)).encode("ascii")
        )
        return staging
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def verify_state(remote):
    checks = []
    for artifact in tm.UI_ARTIFACTS:
        src = BASE + "/" + artifact.source
        checks.append(
            "check_pair %s %s %s"
            % (
                shlex.quote(artifact_label(artifact)),
                shlex.quote(src),
                shlex.quote(artifact.destination),
            )
        )
    script = "\n".join(
        [
            "BASE=%s" % shlex.quote(BASE),
            "HOOK=%s" % shlex.quote(HOOK),
            "TARGET=%s" % shlex.quote(tm.TVSERVICE_ARTIFACT.destination),
            "check_pair() {",
            "  name=$1; src=$2; dst=$3",
            "  if grep -F \" $src $dst \" /proc/self/mountinfo >/dev/null 2>&1; then bound=yes; else bound=no; fi",
            "  hs=$(sha256sum \"$src\" 2>/dev/null | awk '{print $1}')",
            "  ht=$(sha256sum \"$dst\" 2>/dev/null | awk '{print $1}')",
            "  if [ -n \"$hs\" ] && [ \"$hs\" = \"$ht\" ]; then equal=yes; else equal=no; fi",
            "  echo \"$name bound=$bound equal=$equal\"",
            "}",
            "if [ -x \"$HOOK\" ]; then echo 'hook yes'; else echo 'hook no'; fi",
            "if [ -f \"$BASE/%s\" ]; then echo 'manifest yes'; else echo 'manifest no'; fi"
            % tm.MANIFEST_NAME,
            "if [ -f \"$BASE/.disabled\" ]; then echo 'disabled yes'; else echo 'disabled no'; fi",
            "if [ -f \"$BASE/.apply-pending\" ]; then echo 'apply-pending yes'; else echo 'apply-pending no'; fi",
            "pid=",
            "for p in /proc/[0-9]*; do",
            "  if [ \"$(readlink \"$p/exe\" 2>/dev/null)\" = \"$TARGET\" ]; then pid=${p#/proc/}; break; fi",
            "done",
            "echo \"tvpid=${pid:-none}\"",
            "if [ -n \"$pid\" ] && grep -q '^%08x-' \"/proc/$pid/maps\" 2>/dev/null; then echo 'cave yes'; else echo 'cave no'; fi"
            % hp.CAVE_VADDR,
            "if python2 \"$BASE/%s\" check \"$BASE/%s\" \"$TARGET\" \"$BASE/%s\" >/dev/null 2>&1; then echo 'patch live'; else echo 'patch missing'; fi"
            % (tm.INJECT_SCRIPT, tm.TVSERVICE_ARTIFACT.source, tm.PATCH_MANIFEST_NAME),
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
        elif line.startswith("manifest "):
            parsed["manifest"] = line.split(" ", 1)[1]
        elif line.startswith("disabled "):
            parsed["disabled"] = line.split(" ", 1)[1]
        elif line.startswith("apply-pending "):
            parsed["apply_pending"] = line.split(" ", 1)[1]
        elif line.startswith("cave "):
            parsed["cave"] = line.split(" ", 1)[1]
        elif line.startswith("patch "):
            parsed["patch"] = line.split(" ", 1)[1]
        elif " bound=" in line:
            parts = line.split(" ")
            parsed[parts[0]] = (parts[1].split("=", 1)[1], parts[2].split("=", 1)[1])
    ok = (
        parsed.get("hook") == "yes"
        and parsed.get("tvpid") not in (None, "none")
        and parsed.get("cave") == "yes"
        and parsed.get("patch") == "live"
        and all(parsed.get(artifact_label(artifact)) == ("yes", "yes") for artifact in tm.UI_ARTIFACTS)
    )
    print("hook: %s" % ("ok" if parsed.get("hook") == "yes" else "missing"))
    print("tvservice: pid=%s cave=%s" % (parsed.get("tvpid", "none"), parsed.get("cave", "no")))
    print("patch: %s" % parsed.get("patch", "missing"))
    mounted = sum(
        1 for artifact in tm.UI_ARTIFACTS if parsed.get(artifact_label(artifact)) == ("yes", "yes")
    )
    print("mounts: %d/%d active and matching" % (mounted, len(tm.UI_ARTIFACTS)))
    print("manifest: %s" % ("ok" if parsed.get("manifest") == "yes" else "missing"))
    print("disabled: %s" % parsed.get("disabled", "no"))
    print("apply-pending: %s" % parsed.get("apply_pending", "no"))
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

    tvservice = tm.TVSERVICE_ARTIFACT
    stock_tv = remote.read_bytes(tvservice.destination)
    check_stock_file(tvservice.destination, stock_tv, tvservice.stock_sha256)

    stock_ui = {}
    for artifact in tm.UI_ARTIFACTS:
        name = artifact.source.rsplit("/", 1)[-1]
        raw = remote.read_bytes(artifact.destination)
        check_stock_file(artifact.destination, raw, artifact.stock_sha256)
        stock_ui[name] = raw

    try:
        patched_tv = hp.patch_tvservice(stock_tv)
        patched_ui = hp.patch_settings(stock_ui)
    except ValueError as exc:
        fail(str(exc))

    staging = build_install_files(patched_tv, patched_ui)
    try:
        remote.run_text("mkdir -p %s\n" % shlex.quote(BASE + "/.new/" + tm.UI_DIR))
        remote.scp(
            [
                staging / tm.TVSERVICE_ARTIFACT.source,
                staging / tm.TVSERVICE_SHA256_FILE,
                staging / tm.MANIFEST_NAME,
                staging / tm.STARTUP_SCRIPT,
                staging / tm.INJECT_SCRIPT,
                staging / tm.PATCH_MANIFEST_NAME,
                staging / tm.HOOK_NAME,
            ],
            BASE + "/.new",
        )
        remote.scp(
            [staging / artifact.source for artifact in tm.UI_ARTIFACTS],
            BASE + "/.new/" + tm.UI_DIR,
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    artifact_moves = [
        "mv -f \"$NEW/%s\" \"$BASE/%s\"" % (artifact.source, artifact.source)
        for artifact in tm.ARTIFACTS
    ]
    chmod_data = " ".join(
        [
            "\"$BASE/%s\"" % tm.TVSERVICE_SHA256_FILE,
            "\"$BASE/%s\"" % tm.MANIFEST_NAME,
            "\"$BASE/%s\"" % tm.INJECT_SCRIPT,
            "\"$BASE/%s\"" % tm.PATCH_MANIFEST_NAME,
        ]
        + ["\"$BASE/%s\"" % artifact.source for artifact in tm.UI_ARTIFACTS]
    )
    remote.run_text(
        "\n".join(
            [
                "set -e",
                "BASE=%s" % shlex.quote(BASE),
                "NEW=\"$BASE/.new\"",
                "mkdir -p \"$BASE/%s\" %s"
                % (tm.UI_DIR, shlex.quote(tm.WEBOSBREW_DIR + "/init.d")),
                "mv -f \"$NEW/%s\" \"$BASE/%s\""
                % (tm.TVSERVICE_SHA256_FILE, tm.TVSERVICE_SHA256_FILE),
                "mv -f \"$NEW/%s\" \"$BASE/%s\"" % (tm.MANIFEST_NAME, tm.MANIFEST_NAME),
                "mv -f \"$NEW/%s\" \"$BASE/%s\"" % (tm.STARTUP_SCRIPT, tm.STARTUP_SCRIPT),
                "mv -f \"$NEW/%s\" \"$BASE/%s\"" % (tm.INJECT_SCRIPT, tm.INJECT_SCRIPT),
                "mv -f \"$NEW/%s\" \"$BASE/%s\""
                % (tm.PATCH_MANIFEST_NAME, tm.PATCH_MANIFEST_NAME),
                *artifact_moves,
                "mv -f \"$NEW/%s\" %s" % (tm.HOOK_NAME, shlex.quote(HOOK)),
                "chmod 755 \"$BASE/%s\" \"$BASE/%s\" %s"
                % (tm.TVSERVICE_ARTIFACT.source, tm.STARTUP_SCRIPT, shlex.quote(HOOK)),
                "chmod 644 %s" % chmod_data,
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
        remote.run_text(
            "exec /bin/sh %s\n" % shlex.quote(BASE + "/" + tm.STARTUP_SCRIPT),
            timeout=240,
        )
        verify_state(remote)
    else:
        print("Auto-apply disabled for now; reboot the TV to let the boot hook apply the patch.")

    if args.reboot:
        print("Rebooting TV...")
        reboot_tv(remote)


def cmd_uninstall(args):
    remote = Remote(args.tv)
    ensure_root(remote)
    artifact_paths = " ".join("\"$BASE/%s\"" % artifact.source for artifact in tm.ARTIFACTS)
    script = "\n".join(
        [
            "BASE=%s" % shlex.quote(BASE),
            "rm -f %s" % shlex.quote(HOOK),
            "rm -f %s \"$BASE/%s\" \"$BASE/%s\" \"$BASE/%s\" \"$BASE/%s\" \"$BASE/%s\" \"$BASE/startup.log\" \"$BASE/.disabled\" \"$BASE/.apply-pending\""
            % (
                artifact_paths,
                tm.TVSERVICE_SHA256_FILE,
                tm.MANIFEST_NAME,
                tm.STARTUP_SCRIPT,
                tm.INJECT_SCRIPT,
                tm.PATCH_MANIFEST_NAME,
            ),
            "rm -rf \"$BASE/.new\"",
            "rmdir \"$BASE/%s\" 2>/dev/null || true" % tm.UI_DIR,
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
